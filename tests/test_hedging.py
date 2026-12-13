"""모델 고르기와 헤징 (_generate_with_models).

목표: 평소에는 한 모델만 부르고, 모델이 멈추거나 실패해도 사용자는 15초 안에 답을 받는다.
시간은 conftest 의 비율대로 줄였다. (HEDGE 0.2초 = 실제 5초, SLOW_HEDGE 0.3초 = 실제 6초, GAP 0.05초 = 실제 1초)
"""

import time

import pytest

from backend import app as A
from conftest import GAP, HEDGE, SLOW_HEDGE

MODELS = ["m1", "m2", "m3", "m4"]


def ask(models=MODELS, hedge_after=None):
    """하쿠처럼 글로 답을 받는다. 돌려주는 것: (답, 맨 뒤 모델로 받았는지, 걸린 시간)"""
    started = time.monotonic()
    value, used_last = A._generate_with_models(models, [], "system", hedge_after=hedge_after)
    return value, used_last, time.monotonic() - started


@pytest.fixture
def gemini(fake_gemini):
    fake_gemini.handlers["haku"] = lambda call: f"answer from {call.model}"
    return fake_gemini


def test_평소에는_첫_모델_하나만_부른다(gemini):
    value, used_last, _ = ask()
    assert value == "answer from m1"
    assert gemini.models() == ["m1"]
    assert used_last is False


def test_첫_모델이_실패하면_헤징을_기다리지_않고_바로_다음_모델(gemini):
    def handler(call):
        if call.model == "m1":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return f"answer from {call.model}"

    gemini.handlers["haku"] = handler
    value, _, seconds = ask()
    assert value == "answer from m2"
    assert gemini.models() == ["m1", "m2"]
    assert seconds < HEDGE  # 헤징 시간까지 기다리지 않았다


def test_헤징_시간_안에_답하면_다른_모델을_부르지_않는다(gemini):
    gemini.delays["m1"] = HEDGE * 0.5
    value, _, _ = ask()
    assert value == "answer from m1"
    assert gemini.models() == ["m1"]


def test_첫_모델이_조금_느리면_두_모델까지만_부른다(gemini):
    # 헤징 시간과 두 번째 헤징 사이에 답하는 경우 (실제로는 5~6초 사이)
    gemini.delays["m1"] = HEDGE + GAP * 0.5
    gemini.delays["m2"] = 1.0
    value, _, _ = ask()
    assert value == "answer from m1"
    assert gemini.models() == ["m1", "m2"]


def test_앞의_두_모델이_멈춰도_세_번째_모델이_제때_시작한다(gemini):
    # 2026-12-13 실제로 있었던 일: 3.5-flash, 3.6-flash 가 둘 다 24초 뒤 504. 세 번째 모델은 7.7초 걸림.
    third = 0.3
    gemini.delays.update({"m1": gemini.STUCK, "m2": gemini.STUCK, "m3": third})
    value, _, seconds = ask(hedge_after=SLOW_HEDGE)
    assert value == "answer from m3"
    starts = {c.model: c.started for c in gemini.calls}
    assert starts["m2"] == pytest.approx(SLOW_HEDGE, abs=0.1)
    assert starts["m3"] == pytest.approx(SLOW_HEDGE + GAP, abs=0.1)
    # 실제 비율로 6초 + 1초 + 7.7초 = 14.7초 → 15초 안
    assert seconds < SLOW_HEDGE + GAP + third + 0.15


def test_동시에_기다리는_모델은_셋까지(gemini):
    gemini.delays.update({m: gemini.STUCK for m in ["m1", "m2", "m3"]})
    gemini.delays["m4"] = 0

    def handler(call):
        return f"answer from {call.model}"

    gemini.handlers["haku"] = handler
    # m1~m3 이 모두 멈춰 있으면 넷째 모델은 부르지 않는다. 0.6초 동안 지켜본다.
    import threading

    result = {}
    t = threading.Thread(target=lambda: result.update(v=ask()), daemon=True)
    t.start()
    time.sleep(0.6)
    assert gemini.models() == ["m1", "m2", "m3"]
    gemini.release()  # 멈춘 모델이 실패하면 그제야 m4 를 부른다
    t.join(5)
    assert result["v"][0] == "answer from m4"


