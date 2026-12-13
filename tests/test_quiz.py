"""/generate-quiz, /grade-quiz: 깨진 문제를 걸러 내는지, 응답 모양이 맞는지."""

import pytest

from backend import app as A
from conftest import SLOW_HEDGE

HISTORY = [
    {"role": "sensei", "text": "광합성이 뭐야?"},
    {"role": "user", "text": "엽록체에서 빛으로 포도당을 만드는 거야"},
]


def blank(question="빈칸에 들어갈 말은? 광합성은 (    )에서 일어난다.", answers=("엽록체",)):
    return {"reason": "r", "type": "blank", "question": question, "answers": list(answers), "choices": [], "answer_index": -1}


def choice(question="광합성이 일어나는 곳은?", choices=("엽록체", "미토콘드리아", "핵", "액포"), answer_index=0):
    return {"reason": "r", "type": "choice", "question": question, "answers": [], "choices": list(choices), "answer_index": answer_index}


def generate(api, **body):
    res = api.post("/generate-quiz", json={"history": HISTORY, **body})
    return res.status_code, res.get_json()


# ─── 문제 검사 (_blank_item / _choice_item) ─────────────────────────────
def test_빈칸_문제():
    item = A._blank_item(" 빈칸에 들어갈 말은? (  )와 (    ) ", [" 물 ", "빛", " "])
    assert item == {"type": "blank", "question": "빈칸에 들어갈 말은? (  )와 (    )", "answers": ["물", "빛"]}


@pytest.mark.parametrize(
    "question, answers",
    [
        ("빈칸이 없는 문제", ["엽록체"]),  # 빈칸 없음
        ("(    )와 (    )", ["물"]),  # 빈칸 2개, 정답 1개
        ("()에서 일어난다", ["엽록체"]),  # 괄호 안이 비어 있지 않으면(공백 없음) 빈칸이 아니다
    ],
)
def test_깨진_빈칸_문제는_버린다(question, answers):
    with pytest.raises(ValueError):
        A._blank_item(question, answers)


def test_객관식은_겹치는_보기를_빼도_정답은_그대로():
    item = A._choice_item("물음?", ["가", "", "가", "나"], 3)
    assert item == {"type": "choice", "question": "물음?", "choices": ["가", "나"], "answers": ["나"]}


@pytest.mark.parametrize(
    "question, choices, answer_index",
    [
        ("", ["가", "나"], 0),  # 지문 없음
        ("물음?", ["가", "나"], 5),  # 정답 번호가 범위 밖
        ("물음?", ["가", "나"], -1),
        ("물음?", ["가", ""], 1),  # 정답 보기가 빈 글
        ("물음?", ["가", "가"], 0),  # 겹치는 보기를 빼면 1개뿐
    ],
)
def test_깨진_객관식은_버린다(question, choices, answer_index):
    with pytest.raises(ValueError):
        A._choice_item(question, choices, answer_index)


# ─── /generate-quiz ─────────────────────────────────────────────────
@pytest.fixture
def gemini(fake_gemini):
    fake_gemini.handlers["AnyQuizResult"] = lambda call: {"items": [blank()]}
    return fake_gemini


def test_문제_하나를_만든다(api, gemini):
    status, body = generate(api)
    assert status == 200
    assert body == {
        "ok": True,
        "items": [{"type": "blank", "question": "빈칸에 들어갈 말은? 광합성은 (    )에서 일어난다.", "answers": ["엽록체"]}],
    }
    assert gemini.models() == ["quiz-1"]


def test_객관식도_만든다(api, gemini):
    gemini.handlers["AnyQuizResult"] = lambda call: {"items": [choice()]}
    _, body = generate(api)
    assert body["items"][0]["type"] == "choice"
    assert body["items"][0]["answers"] == ["엽록체"]


def test_여러_개를_줘도_첫_문제만(api, gemini):
    gemini.handlers["AnyQuizResult"] = lambda call: {"items": [blank(), choice()]}
    _, body = generate(api)
    assert len(body["items"]) == 1


def test_낼_내용이_없으면_빈_목록(api, gemini):
    gemini.handlers["AnyQuizResult"] = lambda call: {"items": []}
    _, body = generate(api)
    assert body == {"ok": True, "items": []}


