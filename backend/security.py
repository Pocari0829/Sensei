"""백엔드 보호: 로그인 확인 + 사용자별 요청 제한.

왜 필요한가
    백엔드 주소만 알면 누구나 /ask-haku 등을 불러서 Gemini 사용량을 써 버릴 수 있다.
    그래서 Gemini 를 부르는 주소는 모두 "로그인한 사용자" 만, "정해진 횟수까지만" 쓸 수 있게 한다.

로그인 확인 (require_user)
    프론트(api.js)가 요청 헤더에 Supabase 로그인 토큰을 붙여 보낸다.  Authorization: Bearer <access_token>
    백엔드는 그 토큰을 Supabase 에 물어봐서(/auth/v1/user) 진짜 로그인한 사용자인지 확인한다.
    매번 물어보면 느리므로, 확인한 토큰은 TOKEN_CACHE_SECONDS 동안 기억한다.

요청 제한 (check_rate_limit)
    사용자마다 1분에 RATE_LIMIT_PER_MINUTE 번, 하루(24시간)에 RATE_LIMIT_PER_DAY 번까지.
    메시지 하나를 보내면 /ask-haku 가 한 번 불린다. (대답 수준도 여기서 같이 받는다. 예전에는 /judge-level 까지 두 번)
    기록은 서버 메모리에만 있다. 서버를 다시 켜면 비워지고, gunicorn 일꾼(worker)이 여러 개면 일꾼마다 따로 센다.
    (지금 Procfile 은 일꾼 1개. 일꾼을 늘리거나 서버를 여러 대 쓰면 Redis 같은 공용 저장소로 옮길 것)

환경변수 (.env)
    SUPABASE_URL, SUPABASE_ANON_KEY   토큰 확인에 쓴다. 프론트와 같은 값.
    AUTH_DISABLED=1                   로그인 확인을 끈다. 혼자 백엔드만 시험할 때만. 배포 서버에서는 절대 켜지 말 것.
    RATE_LIMIT_PER_MINUTE (기본 30), RATE_LIMIT_PER_DAY (기본 600)
"""

import logging
import os
import threading
import time
from collections import deque

import requests

log = logging.getLogger(__name__)

# 확인한 토큰을 기억하는 시간(초). Supabase 토큰은 보통 1시간짜리라 이보다 짧게 둔다.
TOKEN_CACHE_SECONDS = 5 * 60
# 기억하는 토큰 수의 상한. 넘으면 만료된 것부터 지운다. (메모리가 끝없이 늘지 않게)
TOKEN_CACHE_MAX = 5000
# Supabase 에 물어볼 때 기다리는 최대 시간(초)
SUPABASE_TIMEOUT_SECONDS = 5

LOGIN_REQUIRED_MESSAGE = "로그인이 필요해요. 다시 로그인해 주세요."
AUTH_UNAVAILABLE_MESSAGE = "로그인을 확인하지 못했어요. 잠시 후 다시 시도해 주세요."
RATE_LIMIT_MINUTE_MESSAGE = "너무 빨리 보내고 있어요. 잠깐 쉬었다가 다시 보내 주세요."
RATE_LIMIT_DAY_MESSAGE = "오늘 쓸 수 있는 횟수를 다 썼어요. 내일 다시 하쿠와 공부해요!"


