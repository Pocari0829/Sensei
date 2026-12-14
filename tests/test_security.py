"""로그인 확인과 요청 제한 (backend/security.py, app.protect_gemini_routes).

Gemini 를 부르는 주소는 로그인한 사용자만, 정해진 횟수까지만 쓸 수 있어야 한다.
Supabase 에 묻는 부분(requests.get)은 가짜로 바꾼다.
"""

from types import SimpleNamespace

import pytest
import requests

from backend import app as A
from backend import energy, security
from conftest import check_result

GOOD = "good-token"


@pytest.fixture
def supabase(monkeypatch):
    """가짜 Supabase /auth/v1/user. GOOD 토큰이면 사용자 u1, 아니면 401. 부른 횟수를 센다."""
    monkeypatch.delenv("AUTH_DISABLED", raising=False)
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1000")
    monkeypatch.setenv("RATE_LIMIT_PER_DAY", "100000")
    state = SimpleNamespace(calls=0, down=False)

    def fake_get(url, headers, timeout):
        state.calls += 1
        if state.down:
            raise requests.ConnectionError("down")
        assert url == "https://example.supabase.co/auth/v1/user"
        if headers["Authorization"] == f"Bearer {GOOD}":
            return SimpleNamespace(status_code=200, json=lambda: {"id": "u1"})
        return SimpleNamespace(status_code=401, json=lambda: {})

    monkeypatch.setattr(security.requests, "get", fake_get)
    # 에너지는 여기서 보지 않는다. (test_energy.py) 에너지 기능이 꺼진 것으로 둔다.
    monkeypatch.setattr(energy, "_call", lambda name, headers: None)
    return state


@pytest.fixture
def client(supabase, fake_gemini):
    fake_gemini.handlers["haku"] = lambda call: "그럼 빛이 없으면?"
    fake_gemini.handlers["CheckResult"] = lambda call: check_result()
    return A.app.test_client()


def post(client, token=None, path="/ask-haku"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post(path, json={"message": "식물이 빛으로 양분을 만들어", "history": []}, headers=headers)


def test_토큰이_없으면_401(client, fake_gemini):
    res = post(client)
    assert res.status_code == 401
    assert res.get_json() == {"ok": False, "error": security.LOGIN_REQUIRED_MESSAGE, "auth": True}
    assert fake_gemini.calls == []


def test_가짜_토큰이면_401(client, fake_gemini):
    res = post(client, "fake-token")
    assert res.status_code == 401
    assert fake_gemini.calls == []


def test_진짜_토큰이면_통과(client):
    res = post(client, GOOD)
    assert res.status_code == 200
    assert res.get_json()["ok"] is True


def test_확인한_토큰은_기억해서_다시_묻지_않는다(client, supabase):
    post(client, GOOD)
    post(client, GOOD)
    assert supabase.calls == 1


@pytest.mark.parametrize("path", sorted(A.PROTECTED_PATHS))
def test_Gemini_를_부르는_주소는_모두_막는다(client, path):
    assert post(client, path=path).status_code == 401


def test_Supabase_가_안_되면_503(client, supabase):
    supabase.down = True
    res = post(client, GOOD)
    assert res.status_code == 503
    assert res.get_json()["error"] == security.AUTH_UNAVAILABLE_MESSAGE


def test_Supabase_설정이_비어_있으면_통과시키지_않는다(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "")
    assert post(client, GOOD).status_code == 503


def test_브라우저의_확인_요청_OPTIONS_는_토큰_없이_통과(client):
    res = client.options("/ask-haku", headers={"Origin": "http://localhost:8000", "Access-Control-Request-Method": "POST"})
    assert res.status_code == 200


def test_1분_요청_제한(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    assert post(client, GOOD).status_code == 200
    assert post(client, GOOD).status_code == 200
    res = post(client, GOOD)
    assert res.status_code == 429
    assert res.get_json() == {"ok": False, "error": security.RATE_LIMIT_MINUTE_MESSAGE, "rate_limited": True}


def test_하루_요청_제한(client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_DAY", "1")
    assert post(client, GOOD).status_code == 200
    res = post(client, GOOD)
    assert res.status_code == 429
    assert res.get_json()["error"] == security.RATE_LIMIT_DAY_MESSAGE


def test_요청_제한은_사용자마다_따로():
    for _ in range(3):
        assert security.check_rate_limit("a") is None
    assert security.check_rate_limit("b") is None


def test_막힌_요청은_횟수에_세지_않는다(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    assert security.check_rate_limit("a") is None
    for _ in range(3):
        assert security.check_rate_limit("a") == security.RATE_LIMIT_MINUTE_MESSAGE
    assert len(security._requests_by_user["a"]) == 1


def test_AUTH_DISABLED_면_로그인_확인을_건너뛴다(client, monkeypatch, supabase):
    monkeypatch.setenv("AUTH_DISABLED", "1")
    assert post(client).status_code == 200
    assert supabase.calls == 0


def test_사용량_초과_오류는_짧은_안내로_바꾼다(client, fake_gemini):
    def quota(call):
        raise RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota'}}")

    fake_gemini.handlers["haku"] = quota
    res = post(client, GOOD)
    assert res.status_code == 429
    assert res.get_json() == {"ok": False, "error": A.QUOTA_MESSAGE}


def test_서버_확인_주소는_로그인_없이_열리고_비밀_값은_주지_않는다(client, monkeypatch, fake_gemini):
    monkeypatch.setenv("GEMINI_API_KEY", "secret-key")
    res = client.get("/")
    body = res.get_json()
    assert res.status_code == 200
    assert body["ok"] is True and body["gemini_key"] is True and body["supabase"] is True
    assert body["auth_disabled"] is False
    assert "secret-key" not in res.get_data(as_text=True)
    assert fake_gemini.calls == []
