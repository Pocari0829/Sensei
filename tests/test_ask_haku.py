"""/ask-haku: 메시지 하나에 Gemini 를 몇 번 부르는지, 응답 모양이 맞는지.

메시지 종류별 Gemini 호출 수 (2026-12-13 기준)
    일반 설명          하쿠 + 정오 판별(수준 포함)        = 2번
    틀린 설명          + 하쿠 다시 묻기                  = 3번
    [더 쉽게] 버튼      하쿠                             = 1번
    [모르겠어] 버튼     하쿠 + 힌트                       = 2번
"""

import pytest

from backend import app as A
from backend import prompts
from conftest import check_result

EASIER = "방금 질문을 더 쉽게 다시 물어봐줄래?"
DONT_KNOW = "음... 모르겠어. 힌트를 줄 수 있어?"
HISTORY = [{"role": "sensei", "text": "광합성이 뭐야?"}]


@pytest.fixture
def gemini(fake_gemini):
    fake_gemini.handlers["haku"] = lambda call: "그럼 빛이 없으면 어떻게 돼?"
    fake_gemini.handlers["CheckResult"] = lambda call: check_result()
    fake_gemini.handlers["HintResult"] = lambda call: {"answer": "엽록체", "hint": "식물 세포 안의 초록색 부분을 떠올려 보세요."}
    return fake_gemini


def send(api, message, **extra):
    res = api.post("/ask-haku", json={"message": message, "history": HISTORY, **extra})
    return res.status_code, res.get_json()


def test_일반_설명은_하쿠와_정오_판별_두_번(api, gemini):
    status, body = send(api, "식물이 빛으로 양분을 만드는 거야")
    assert status == 200
    assert sorted(gemini.names()) == ["CheckResult", "haku"]
    assert body["ok"] is True
    assert body["question"] == "그럼 빛이 없으면 어떻게 돼?"
    assert body["is_correct"] is True
    assert body["concept"] == "광합성"
    # 대답 수준도 같은 호출에서 같이 온다 (예전 /judge-level 을 따로 부르지 않는다)
    assert body["is_explanation"] is True
    assert body["level"] == 3


def test_정오_판별에는_수준_판단_규칙이_들어간다(api, gemini):
    send(api, "식물이 빛으로 양분을 만드는 거야")
    check = next(c for c in gemini.calls if c.name == "CheckResult")
    assert check.system == prompts.CHECK_WITH_LEVEL
    # 하쿠의 마지막 질문과 이번 설명만 보낸다
    assert "하쿠의 질문: 광합성이 뭐야?" in check.text
    assert "사용자의 설명: 식물이 빛으로 양분을 만드는 거야" in check.text


def test_더_쉽게_버튼은_하쿠만_부른다(api, gemini):
    status, body = send(api, EASIER, easier=True)
    assert status == 200
    assert gemini.names() == ["haku"]
    assert body["is_correct"] is True
    assert body["is_explanation"] is False  # 수준 기록 안 함
    haku = gemini.calls[0]
    assert prompts.EASIER_PROMPT in haku.system


def test_모르겠어_버튼은_하쿠와_힌트만_부른다(api, gemini):
    status, body = send(api, DONT_KNOW, hint=True)
    assert status == 200
    assert sorted(gemini.names()) == ["HintResult", "haku"]
    assert body["hint"] == "식물 세포 안의 초록색 부분을 떠올려 보세요."
    assert body["is_explanation"] is False


def test_버튼_표시만_붙인_다른_말은_정오_판별을_한다(api, gemini):
    send(api, "ㅋㅋㅋ 아무 말", easier=True)
    assert "CheckResult" in gemini.names()


def test_버튼_문장이어도_버튼_표시가_없으면_정오_판별을_한다(api, gemini):
    send(api, EASIER)
    assert "CheckResult" in gemini.names()


