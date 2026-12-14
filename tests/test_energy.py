"""에너지 (backend/energy.py): 대화와 문제 만들기에 에너지를 확인하고, 하쿠가 대답했을 때만 빼는지.

얼마를 빼고 언제 채워지는지는 DB 함수(supabase/2026-12-14_energy.sql)가 정한다. 여기서는 그 함수를 가짜로 바꾼다.
"""

from types import SimpleNamespace

import pytest
import requests

from backend import app as A
from backend import energy, security
from conftest import check_result

TOKEN = "good-token"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}
HISTORY = [{"role": "sensei", "text": "광합성이 뭐야?"}, {"role": "user", "text": "엽록체에서 빛으로 포도당을 만드는 거야"}]
DONT_KNOW = "음... 모르겠어. 힌트를 줄 수 있어?"


@pytest.fixture
def db(monkeypatch):
    """가짜 Supabase. energy 는 지금 에너지, rpc 는 부른 함수 이름들, mode 로 고장을 흉내 낸다."""
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    state = SimpleNamespace(energy=30, rpc=[], mode="ok", spend_mode="ok")

    def fake_post(url, headers, json, timeout):
        name = url.removeprefix("https://example.supabase.co/rest/v1/rpc/")
        assert headers == {"apikey": "anon", "Authorization": f"Bearer {TOKEN}"}  # 사용자의 토큰으로 부른다
        state.rpc.append(name)
        mode = state.spend_mode if name == "spend_chat_energy" else state.mode
        if mode == "down":
            raise requests.ConnectionError("down")
        if mode == "missing":
            return SimpleNamespace(status_code=404, json=lambda: {"code": "PGRST202", "message": "no function"})
        if mode == "broken":
            return SimpleNamespace(status_code=500, json=lambda: {"message": "boom"})
        body = {}
        if name == "spend_chat_energy":
            body["ok"] = state.energy >= 1
            state.energy -= 1 if body["ok"] else 0
        body |= {"energy": state.energy, "max": 30, "next_in": 1200 if state.energy < 30 else None, "chat_cost": 1, "quiz_cost": 3}
        return SimpleNamespace(status_code=200, json=lambda: body)

    monkeypatch.setattr(security, "_ask_supabase", lambda token: "u1")
    monkeypatch.setattr(energy.requests, "post", fake_post)
    return state


@pytest.fixture
def client(db, fake_gemini):
    fake_gemini.handlers["haku"] = lambda call: "그럼 빛이 없으면?"
    fake_gemini.handlers["CheckResult"] = lambda call: check_result()
    fake_gemini.handlers["HintResult"] = lambda call: {"answer": "엽록체", "hint": "초록색 부분을 떠올려 보세요."}
    fake_gemini.handlers["AnyQuizResult"] = lambda call: {
        "items": [{"reason": "r", "type": "blank", "question": "광합성은 (    )에서 일어난다.", "answers": ["엽록체"], "choices": [], "answer_index": -1}]
    }
    return A.app.test_client()


def chat(client, message="식물이 빛으로 양분을 만들어", **extra):
    return client.post("/ask-haku", json={"message": message, "history": HISTORY, **extra}, headers=HEADERS)


def quiz(client):
    return client.post("/generate-quiz", json={"history": HISTORY}, headers=HEADERS)


# ─── 대화 ───────────────────────────────────────────────────────────
def test_대화하면_1개를_쓰고_남은_에너지를_알려준다(client, db):
    body = chat(client).get_json()
    assert body["ok"] is True
    assert db.rpc == ["my_energy", "spend_chat_energy"]
    assert body["energy"]["energy"] == db.energy == 29


def test_틀린_설명과_모르겠어_버튼도_1개씩(client, db, fake_gemini):
    assert chat(client, DONT_KNOW, hint=True).get_json()["hint"]
    assert db.energy == 29
    fake_gemini.handlers["CheckResult"] = lambda call: check_result(is_correct=False, feedback="장소가 틀렸어요.")
    assert chat(client).get_json()["is_correct"] is False
    assert db.energy == 28


def test_에너지가_없으면_Gemini_를_부르지_않는다(client, db, fake_gemini):
    db.energy = 0
    res = chat(client)
    assert res.status_code == 402
    assert res.get_json() == {
        "ok": False,
        "no_energy": True,
        "error": "에너지가 부족해요. 대화하려면 에너지 1개가 필요한데 지금 0개 있어요. 약 20분 뒤에 1개가 채워져요.",
    }
    assert fake_gemini.calls == []


def test_학습과_상관없는_말은_빼지_않는다(client, db, fake_gemini):
    fake_gemini.handlers["CheckResult"] = lambda call: check_result(off_topic=True)
    assert chat(client, "히히 똥").get_json()["off_topic"] is True
    assert db.energy == 30


@pytest.mark.parametrize("broken_part", ["haku", "CheckResult"])
def test_대답을_못_받으면_빼지_않는다(client, db, fake_gemini, broken_part):
    def broken(call):
        raise RuntimeError("broken")

    fake_gemini.handlers[broken_part] = broken
    assert chat(client).get_json()["ok"] is False
    assert db.energy == 30


def test_기다리는_사이에_다_썼으면_대답을_보내지_않는다(client, db, fake_gemini):
    db.energy = 1

    def haku(call):
        db.energy = 0  # 다른 탭에서 먼저 씀
        return "그럼 빛이 없으면?"

    fake_gemini.handlers["haku"] = haku
    res = chat(client)
    assert res.status_code == 402
    assert "question" not in res.get_json()


# ─── 문제 만들기 ─────────────────────────────────────────────────────
def test_문제_만들기는_확인만_하고_빼지_않는다(client, db):
    # 빼는 것은 시험지 화면에서 문제를 열 때. (DB 의 open_quiz_item)
    assert len(quiz(client).get_json()["items"]) == 1
    assert db.rpc == ["my_energy"]
    assert db.energy == 30


def test_에너지가_3개보다_적으면_문제를_만들지_않는다(client, db, fake_gemini):
    db.energy = 2
    res = quiz(client)
    assert res.status_code == 402
    assert res.get_json()["no_energy"] is True
    assert "에너지 3개가 필요한데 지금 2개" in res.get_json()["error"]
    assert fake_gemini.calls == []

    db.energy = 3
    assert quiz(client).status_code == 200


# ─── 에너지를 확인할 수 없을 때 ─────────────────────────────────────────
def test_SQL_을_아직_실행하지_않았으면_에너지_없이_동작한다(client, db):
    db.mode = db.spend_mode = "missing"
    body = chat(client).get_json()
    assert body["ok"] is True
    assert "energy" not in body
    assert quiz(client).status_code == 200


@pytest.mark.parametrize("mode", ["down", "broken"])
def test_확인하지_못하면_503(client, db, fake_gemini, mode):
    db.mode = mode
    for res in (chat(client), quiz(client)):
        assert res.status_code == 503
        assert res.get_json() == {"ok": False, "error": energy.UNAVAILABLE_MESSAGE}
    assert fake_gemini.calls == []


def test_빼지_못해도_이미_받은_대답은_보낸다(client, db):
    db.spend_mode = "down"
    body = chat(client).get_json()
    assert body["ok"] is True
    assert body["question"] == "그럼 빛이 없으면?"


def test_AUTH_DISABLED_면_에너지를_보지_않는다(client, db, monkeypatch):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    assert chat(client).get_json()["ok"] is True
    assert db.rpc == []
