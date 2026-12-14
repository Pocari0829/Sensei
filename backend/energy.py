"""에너지: 대화하고 문제를 만들 때 쓰는 포인트.

규칙(얼마를 쓰고, 언제 채워지는지)과 실제 계산은 모두 DB 안에 있다. (supabase/2026-12-14_energy.sql)
여기서는 사용자의 로그인 토큰으로 그 함수를 부르기만 한다. 그래서 새 환경변수는 필요 없다.

    /ask-haku        require(chat_cost) → Gemini → 하쿠가 대답했으면 spend_chat()
    /generate-quiz   require(quiz_cost) → Gemini. 여기서는 빼지 않는다.
                     문제 값은 사용자가 시험지 화면에서 그 문제를 열 때 뺀다. (frontend/src/scripts/energy.js 의 openQuizItem)
                     채팅에서 미리 만들어 둔 문제의 값이 모르는 사이에 빠지지 않게.

Gemini 를 부른 "뒤에" 빼는 이유: 대답을 받지 못했는데(혼잡, 오류) 에너지만 빠지면 안 되므로.
"""

import logging
import os

import requests

try:
    import backend.security as security
except ModuleNotFoundError as e:
    if e.name != "backend":
        raise
    import security

log = logging.getLogger(__name__)

UNAVAILABLE_MESSAGE = "에너지를 확인하지 못했어요. 잠시 후 다시 시도해 주세요."


class EnergyError(Exception):
    """에너지가 모자라거나(402) 확인하지 못했다(503). status 는 HTTP 상태 코드, message 는 화면에 보여줄 문구."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _call(name, headers):
    """DB 의 에너지 함수를 사용자의 토큰으로 부른다. 돌려주는 것: {energy, max, refill_seconds, next_in, chat_cost, quiz_cost, ...}

    에너지 기능을 쓰지 않을 때는 None: 로그인 확인을 끈 개발 모드이거나, SQL 을 아직 실행하지 않아서 함수가 없을 때.
    부르지 못하면 EnergyError(503).
    """
    if security.auth_disabled():
        return None

    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    try:
        res = requests.post(
            f"{url}/rest/v1/rpc/{name}",
            headers={"apikey": os.getenv("SUPABASE_ANON_KEY", ""), "Authorization": headers.get("Authorization", "")},
            json={},
            timeout=security.SUPABASE_TIMEOUT_SECONDS,
        )
        data = res.json()
    except (requests.RequestException, ValueError) as e:
        log.warning("에너지 확인 요청 실패 (%s): %s", name, e)
        raise EnergyError(503, UNAVAILABLE_MESSAGE) from e

    if res.status_code == 404 and data.get("code") == "PGRST202":
        log.warning("에너지 함수가 DB 에 없어서 에너지 없이 진행함 (supabase/2026-12-14_energy.sql 을 실행할 것)")
        return None
    if res.status_code != 200:
        log.warning("에너지 확인 응답이 이상함 (%s): HTTP %s %s", name, res.status_code, str(data)[:200])
        raise EnergyError(503, UNAVAILABLE_MESSAGE)
    return data


def _shortage(status, cost, action):
    """에너지가 모자랄 때의 오류. 화면(energy.js 의 shortageMessage)과 같은 문구."""
    message = f"에너지가 부족해요. {action} 에너지 {cost}개가 필요한데 지금 {status['energy']}개 있어요."
    if status.get("next_in"):
        message += f" 약 {max(1, round(status['next_in'] / 60))}분 뒤에 1개가 채워져요."
    return EnergyError(402, message)


def require_chat(headers):
    """대화 한 번을 할 에너지가 있는지 확인만 한다. 모자라면 EnergyError."""
    status = _call("my_energy", headers)
    if status and status["energy"] < status["chat_cost"]:
        raise _shortage(status, status["chat_cost"], "대화하려면")


def require_quiz(headers):
    """문제 한 개를 만들 에너지가 있는지 확인만 한다. 모자라면 EnergyError."""
    status = _call("my_energy", headers)
    if status and status["energy"] < status["quiz_cost"]:
        raise _shortage(status, status["quiz_cost"], "문제를 만들려면")


def spend_chat(headers):
    """대화 한 번 값을 뺀다. 돌려주는 것: 남은 에너지 {energy, max, next_in, ...}. 에너지를 쓰지 않으면 None.

    동시에 여러 번 보내서 그사이 다 써 버렸으면 EnergyError(402).
    잠깐 연결이 안 되어 빼지 못했으면 이미 받은 하쿠의 대답은 보내 준다. (기록만 남긴다)
    """
    try:
        status = _call("spend_chat_energy", headers)
    except EnergyError:
        log.warning("대화 에너지를 빼지 못했지만 대답은 보냄")
        return None
    if status and not status["ok"]:
        raise _shortage(status, status["chat_cost"], "대화하려면")
    return status