def test_틀린_설명이면_하쿠에게_다시_묻는다(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(is_correct=False, feedback="장소가 틀렸어요.")

    def haku(call):
        return "어? 장소를 다시 생각해 볼래?" if "장소가 틀렸어요." in call.system else "미토콘드리아는 어디 있어?"

    gemini.handlers["haku"] = haku
    status, body = send(api, "광합성은 미토콘드리아에서 일어나")
    assert status == 200
    assert gemini.names().count("haku") == 2
    assert body["is_correct"] is False
    assert body["feedback"] == "장소가 틀렸어요."
    assert body["question"] == "어? 장소를 다시 생각해 볼래?"  # 틀린 말을 믿고 이어 묻는 첫 질문은 버린다
    assert body["level"] == 3  # 틀렸다고 수준을 깎지 않는다


def test_다시_묻기에_실패하면_기본_문장(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(is_correct=False, feedback="장소가 틀렸어요.")

    def haku(call):
        if "장소가 틀렸어요." in call.system:
            raise RuntimeError("broken")
        return "미토콘드리아는 어디 있어?"

    gemini.handlers["haku"] = haku
    _, body = send(api, "광합성은 미토콘드리아에서 일어나")
    assert body["ok"] is True
    assert body["question"] == A.HAKU_RETHINK_FALLBACK


def test_학습과_상관없는_말은_경고만(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(off_topic=True, is_explanation=False)
    _, body = send(api, "히히 똥")
    assert body == {"ok": True, "off_topic": True, "warning": A.OFF_TOPIC_MESSAGE}


def test_정오_판별에_실패하면_하쿠의_말도_보내지_않는다(api, gemini):
    def broken(call):
        raise RuntimeError("broken")

    gemini.handlers["CheckResult"] = broken
    _, body = send(api, "식물이 빛으로 양분을 만드는 거야")
    assert body["ok"] is False
    assert "question" not in body


def test_정오_판별이_사용량_초과면_사용량_안내(api, gemini):
    def quota(call):
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    gemini.handlers["CheckResult"] = quota
    _, body = send(api, "식물이 빛으로 양분을 만드는 거야")
    assert body == {"ok": False, "error": A.QUOTA_MESSAGE}


def test_하쿠가_빈_대답을_두_번_하면_기본_문장(api, gemini):
    gemini.handlers["haku"] = lambda call: "   "
    _, body = send(api, "식물이 빛으로 양분을 만드는 거야")
    assert body["question"] == A.HAKU_EMPTY_FALLBACK


def test_빈_메시지는_400(api, gemini):
    status, body = send(api, "   ")
    assert status == 400
    assert gemini.calls == []


def test_너무_긴_메시지는_400(api, gemini):
    status, body = send(api, "가" * (A.MAX_MESSAGE_CHARS + 1))
    assert status == 400
    assert body["error"] == A.TOO_LONG_MESSAGE
    assert gemini.calls == []


def test_수준은_1에서_5_사이로_맞춘다(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(level=9)
    _, body = send(api, "식물이 빛으로 양분을 만드는 거야")
    assert body["level"] == 5


def test_개념_이름은_따옴표를_빼고_20자로_자른다(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(concept="'" + "가" * 30 + "'")
    _, body = send(api, "식물이 빛으로 양분을 만드는 거야")
    assert body["concept"] == "가" * A.CONCEPT_MAX_LENGTH


def test_사용자_수준을_보내면_하쿠_지시에_들어간다(api, gemini):
    send(api, "식물이 빛으로 양분을 만드는 거야", level=4)
    haku = next(c for c in gemini.calls if c.name == "haku")
    assert prompts.LEVEL_PROMPT.format(level=4) in haku.system


def test_이상한_수준은_무시한다(api, gemini):
    send(api, "식물이 빛으로 양분을 만드는 거야", level=True)
    haku = next(c for c in gemini.calls if c.name == "haku")
    assert prompts.LEVEL_PROMPT.format(level=1) not in haku.system