def test_대화가_없으면_400(api, gemini):
    res = api.post("/generate-quiz", json={"history": []})
    assert res.status_code == 400
    assert gemini.calls == []


def test_깨진_한글이_섞인_문제는_버린다(api, gemini):
    # 조합용 자모(U+1100~U+11FF)로 쪼개진 "광". 혼잡할 때 Gemini 가 이런 글을 낸 적이 있다.
    broken = "\u1100\u116a\u11bc"
    gemini.handlers["AnyQuizResult"] = lambda call: {"items": [blank(question=f"빈칸에 들어갈 말은? {broken}합성은 (    )에서 일어난다.")]}
    status, body = generate(api)
    assert status == 500
    assert body["ok"] is False


def test_빈칸이_없는_문제는_버린다(api, gemini):
    gemini.handlers["AnyQuizResult"] = lambda call: {"items": [blank(question="광합성은 어디서 일어나?")]}
    status, body = generate(api)
    assert status == 500
    assert body["ok"] is False


def test_마지막_수단_모델로_만들면_안내를_붙인다(api, gemini):
    def handler(call):
        if call.model != "quiz-4":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return {"items": [blank()]}

    gemini.handlers["AnyQuizResult"] = handler
    _, body = generate(api)
    assert body["notice"] == A.QUIZ_FALLBACK_NOTICE


def test_문제_생성은_헤징을_더_늦게_한다(api, gemini):
    # 평소 4~6초 걸리는 문제 생성이 하쿠용 헤징 시간(5초)에 걸려 두 번 불리지 않게 (실제 6초)
    gemini.delays["quiz-1"] = SLOW_HEDGE * 0.8
    generate(api)
    assert gemini.models() == ["quiz-1"]


def test_개념_복습이면_그_개념을_묻게_한다(api, gemini):
    generate(api, focus="  " + "펩타이드 결합" + "가" * 100)
    text = gemini.calls[0].text
    focus = ("펩타이드 결합" + "가" * 100)[: A.FOCUS_MAX_CHARS]
    assert f"'{focus}' 개념을 묻는 문제" in text


def test_이미_낸_문제는_겹치지_않게_보낸다(api, gemini):
    previous = [f"문제 {i} (    )" for i in range(40)]
    generate(api, previous=previous)
    text = gemini.calls[0].text
    assert "문제 39" in text
    assert "문제 9 " not in text  # 최근 PREVIOUS_LIMIT(30)개만
    assert "[빈칸 주관식] 문제 39" in text


def test_유형을_정해_보내면_그_유형으로만(api, gemini):
    gemini.handlers["ChoiceResult"] = lambda call: {
        "items": [{"question": "광합성이 일어나는 곳은?", "choices": ["엽록체", "핵"], "answer_index": 0}]
    }
    _, body = generate(api, type="choice")
    assert gemini.names() == ["ChoiceResult"]
    assert body["items"][0]["type"] == "choice"


# ─── /grade-quiz ────────────────────────────────────────────────────
def grade(api, items):
    res = api.post("/grade-quiz", json={"items": items})
    return res.status_code, res.get_json()


def test_채점(api, fake_gemini):
    fake_gemini.handlers["GradeResult"] = lambda call: {
        "results": [{"index": 0, "reason": "r", "is_correct": True}, {"index": 1, "reason": "r", "is_correct": False}]
    }
    items = [{"question": "q", "answers": ["S"], "user_answer": "황"}, {"question": "q", "answers": ["물"], "user_answer": "불"}]
    status, body = grade(api, items)
    assert status == 200
    assert body == {"ok": True, "results": [True, False]}


def test_빠뜨린_문제는_오답(api, fake_gemini):
    fake_gemini.handlers["GradeResult"] = lambda call: {"results": [{"index": 1, "reason": "r", "is_correct": True}]}
    items = [{"question": "q", "answers": ["a"], "user_answer": "a"}] * 2
    _, body = grade(api, items)
    assert body["results"] == [False, True]


@pytest.mark.parametrize(
    "items",
    [None, [], ["문자열"], [{"question": "q", "answers": ["a"], "user_answer": "a"}] * (A.GRADE_ITEMS_LIMIT + 1)],
)
def test_이상한_채점_요청은_400(api, fake_gemini, items):
    status, body = grade(api, items)
    assert status == 400
    assert body["ok"] is False
    assert fake_gemini.calls == []