class AuthError(Exception):
    """로그인 확인 실패. status 는 돌려줄 HTTP 상태 코드, message 는 화면에 보여줄 문구."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _env_int(name, default):
    try:
        return int(os.getenv(name, default))
    except ValueError:
        log.warning("%s 가 숫자가 아니라서 기본값 %s 를 씀", name, default)
        return default


def auth_disabled():
    return os.getenv("AUTH_DISABLED", "").strip() in ("1", "true", "True")


# ─────────────────────────────────────────────
# 로그인 확인
# ─────────────────────────────────────────────
_token_cache = {}  # 토큰 → (사용자 id, 기억이 끝나는 시각)
_token_lock = threading.Lock()


def _bearer_token(headers):
    value = headers.get("Authorization", "")
    if not value.startswith("Bearer "):
        return None
    return value[len("Bearer "):].strip() or None


def _ask_supabase(token):
    """토큰의 주인(사용자 id)을 Supabase 에 묻는다. 가짜·만료 토큰이면 None."""
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_ANON_KEY", "")
    if not url or not key:
        # 설정 실수다. 확인 없이 통과시키면 안 되므로 막고, 서버 로그에 크게 남긴다.
        log.error("SUPABASE_URL / SUPABASE_ANON_KEY 가 비어 있어서 로그인을 확인할 수 없음 (.env 확인)")
        raise AuthError(503, AUTH_UNAVAILABLE_MESSAGE)

    try:
        res = requests.get(
            f"{url}/auth/v1/user",
            headers={"apikey": key, "Authorization": f"Bearer {token}"},
            timeout=SUPABASE_TIMEOUT_SECONDS,
        )
    except requests.RequestException as e:
        log.warning("Supabase 에 로그인 확인 요청 실패: %s", e)
        raise AuthError(503, AUTH_UNAVAILABLE_MESSAGE) from e

    if res.status_code in (401, 403):
        return None
    if res.status_code != 200:
        log.warning("Supabase 로그인 확인 응답이 이상함: HTTP %s", res.status_code)
        raise AuthError(503, AUTH_UNAVAILABLE_MESSAGE)
    return (res.json() or {}).get("id")


def _forget_expired(now):
    for token in [t for t, (_, until) in _token_cache.items() if until <= now]:
        del _token_cache[token]


def require_user(headers):
    """요청 헤더의 로그인 토큰을 확인하고 사용자 id 를 돌려준다. 실패하면 AuthError."""
    if auth_disabled():
        return "local-dev"

    token = _bearer_token(headers)
    if not token:
        raise AuthError(401, LOGIN_REQUIRED_MESSAGE)

    now = time.time()
    with _token_lock:
        cached = _token_cache.get(token)
        if cached and cached[1] > now:
            return cached[0]

    user_id = _ask_supabase(token)
    if not user_id:
        raise AuthError(401, LOGIN_REQUIRED_MESSAGE)

    with _token_lock:
        if len(_token_cache) >= TOKEN_CACHE_MAX:
            _forget_expired(now)
            if len(_token_cache) >= TOKEN_CACHE_MAX:
                _token_cache.clear()
        _token_cache[token] = (user_id, now + TOKEN_CACHE_SECONDS)
    return user_id


# ─────────────────────────────────────────────
# 요청 제한
# ─────────────────────────────────────────────
_requests_by_user = {}  # 사용자 id → 최근 24시간 동안 요청한 시각들 (오래된 것부터)
_rate_lock = threading.Lock()
DAY_SECONDS = 24 * 60 * 60


def check_rate_limit(user_id):
    """이번 요청을 받아도 되면 None, 너무 많으면 화면에 보여줄 문구를 돌려준다. 받으면 횟수에 센다."""
    per_minute = _env_int("RATE_LIMIT_PER_MINUTE", 30)
    per_day = _env_int("RATE_LIMIT_PER_DAY", 600)
    now = time.time()

    with _rate_lock:
        times = _requests_by_user.setdefault(user_id, deque())
        while times and times[0] <= now - DAY_SECONDS:
            times.popleft()

        if per_day > 0 and len(times) >= per_day:
            return RATE_LIMIT_DAY_MESSAGE
        recent = sum(1 for t in reversed(times) if t > now - 60) if per_minute > 0 else 0
        if per_minute > 0 and recent >= per_minute:
            return RATE_LIMIT_MINUTE_MESSAGE

        times.append(now)
    return None


def allowed_origins():
    """CORS 를 허용할 프론트 주소들. FRONTEND_ORIGINS 에 쉼표로 적는다. 없으면 개발용 주소만."""
    raw = os.getenv("FRONTEND_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000")
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
