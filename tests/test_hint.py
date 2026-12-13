"""[모르겠어] 힌트: 정답 단어가 힌트에 들어가면 안 된다.

2026-12-13 에 "적혈구가 산소와 결합할 때…" 처럼 정답이 그대로 들어간 힌트가 나와서,
Gemini 에게 정답(answer)도 같이 받고 힌트에 들어 있으면 다시 만들게 했다. (HINT_ATTEMPTS 번까지)
"""

import pytest

from backend import app as A

DONT_KNOW = "음... 모르겠어. 힌트를 줄 수 있어?"
HISTORY = [{"role": "sensei", "text": "산소는 피 속에서 뭐가 옮겨?"}]


@pytest.mark.parametrize(
    "hint, answer, leaks",
    [
        ("적혈구가 산소와 결합할 때를 떠올려 보세요.", "적혈구", True),
        ("적 혈구 를 떠올려 보세요.", "적혈구", True),  # 띄어쓰기는 무시
        ("헤모글로빈을 떠올려 보세요.", "적혈구, 헤모글로빈", True),  # 정답이 여럿
        ("피 속의 붉은 세포를 떠올려 보세요.", "적혈구", False),
        ("피를 떠올려 보세요.", "피", False),  # 한 글자 정답은 보지 않는다 (우연히 겹치기 쉬움)
        ("아무 힌트", "", False),
    ],
)
def test_힌트에_정답이_들어있는지(hint, answer, leaks):
    assert A._contains_answer(hint, answer) is leaks


@pytest.fixture
def gemini(fake_gemini):
    fake_gemini.handlers["haku"] = lambda call: "헉, 나도 몰라!"
    return fake_gemini


def test_정답이_새면_다시_만든다(gemini):
    hints = iter(
        [
            {"answer": "적혈구", "hint": "적혈구를 떠올려 보세요."},
            {"answer": "적혈구", "hint": "피 속의 붉은 세포를 떠올려 보세요."},
        ]
    )
    gemini.handlers["HintResult"] = lambda call: next(hints)
    assert A._make_hint(HISTORY) == "피 속의 붉은 세포를 떠올려 보세요."
    assert gemini.names() == ["HintResult", "HintResult"]
    # 두 번째 요청에는 방금 힌트에 정답이 있었다고 알려 준다
    assert "적혈구" in gemini.calls[1].text and "빼고 다시" in gemini.calls[1].text


def test_두_번_다_새면_힌트를_보내지_않는다(api, gemini):
    gemini.handlers["HintResult"] = lambda call: {"answer": "적혈구", "hint": "적혈구를 떠올려 보세요."}
    res = api.post("/ask-haku", json={"message": DONT_KNOW, "history": HISTORY, "hint": True})
    body = res.get_json()
    assert body["ok"] is True
    assert body["question"] == "헉, 나도 몰라!"
    assert "hint" not in body
    assert gemini.names().count("HintResult") == A.HINT_ATTEMPTS


def test_힌트를_만들지_못해도_하쿠의_말은_보낸다(api, gemini):
    def broken(call):
        raise RuntimeError("broken")

    gemini.handlers["HintResult"] = broken
    body = api.post("/ask-haku", json={"message": DONT_KNOW, "history": HISTORY, "hint": True}).get_json()
    assert body["ok"] is True
    assert "hint" not in body


def test_연달아_요청하면_더_구체적으로_달라고_한다(gemini):
    gemini.handlers["HintResult"] = lambda call: {"answer": "적혈구", "hint": "피 속의 붉은 세포를 떠올려 보세요."}
    history = HISTORY + [
        {"role": "user", "text": DONT_KNOW},
        {"role": "sensei", "text": "헉, 나도 몰라!"},
    ]
    A._make_hint(history)
    assert "연달아 2번째" in gemini.calls[0].text


def test_처음_요청이면_연달아_문구가_없다(gemini):
    gemini.handlers["HintResult"] = lambda call: {"answer": "적혈구", "hint": "피 속의 붉은 세포를 떠올려 보세요."}
    A._make_hint(HISTORY)
    assert "연달아" not in gemini.calls[0].text


def test_설명을_하면_연달아_횟수가_다시_시작한다():
    history = [
        {"role": "user", "text": DONT_KNOW},
        {"role": "sensei", "text": "헉"},
        {"role": "user", "text": "산소는 적혈구가 옮겨"},
        {"role": "sensei", "text": "그렇구나"},
        {"role": "user", "text": DONT_KNOW},
    ]
    assert A._hint_requests_in_a_row(history) == 1


def test_힌트는_120자로_자른다(gemini):
    gemini.handlers["HintResult"] = lambda call: {"answer": "적혈구", "hint": "가" * 300}
    assert len(A._make_hint(HISTORY)) == A.HINT_MAX_CHARS
