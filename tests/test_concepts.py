"""개념 이름 맞추기: 같은 개념이 이름만 달라 빈틈 기록(gap_records)에 따로 쌓이지 않게.

프론트(chat.js)가 "전에 다룬 개념 이름" 을 concepts 로 보내면
    1) 정오 판별(Gemini)에게 그 목록을 같이 보여 주고, 같은 개념이면 그 이름을 쓰게 한다.
    2) 그래도 띄어쓰기·대소문자만 다르게 오면 백엔드가 전에 쓰던 이름으로 바꾼다.
"""

import pytest

from backend import app as A
from conftest import check_result

HISTORY = [{"role": "sensei", "text": "단백질은 뭘로 이루어져 있어?"}]


@pytest.fixture
def gemini(fake_gemini):
    fake_gemini.handlers["haku"] = lambda call: "그럼 그 결합은 어떻게 생겨?"
    fake_gemini.handlers["CheckResult"] = lambda call: check_result(concept="펩타이드결합")
    return fake_gemini


def send(api, concepts, path="/ask-haku"):
    body = {"message": "아미노산이 펩타이드 결합으로 이어진 거야", "history": HISTORY, "concepts": concepts}
    return api.post(path, json=body).get_json()


def test_전에_다룬_개념을_정오_판별에_보여준다(api, gemini):
    send(api, ["펩타이드 결합", "아미노산"])
    check = next(c for c in gemini.calls if c.name == "CheckResult")
    assert "이 학생이 전에 다룬 개념: 펩타이드 결합, 아미노산" in check.text


def test_개념_목록은_딴소리_판단에_쓰지_않게_한다(api, gemini):
    # 목록이 과학 개념뿐일 때 'ComfyUI 는 오픈소스 툴이야' 같은 다른 분야 설명이 딴소리로 걸린 적이 있다.
    send(api, ["광합성"])
    check = next(c for c in gemini.calls if c.name == "CheckResult")
    assert "is_off_topic 을 true 로 하지 마" in check.text


def test_목록이_없으면_보여주지_않는다(api, gemini):
    send(api, [])
    check = next(c for c in gemini.calls if c.name == "CheckResult")
    assert "전에 다룬 개념" not in check.text


@pytest.mark.parametrize("path", ["/ask-haku", "/check-system"])
def test_띄어쓰기만_다르면_전에_쓰던_이름으로(api, gemini, path):
    body = send(api, ["펩타이드 결합"], path)
    assert body["concept"] == "펩타이드 결합"


def test_대소문자만_달라도_전에_쓰던_이름으로(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(concept="dna")
    assert send(api, ["DNA"])["concept"] == "DNA"


def test_다른_개념이면_새_이름_그대로(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(concept="판의 이동")
    assert send(api, ["판 구조론"])["concept"] == "판의 이동"


def test_개념이_없으면_빈_이름(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(concept="", is_explanation=False)
    assert send(api, ["펩타이드 결합"])["concept"] == ""


def test_틀린_설명에도_전에_쓰던_이름(api, gemini):
    gemini.handlers["CheckResult"] = lambda call: check_result(is_correct=False, concept="펩타이드결합", feedback="틀렸어요")
    body = send(api, ["펩타이드 결합"])
    assert body["is_correct"] is False
    assert body["concept"] == "펩타이드 결합"


@pytest.mark.parametrize(
    "raw, expected",
    [
        (None, []),
        ("펩타이드 결합", []),  # 목록이 아니면 무시
        ([" '광합성' ", "광 합성", "", 3, None, "기압"], ["광합성", "기압"]),  # 다듬고, 같은 개념은 한 번만
        (["가" * 40], ["가" * A.CONCEPT_MAX_LENGTH]),  # 길면 자른다
    ],
)
def test_보내온_개념_목록_다듬기(raw, expected):
    assert A._known_concepts({"concepts": raw}) == expected


def test_개념_목록은_최대_30개():
    names = [f"개념{i}" for i in range(50)]
    assert A._known_concepts({"concepts": names}) == names[: A.KNOWN_CONCEPTS_LIMIT]