def test_다른_모델이_먼저_답하면_멈춘_모델은_다음_요청에서_뒤로_밀린다(gemini):
    gemini.delays["m1"] = gemini.STUCK
    assert ask()[0] == "answer from m2"
    assert "m1" in A._slow_until

    # 다음 요청은 m2 부터. m1 은 아직 멈춰 있지만 부르지 않는다.
    gemini.reset()
    assert ask()[0] == "answer from m2"
    assert gemini.models() == ["m2"]


def test_시간_초과로_실패한_모델은_뒤로_밀린다(gemini):
    def handler(call):
        if call.model == "m1":
            raise RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired before operation could complete.")
        return f"answer from {call.model}"

    gemini.handlers["haku"] = handler
    assert ask()[0] == "answer from m2"
    gemini.reset()
    assert ask()[0] == "answer from m2"
    assert gemini.models() == ["m2"]


def test_뒤로_밀린_모델도_빼지는_않는다(gemini):
    # m1 은 느린 모델로 표시돼 있지만, 나머지가 모두 실패하면 결국 m1 에게도 묻는다.
    A._slow_until["m1"] = time.time() + 600

    def handler(call):
        if call.model == "m1":
            return "answer from m1"
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    gemini.handlers["haku"] = handler
    assert ask(["m1", "m2", "m3"])[0] == "answer from m1"
    assert gemini.models()[0] == "m2"


def test_하루_사용량을_다_쓴_모델은_건너뛴다(gemini):
    def handler(call):
        if call.model == "m1":
            raise RuntimeError("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel")
        return f"answer from {call.model}"

    gemini.handlers["haku"] = handler
    ask()
    gemini.reset()
    assert ask()[0] == "answer from m2"
    assert "m1" not in gemini.models()


def test_맨_뒤_모델은_사용량을_다_써도_건너뛰지_않는다(gemini):
    A._day_exhausted_until["m2"] = time.time() + 600
    value, used_last, _ = ask(["m2"])
    assert value == "answer from m2"
    assert used_last is False  # 모델이 하나뿐이면 "마지막 수단" 안내를 띄우지 않는다


def test_맨_뒤_모델로_받으면_알려준다(gemini):
    def handler(call):
        if call.model != "m3":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return "answer from m3"

    gemini.handlers["haku"] = handler
    value, used_last, _ = ask(["m1", "m2", "m3"])
    assert value == "answer from m3"
    assert used_last is True


def test_맨_뒤_모델은_혼잡하면_다시_시도한다(gemini, monkeypatch):
    monkeypatch.setattr(A.time, "sleep", lambda seconds: None)  # 재시도 사이 2초, 4초 기다림을 건너뛴다
    tries = {"m2": 0}

    def handler(call):
        if call.model == "m1":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        tries["m2"] += 1
        if tries["m2"] < 3:
            raise RuntimeError("503 UNAVAILABLE")
        return "answer from m2"

    gemini.handlers["haku"] = handler
    assert ask(["m1", "m2"])[0] == "answer from m2"
    assert tries["m2"] == 3


def test_모두_실패하면_마지막_오류를_올린다(gemini):
    def handler(call):
        raise RuntimeError(f"broken {call.model}")

    gemini.handlers["haku"] = handler
    with pytest.raises(RuntimeError, match="broken"):
        ask(["m1", "m2", "m3"])
    assert sorted(gemini.models()) == ["m1", "m2", "m3"]


@pytest.mark.parametrize(
    "message, expected",
    [
        ("504 DEADLINE_EXCEEDED", True),
        ("Request timed out", True),
        ("429 RESOURCE_EXHAUSTED", False),
        ("503 UNAVAILABLE", False),
    ],
)
def test_시간_초과_오류_알아보기(message, expected):
    assert A._is_timeout_error(RuntimeError(message)) is expected
