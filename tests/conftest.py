"""테스트 공통 준비물.

진짜 Gemini 와 Supabase 는 부르지 않는다. (사용량을 쓰지 않고, 인터넷 없이도 몇 초 만에 끝난다)
    fake_gemini   client.models.generate_content 를 바꿔 끼운 가짜. 누가 어느 모델을 몇 번 불렀는지 기록한다.
    api           Flask 테스트 클라이언트. 로그인 확인은 끈다. (로그인 확인 자체는 test_security.py 에서 따로 본다)

헤징 시간은 실제(5초, 6초, 1초)를 그대로 쓰면 테스트가 오래 걸리므로 비율을 맞춰 줄여 쓴다.
    HEDGE = 0.2초 (실제 5초), SLOW_HEDGE = 0.3초 (실제 6초), GAP = 0.05초 (실제 1초)
"""

import os
import sys
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

# 저장소 맨 위 폴더를 import 경로에 넣는다. (backend.app 으로 불러오려고)
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# backend.app 을 불러오기 전에 환경변수를 정해 둔다. (.env 보다 먼저. load_dotenv 는 이미 있는 값을 덮지 않는다)
# 모델 이름은 가짜라서 어떤 모델이 불렸는지 테스트에서 알아보기 쉽게 짓는다.
os.environ["GEMINI_API_KEY"] = "test-key"
os.environ["HAKU_MODEL"] = "haku-1,haku-2,haku-3"
os.environ["CHECK_MODEL"] = "check-1,check-2,check-3"
os.environ["QUIZ_MODEL"] = "quiz-1,quiz-2,quiz-3,quiz-4"
os.environ["GRADE_MODEL"] = "grade-1,grade-2"
os.environ["LEVEL_MODEL"] = "level-1,level-2"
os.environ["GEMINI_TIMING_LOG"] = "0"

from backend import app as backend_app  # noqa: E402
from backend import security  # noqa: E402

HEDGE = 0.2
SLOW_HEDGE = 0.3
GAP = 0.05


def contents_text(contents):
    """Gemini 에 보낸 contents 의 글을 한 덩어리로."""
    out = []
    for c in contents or []:
        for p in getattr(c, "parts", None) or []:
            if getattr(p, "text", None):
                out.append(p.text)
    return "\n".join(out)


class FakeGemini:
    """가짜 Gemini.

    handlers[이름] = 함수(call) → 돌려줄 글(str) 또는 dict(JSON 으로 바꿔 보낸다). 예외를 던지면 그 모델이 실패한 것.
        이름: 하쿠는 "haku", 나머지는 응답 형식 이름 ("CheckResult", "HintResult", "AnyQuizResult", "GradeResult", ...)
    delays[모델 이름] = 그 모델이 답하기까지 걸리는 시간(초). STUCK 이면 테스트가 끝날 때까지 답하지 않는다.
    calls = 부른 순서대로 SimpleNamespace(name, model, text, system, started)
    """

    STUCK = "stuck"

    def __init__(self):
        self.handlers = {}
        self.delays = {}
        self.calls = []
        self._lock = threading.Lock()
        self._release = threading.Event()
        self._active = 0
        self.t0 = time.monotonic()

    def __call__(self, model, contents, config):
        schema = getattr(config, "response_schema", None)
        name = getattr(schema, "__name__", None) or "haku"
        call = SimpleNamespace(
            name=name,
            model=model,
            text=contents_text(contents),
            system=getattr(config, "system_instruction", "") or "",
            started=time.monotonic() - self.t0,
        )
        with self._lock:
            self.calls.append(call)
            self._active += 1
        try:
            return self._answer(name, model, call)
        finally:
            with self._lock:
                self._active -= 1

    def _answer(self, name, model, call):
        delay = self.delays.get(model, 0)
        if delay == self.STUCK:
            # 멈춘 모델: 테스트가 끝날 때(release)까지 기다렸다가 시간 초과로 실패한다.
            self._release.wait(10)
            raise RuntimeError("504 DEADLINE_EXCEEDED")
        if delay:
            self._release.wait(delay)

        handler = self.handlers.get(name)
        if handler is None:
            raise AssertionError(f"테스트가 준비하지 않은 Gemini 호출: {name} ({model})")
        value = handler(call)
        text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
        return SimpleNamespace(text=text, parsed=None)

    # 테스트에서 쓰기 편한 도우미
    def names(self):
        return [c.name for c in self.calls]

    def models(self, name=None):
        return [c.model for c in self.calls if name is None or c.name == name]

    def reset(self):
        with self._lock:
            self.calls.clear()
        self.t0 = time.monotonic()

    def release(self):
        """멈춰 있는 가짜 모델을 모두 풀고, 다 끝날 때까지 기다린다. (다음 테스트에 상태가 새지 않게)"""
        self._release.set()
        deadline = time.monotonic() + 5
        while self._active and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.02)  # 실패 처리(_slow_until 기록)가 끝날 틈


# 자주 쓰는 가짜 응답
def check_result(is_correct=True, concept="광합성", feedback="", off_topic=False, level=3, is_explanation=True):
    return {
        "is_off_topic": off_topic,
        "concept": concept,
        "is_correct": is_correct,
        "feedback": feedback,
        "level_reason": "테스트",
        "is_explanation": is_explanation,
        "level": level,
    }


@pytest.fixture(autouse=True)
def _fast_and_clean(monkeypatch):
    """모든 테스트: 헤징 시간을 줄이고, 앞 테스트가 남긴 상태(느린 모델, 사용량 초과 모델, 요청 횟수)를 비운다."""
    monkeypatch.setattr(backend_app, "HEDGE_AFTER_SECONDS", HEDGE)
    monkeypatch.setattr(backend_app, "SLOW_CALL_HEDGE_AFTER_SECONDS", SLOW_HEDGE)
    monkeypatch.setattr(backend_app, "SECOND_HEDGE_GAP_SECONDS", GAP)
    backend_app._slow_until.clear()
    backend_app._day_exhausted_until.clear()
    security._requests_by_user.clear()
    security._token_cache.clear()
    yield
    backend_app._slow_until.clear()
    backend_app._day_exhausted_until.clear()


@pytest.fixture
def fake_gemini(monkeypatch):
    fake = FakeGemini()
    monkeypatch.setattr(backend_app.client.models, "generate_content", fake)
    yield fake
    fake.release()


@pytest.fixture
def api(monkeypatch, fake_gemini):
    """로그인 확인을 끈 Flask 테스트 클라이언트."""
    monkeypatch.setenv("AUTH_DISABLED", "1")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1000")
    monkeypatch.setenv("RATE_LIMIT_PER_DAY", "100000")
    return backend_app.app.test_client()
