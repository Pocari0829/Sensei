"""Sensei 백엔드 (Flask + Gemini).

주소는 6개다.
    GET  /               서버가 켜져 있는지 확인 (배포 확인용. Gemini 를 부르지 않는다)
    POST /ask-haku       사용자의 설명 → 하쿠의 꼬리질문 + 정오 판별·대답 수준 (둘을 동시에 부른다)
    POST /check-system   정오 판별만 따로
    POST /generate-quiz  지금까지의 대화 → 문제 1개 (빈칸 또는 객관식)
    POST /grade-quiz     빈칸 주관식 답 → 맞았는지 (표기만 다른 답도 정답으로)
    POST /judge-level    사용자의 대답 하나 → 어느 학교급 수준의 설명인지 (레벨 1~5). 채팅은 이제 /ask-haku 에서 같이 받는다

/ask-haku 로 메시지가 오면 아래 순서로 지나간다. 이 파일도 같은 순서로 적혀 있다.
    1) ask_haku()             정오 판별(_check)과 하쿠의 꼬리질문을 동시에 부른다. (하쿠는 판정을 모르므로 기다릴 필요가 없다)
                              판정은 응답의 is_correct / feedback 으로 따로 보내고, 프론트가 "시스템 알림" 박스에 띄운다.
    2) replace_quota_error()  Gemini 사용량 초과였다면 긴 영어 오류를 짧은 안내 문구로 바꾼다.

하쿠 / 정오 판별 / 문제 생성 / 수준 판단은 서로 다른 Gemini 호출이고, 각자의 프롬프트는 prompts.py 에 있다.
"""

import json
import logging
import os
import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from typing import Literal

from dotenv import load_dotenv
load_dotenv()

from flask import Flask, jsonify, request
from google import genai             
from google.genai import types
from flask_cors import CORS
from pydantic import BaseModel, Field

# 저장소 맨 위에서 실행할 때(python -m backend.app, gunicorn backend.app:app, 테스트)는 backend 패키지로,
# Vercel 처럼 backend 폴더가 프로젝트 맨 위일 때는 같은 폴더의 파일로 불러온다. (DEPLOY.md)
try:
    import backend.energy as energy
    import backend.prompts as prompts
    import backend.security as security
except ModuleNotFoundError as e:
    if e.name != "backend":
        raise
    import energy
    import prompts
    import security


# ─────────────────────────────────────────────
# 설정
# ─────────────────────────────────────────────
app = Flask(__name__)
# 허용한 프론트 주소(FRONTEND_ORIGINS)에서 온 요청만 브라우저가 응답을 읽을 수 있다. (backend/security.py)
CORS(app, origins=security.allowed_origins())
# Gemini 통신 객체. 함수 밖에 두어 서버 시작 시 1회만 생성하고 계속 재사용한다.
# 함수 안에 넣으면 요청마다 새로 만들어져 느려진다.

# 괄호를 비워두면 라이브러리가 알아서 환경변수에서 'GEMINI_API_KEY'를 찾아서 사용합니다.
client = genai.Client()

# 이쪽은 getenv + 기본값. .env 에 없어도 일단 돌아가야 하므로.
# 모델명은 자주 바뀌니 코드에 박지 말고 .env 에서만 관리한다.


def _model_list(name, default):
    """.env 의 모델 설정을 목록으로 읽는다. 쉼표로 여러 개를 적으면 앞에서부터 시도한다. (_generate_with_models)"""
    return [m.strip() for m in os.getenv(name, default).split(",") if m.strip()]


# 아래 설정들은 쉼표로 여러 모델을 적을 수 있다. 앞에서부터 시도하고, 사용량 초과·혼잡·시간 초과면 다음 모델로 넘어간다.
# 무료 사용량은 모델마다 따로라서, 여러 개를 적으면 한도를 합쳐 쓰는 효과가 난다.
# 하쿠 꼬리질문. 예) HAKU_MODEL=gemini-3.5-flash-lite,gemini-3.1-flash-lite
HAKU_MODELS = _model_list("HAKU_MODEL", "gemini-3-flash-preview")
# 정오 판별. 예) CHECK_MODEL=gemini-3.5-flash-lite,gemini-3.1-flash-lite
CHECK_MODELS = _model_list("CHECK_MODEL", "gemini-3-flash-preview")
# 문제 생성. .env 에 QUIZ_MODEL 이 없으면 정오 판별과 같은 모델을 쓴다.
#   예) QUIZ_MODEL=gemini-3.5-flash,gemini-3.6-flash,gemini-3.1-flash-lite
# 맨 뒤 모델은 "마지막 수단" 이다. 여러 개 중 맨 뒤 모델로 만들었으면 퀴즈 화면에 QUIZ_FALLBACK_NOTICE 를 띄운다.
QUIZ_MODELS = _model_list("QUIZ_MODEL", ",".join(CHECK_MODELS))
# 빈칸 주관식 채점. .env 에 GRADE_MODEL 이 없으면 문제 생성과 같은 모델을 쓴다.
#   예) GRADE_MODEL=gemini-3.5-flash,gemini-3.1-flash-lite
GRADE_MODELS = _model_list("GRADE_MODEL", ",".join(QUIZ_MODELS))
# 한 모델을 기다리는 최대 시간(ms). 앞의 모델들은 짧게 기다리고 다음 모델로 넘어간다.
# 맨 뒤 모델은 넘어갈 곳이 없으므로 더 기다린다. 합쳐도 gunicorn 의 --timeout 120(초) 안에 끝나게 잡았다.
MODEL_TIMEOUT_MS = 25_000
LAST_MODEL_TIMEOUT_MS = 60_000
QUIZ_FALLBACK_NOTICE = "오늘 사용량이 많아서 문제 품질이 조금 떨어질 수 있어요."
# 대답 수준 판단 전용 모델. 메시지마다 불리고, 하쿠의 대답과 따로(기다리지 않고) 돈다.
# 판단 결과는 채팅 화면이 저장하므로, 화면을 옮기기 전에 끝나야 기록된다. 그래서 빠른 모델을 쓴다.
# (3.1-flash-lite 는 하루 한도를 따로 쓰지만 가끔 1분 넘게 걸려서, 그사이 화면을 옮기면 기록이 사라졌다)
#   예) LEVEL_MODEL=gemini-3.5-flash-lite,gemma-4-26b-a4b-it
LEVEL_MODELS = _model_list("LEVEL_MODEL", "gemini-3.5-flash-lite")
# 정리:  HAKU_MODEL = 하쿠 꼬리질문 / CHECK_MODEL = 정오 판별 / QUIZ_MODEL = 문제 생성
#        GRADE_MODEL = 빈칸 주관식 채점 / LEVEL_MODEL = 대답 수준 판단
#        (문제 유형 고르기는 이제 문제 생성과 한 번에 하므로 QUIZ_TYPE_MODEL 은 쓰지 않는다)
# 무료 사용량은 모델마다 따로 계산되므로, 서로 다른 모델로 두면 하루에 더 많이 쓸 수 있다.


# ─────────────────────────────────────────────
# Gemini 응답 형식
# Gemini 가 아무 형식으로나 말하지 않도록 "이 모양의 JSON 으로만 답해라" 고 강제하는 틀.
# Field 의 description 도 Gemini 에게 그대로 전달되어 지시문 역할을 한다.
# (클래스 독스트링도 설명으로 같이 전달될 수 있으므로, 사람용 설명은 주석으로만 적는다)
# ─────────────────────────────────────────────
# 정오 판별 결과
class CheckResult(BaseModel):
    is_off_topic: bool = Field(
        description="학습과 전혀 상관없는 장난, 욕, 의미 없는 말(예: '히히 똥', 'ㅋㅋㅋㅋ', 'asdf')이면 true. "
        "인사, 질문, '모르겠어', 힌트 요청, 학습 내용에 대한 느낌·비유·경험은 false. "
        "학교 과목이 아니어도(컴퓨터, 프로그램, 도구, 게임 등) 무언가를 설명하는 말이면 false. "
        "단, 불결한 장난(똥·오줌·방귀 농담 등)이나 선정적인 말은 설명하는 형식이어도 true. "
        "교과서 용어로 하는 배설·생식 설명은 false. 그 밖에 애매하면 false."
    )
    # 취약 개념(gap_records)의 이름으로 쓴다. 판별과 같은 호출에서 받으므로 Gemini 를 더 부르지 않는다.
    concept: str = Field(
        description="사용자의 설명이 다루는 핵심 개념의 이름. 교과서에 나오는 짧은 명사 하나 (예: '아미노산', '펩타이드 결합'). "
        "틀린 설명이면 틀린 부분이 속한 개념. 질문, '모르겠어', 인사처럼 개념을 설명하는 말이 아니면 빈 문자열. "
        "입력에 '이 학생이 전에 다룬 개념' 목록이 있고 그중 같은 개념이 있으면 그 이름을 글자 그대로 쓴다."
    )
    is_correct: bool = Field(
        description="사용자의 설명에 사실과 다른 내용이 있으면 false. "
        "틀린 내용이 없거나, 질문·모르겠다는 말·힌트 요청처럼 사실을 설명하는 말이 아니거나, "
        "하쿠의 질문에 대한 대답이 아니어도 사실이 맞으면 true. (질문과 관련 있는지는 판단하지 않는다) "
        "맛·식감·느낌·비유·의견처럼 사람마다 다를 수 있는 말이면 true. "
        "최근 사건, 현재 직책, 새 제품·소프트웨어·버전, 스포츠 기록·순위·통계처럼 새로 바뀌거나 모를 수 있는 정보는 아는 것과 달라도 true."
    )
    feedback: str = Field(
        description="is_correct 가 false 일 때 어디가 틀렸는지 짧게 짚는 한두 문장. 정답은 알려주지 않는다. true 면 빈 문자열."
    )
    # 아래 셋은 대답 수준 판단. 예전에는 /judge-level 이 따로 Gemini 를 불렀는데, 보내는 내용(하쿠의 질문 + 사용자의 설명)이
    # 정오 판별과 똑같아서 한 번에 받는다. (메시지 하나에 Gemini 3번 → 2번) 설명은 LevelResult 와 같다.
    # 근거(level_reason)를 먼저 쓰게 해서 따져 본 뒤에 수준을 정하게 한다.
    level_reason: str = Field(
        description="설명 수준을 이렇게 판단한 근거. 대답에 쓴 용어와 설명의 깊이를 근거로 짧은 한 문장. "
        "맞고 틀림, 하쿠의 질문에 맞는 대답인지는 근거로 쓰지 않는다."
    )
    is_explanation: bool = Field(
        description="이유나 과정이 들어 있는 설명이면 짧아도 true. 질문, 모르겠다는 말, 힌트 요청, 인사, 맞장구처럼 설명이 아니거나, "
        "색·이름·숫자처럼 한 단어로 답하는 질문에 그 답만 한 경우, 사실 하나만 짧게 말해 설명의 깊이를 알 수 없는 경우는 false."
    )
    level: int = Field(
        description="설명 수준. 1 초등학교 저학년, 2 초등학교 고학년, 3 중학생, 4 고등학생, 5 대학생 이상. 1~5 중 하나. "
        "틀린 내용이 있어도 그 이유로 낮추지 않는다."
    )


# 문제 하나
class QuizItem(BaseModel):
    question: str = Field(
        description="빈칸에 들어갈 말은? 뒤에 문장이 오는 형식. 빈칸은 (    ) 로 표시한다."
    )
    answers: list[str] = Field(description="빈칸의 정답들. 문장 속 빈칸 순서대로, 빈칸 수만큼.")


# 시험지 (문제 목록)
class QuizResult(BaseModel):
    items: list[QuizItem] = Field(description="문제는 1개. 대화에 학습 내용이 전혀 없을 때만 빈 목록.")


# 객관식 문제 하나
class ChoiceItem(BaseModel):
    question: str = Field(description="물음으로 끝나는 객관식 문제의 지문.")
    choices: list[str] = Field(description="보기 4개. 정답은 딱 하나이고, 나머지는 그럴듯하지만 틀린 보기.")
    answer_index: int = Field(description="choices 중 정답의 위치 (0부터 시작).")


# 객관식 시험지 (문제 목록)
class ChoiceResult(BaseModel):
    items: list[ChoiceItem] = Field(description="문제는 1개. 대화에 학습 내용이 전혀 없을 때만 빈 목록.")


# 빈칸 주관식 채점 결과 (grade_quiz). 이유(reason)를 먼저 쓰게 해서 따져 본 뒤에 맞았는지 정하게 한다.
class GradeItem(BaseModel):
    index: int = Field(description="받은 문제 번호 그대로.")
    reason: str = Field(description="맞았는지 판단한 이유. 짧은 한 문장.")
    is_correct: bool = Field(description="사용자의 답이 정답과 뜻이 같으면 true.")


class GradeResult(BaseModel):
    results: list[GradeItem] = Field(description="받은 문제마다 하나씩.")


# 유형 고르기 + 문제 하나 (generate_quiz 가 유형을 받지 않았을 때. GENERATE_ANY_QUIZ)
# Gemini 는 칸을 적힌 순서대로 채우므로, 이유(reason)와 유형(type)을 먼저 쓰게 해서 따져 본 뒤에 문제를 만들게 한다.
# 빈칸 주관식이면 answers 만, 객관식이면 choices 와 answer_index 만 쓴다.
class AnyQuizItem(BaseModel):
    reason: str = Field(description="무슨 내용을 왜 이 유형으로 내는지. 대화 내용을 근거로 짧은 한 문장.")
    type: Literal["blank", "choice"] = Field(
        description="문제 유형. blank = 빈칸 주관식 (빈칸에 들어갈 말을 직접 쓴다), "
        "choice = 객관식 (보기 중 정답 하나를 고른다)."
    )
    question: str = Field(
        description="blank 면 '빈칸에 들어갈 말은?' 뒤에 문장이 오는 형식이고 빈칸은 (    ) 로 표시한다. "
        "choice 면 물음으로 끝나는 지문."
    )
    answers: list[str] = Field(description="blank 일 때 빈칸의 정답들 (빈칸 순서대로, 빈칸 수만큼). choice 면 빈 목록.")
    choices: list[str] = Field(description="choice 일 때 보기 4개 (정답은 딱 하나). blank 면 빈 목록.")
    answer_index: int = Field(description="choice 일 때 choices 중 정답의 위치 (0부터). blank 면 -1.")


class AnyQuizResult(BaseModel):
    items: list[AnyQuizItem] = Field(description="문제는 1개. 대화에 학습 내용이 전혀 없을 때만 빈 목록.")


# 대답 수준 판단 결과 (/judge-level 이 LEVEL_MODEL 에게 받는다)
# 채팅은 이제 정오 판별(CheckResult)에서 수준도 같이 받으므로 이 주소를 부르지 않는다. 따로 시험해 볼 때만 쓴다.
# 레벨은 users 의 레벨과 같은 단계: 1 초등 저학년 / 2 초등 고학년 / 3 중학생 / 4 고등학생 / 5 대학생 이상
# 유형 고르기와 같은 이유로 근거(reason)를 먼저 쓰게 한다.
class LevelResult(BaseModel):
    reason: str = Field(description="이 수준으로 판단한 근거. 대답에 쓴 용어와 설명의 깊이를 근거로 짧은 한 문장. "
                        "맞고 틀림, 하쿠의 질문에 맞는 대답인지는 근거로 쓰지 않는다.")
    is_explanation: bool = Field(
        description="이유나 과정이 들어 있는 설명이면 짧아도 true. 질문, 모르겠다는 말, 힌트 요청, 인사, 맞장구처럼 설명이 아니거나, "
        "색·이름·숫자처럼 한 단어로 답하는 질문에 그 답만 한 경우, 사실 하나만 짧게 말해 설명의 깊이를 알 수 없는 경우는 false."
    )
    level: int = Field(
        description="1 초등학교 저학년, 2 초등학교 고학년, 3 중학생, 4 고등학생, 5 대학생 이상. 1~5 중 하나."
    )


# ─────────────────────────────────────────────
# 공통 도구 (세 주소가 같이 쓴다)
# ─────────────────────────────────────────────
# 대화 기록 길이 제한. 매번 대화 전체를 Gemini 에 보내면 대화가 길어질수록 느려지고 사용량(토큰)이 계속 늘어난다.
#   하쿠 / 정오 판별: 최근 CHAT_HISTORY_LIMIT 개만 본다. (꼬리질문과 판별에는 최근 흐름이면 충분하다)
#   문제 만들기: 대화 전체가 근거라서 더 길게 QUIZ_HISTORY_LIMIT 개까지 본다.
CHAT_HISTORY_LIMIT = 40
QUIZ_HISTORY_LIMIT = 150
# 메시지 하나의 최대 글자 수. 사용자가 새로 보내는 말은 이보다 길면 거절하고, 대화 기록 속 말은 잘라서 보낸다.
# 채팅 입력칸(chat.html 의 maxlength)은 이보다 짧은 1000자다.
MAX_MESSAGE_CHARS = 2000
TOO_LONG_MESSAGE = f"한 번에 보내기에는 너무 길어요. {MAX_MESSAGE_CHARS}자 이하로 나눠서 설명해 주세요."


def _too_long(message):
    return len(str(message)) > MAX_MESSAGE_CHARS


def _fail(message, e, status=500):
    """Gemini 호출 등이 실패했을 때의 응답. 자세한 오류는 서버 로그에만 남기고, 화면에는 message 만 보낸다.
    (오류 문구에는 모델 이름, 주소 같은 내부 정보가 들어 있을 수 있다)
    사용량 초과면 QUOTA_MESSAGE 를 429 로 보낸다.
    """
    app.logger.warning("%s: %s", message, str(e)[:300])
    if _is_quota_error(e):
        return jsonify(ok=False, error=QUOTA_MESSAGE), 429
    return jsonify(ok=False, error=message), status


def _energy_fail(e):
    """에너지가 모자라거나 확인하지 못했을 때의 응답. 모자란 경우(402)에는 no_energy 를 붙여서 화면이 구분하게 한다."""
    if e.status != 402:
        return jsonify(ok=False, error=e.message), e.status
    return jsonify(ok=False, error=e.message, no_energy=True), e.status


def _history_to_contents(history, include_system=False, limit=CHAT_HISTORY_LIMIT):
    """프론트가 보낸 대화 기록을 Gemini 의 Content 리스트로 바꾼다.

    history 는 [{role: "user" | "sensei" | "system" | "check", text: "..."}, ...] 형태.
    role 이 "sensei" 면 Gemini 기준으로는 모델(model)이 한 말이 된다.
    role 이 "system" 이면 정오 판별 알림이다. 기획서상 하쿠는 판정을 모르므로 기본으로는 뺀다.
    include_system=True (문제 생성) 일 때만 "[시스템 알림] ..." 으로 붙여서 어느 설명이 틀렸는지 알게 한다.
    "check" 는 예전 방식의 정오 판별 알림("틀렸어요.") 이라 "system" 과 똑같이 다룬다. (이미 저장된 대화용)
    형식이 이상한 항목은 조용히 건너뛴다 (프론트 버그 때문에 500 나면 안 되니까).
    limit: 최근 몇 개의 말만 쓸지. 말 하나는 MAX_MESSAGE_CHARS 글자까지만 보낸다.
    """
    contents = []
    if not isinstance(history, list):
        return contents

    for turn in history[-limit:]:
        if not isinstance(turn, dict):
            continue

        text = turn.get("text")
        if not text or not str(text).strip():
            continue

        if turn.get("role") in ("system", "check"):
            if not include_system:
                continue
            text = f"[시스템 알림] {text}"

        role = "model" if turn.get("role") == "sensei" else "user"
        text = str(text)[:MAX_MESSAGE_CHARS]
        contents.append(types.Content(role=role, parts=[types.Part(text=text)]))

    # 앞부분을 잘라 내서 하쿠(model)의 말로 시작하게 됐으면 그 말은 뺀다. (대화는 사용자의 말로 시작해야 자연스럽다)
    while contents and contents[0].role == "model":
        contents.pop(0)
    return contents


def _parse(res, schema):
    """Gemini 응답을 schema(위의 응답 형식) 객체로 바꾼다.

    보통은 라이브러리가 res.parsed 에 이미 만들어 둔다. 없으면 res.text 를 직접 JSON 으로 읽는다.
    """
    if isinstance(res.parsed, schema):
        return res.parsed
    return schema.model_validate(json.loads(res.text))


def _generate_with_retry(attempts=3, **kwargs):
    """Gemini 가 잠깐 혼잡(503 UNAVAILABLE)하거나 서버 오류(500 INTERNAL)가 나면 조금 기다렸다가 다시 시도한다. (기본 최대 3번)
    gemma 모델은 500 INTERNAL 이 자주 나지만 다시 부르면 대개 된다.

    정오 판별과 문제 생성이 쓴다. (하쿠 쪽 ask_haku 는 재시도 없이 한 번만 부른다)
    문제 유형 고르기는 실패해도 대신 정할 수 있어서 attempts 를 줄여 오래 기다리지 않는다.
    """
    for attempt in range(attempts):
        try:
            return client.models.generate_content(**kwargs)
        except Exception as e:
            busy = any(code in str(e) for code in ("503", "UNAVAILABLE", "500", "INTERNAL"))
            if not busy or attempt == attempts - 1:
                raise
            # 첫 실패 뒤 2초, 두 번째 실패 뒤 4초를 기다린다.
            time.sleep(2 * (attempt + 1))


# 하루 사용량을 다 쓴 모델 → 이 시각(time.time())까지는 건너뛴다. 서버를 다시 켜면 비워진다.
# 하루 한도는 미국 서부 시간 자정에 풀리는데 정확한 시각을 따지지 않고, 한 시간마다 한 번씩만 다시 확인한다.
_day_exhausted_until = {}
DAY_EXHAUSTED_SKIP_SECONDS = 60 * 60
# 응답 시간 초과(504 DEADLINE_EXCEEDED, 타임아웃)로 실패한 모델은 한동안 뒤로 미룬다. (건너뛰지는 않는다)
# 혼잡한 시간에는 같은 모델이 연달아 멈춰서, 매번 그 모델부터 부르면 헤징을 기다리느라 20초 넘게 걸리고 사용량도 버렸다.
#   예) 2026-12-13 문제 생성: 3.5-flash, 3.6-flash 가 둘 다 24초 뒤 504 → 세 번째 모델이 16초에 시작해서 23.7초.
# 뒤로 미루면 다음 요청은 응답하는 모델부터 불러서 평소처럼 한 번에 끝난다.
_slow_until = {}
SLOW_MODEL_SKIP_SECONDS = 10 * 60


# 헤징(먼저 온 답 쓰기): 앞 모델이 HEDGE_AFTER_SECONDS 안에 답하지 않으면, 끝까지(최대 25초) 기다리지 않고
# 다음 모델에도 같은 요청을 보내서 먼저 도착한 답을 쓴다. 평소에는 앞 모델이 먼저 답하므로 결과는 그대로이고,
# 혼잡한 시간에 앞 모델이 멈춰 있을 때만 다음 모델이 대신한다. (예전에는 25초를 꽉 채워 기다려서 문제 생성이 40초 넘게 걸렸다)
#   .env 의 HEDGE_AFTER_SECONDS 로 바꿀 수 있다. 0 이면 헤징을 끄고 예전처럼 한 모델씩 차례로 부른다.
#   느린 모델의 요청은 취소되지 않고 끝까지 간다. 그래서 헤징이 일어난 만큼은 Gemini 사용량이 조금 늘어난다.
# 목표: 사용자가 15초 안에 답을 받는다. (넘으면 화면이 "조금만 더 기다려 주세요" 를 띄운다. chat.js / quiz.js 의 SLOW_NOTICE_MS)
#   예전(8초, 둘까지)에는 앞의 두 모델이 함께 멈추면 세 번째 모델이 24초 뒤에야 시작돼서 30초 넘게 걸렸다.
#   지금은 HEDGE_AFTER_SECONDS 뒤에 다음 모델을, 그 1초 뒤(SECOND_HEDGE_GAP_SECONDS)에 하나 더 불러서(셋까지) 0초, 5초, 6초에 시작한다.
#   (문제 생성·채점은 0초, 6초, 7초) 시간 초과로 실패한 모델은 _slow_until 로 한동안 뒤로 미룬다.
#   평소(하쿠·정오 판별은 1~2초, 문제 생성은 3~6초)에는 첫 모델이 먼저 답하므로 헤징이 거의 일어나지 않는다.
HEDGE_AFTER_SECONDS = float(os.getenv("HEDGE_AFTER_SECONDS", "5"))
# 문제 생성과 채점은 평소에도 4~6초가 걸려서, 5초에 헤징하면 멀쩡한 요청인데도 자주 다음 모델을 같이 불렀다. (사용량 2배)
# 그래서 이 둘은 조금 더(6초) 기다렸다가 헤징한다. (서버 기록: 문제 생성 gemini-3.5-flash 4.1~5.7초, 채점 2.3~3.6초)
SLOW_CALL_HEDGE_AFTER_SECONDS = float(os.getenv("SLOW_CALL_HEDGE_AFTER_SECONDS", "6"))
# 첫 헤징 뒤, 그다음 모델은 이만큼만 더 기다렸다가 부른다. 앞의 두 모델이 함께 멈춘 혼잡한 때에도 15초 안에 끝내려고.
#   문제 생성: 0초, 6초, 7초에 시작 → 세 번째 모델이 7~8초 걸려도 15초 안. (예전 8초·16초 간격에서는 23.7초가 걸렸다)
#   평소처럼 첫 모델이 6초 안에 답하면 한 번만 부른다. 6~7초 사이에 답하면 두 번.
SECOND_HEDGE_GAP_SECONDS = 1.0
# 동시에 기다리는 모델 수의 상한. 셋까지. (더 늘리면 혼잡할 때 사용량만 늘고 빨라지지는 않는다)
MAX_PARALLEL_MODELS = 3
_gemini_executor = ThreadPoolExecutor(max_workers=16)

# 모델마다 걸린 시간을 백엔드 창에 남긴다. 예) [Gemini] 문제 생성 gemini-3.5-flash 성공 6.2초
# 느려졌을 때 어느 모델이 멈췄는지 바로 보인다. .env 에 GEMINI_TIMING_LOG=0 이면 끈다.
GEMINI_TIMING_LOG = os.getenv("GEMINI_TIMING_LOG", "1") != "0"
if GEMINI_TIMING_LOG:
    app.logger.setLevel(logging.INFO)

# 로그에 보일 이름 (schema 이름 → 하는 일)
_CALL_LABELS = {
    "CheckResult": "정오 판별",
    "QuizResult": "문제 생성",
    "ChoiceResult": "문제 생성",
    "AnyQuizResult": "문제 생성",
    "HintResult": "힌트",
    "GradeResult": "채점",
    "LevelResult": "수준 판단",
}


def _log_call(label, model, ok, seconds, error=None):
    if not GEMINI_TIMING_LOG:
        return
    if ok:
        app.logger.info("[Gemini] %s %s 성공 %.1f초", label, model, seconds)
    else:
        app.logger.info("[Gemini] %s %s 실패 %.1f초 (%s)", label, model, seconds, str(error)[:120])


def _generate_with_models(models, contents, prompt, schema=None, temperature=None, hedge_after=None):
    """models 를 앞에서부터 시도해서 schema 모양의 답을 받는다. 돌려주는 것: (결과, 맨 뒤 모델로 받았는지).
    schema 가 None 이면 JSON 이 아니라 그냥 글(res.text)을 받는다. (하쿠)

    한 모델이 실패하면(사용량 초과, 혼잡, 시간 초과, 응답이 깨짐 등) 기다리지 않고 바로 다음 모델로 넘어간다.
    한 모델이 HEDGE_AFTER_SECONDS 안에 답하지 않으면 다음 모델에도 같이 요청하고 먼저 온 답을 쓴다. (위 헤징 설명)
    맨 뒤 모델(하나뿐이면 그 모델)은 혼잡하거나 서버 오류가 나면 잠깐 기다렸다가 두 번 더 시도한다. 모두 실패하면 마지막 오류를 그대로 올린다.
    하쿠(HAKU_MODELS), 정오 판별(CHECK_MODELS), 문제 생성(QUIZ_MODELS), 채점(GRADE_MODELS),
    대답 수준 판단(LEVEL_MODELS) 이 쓴다.
    """
    def config(timeout):
        json_only = {"response_mime_type": "application/json", "response_schema": schema} if schema else {}
        return types.GenerateContentConfig(
            system_instruction=prompt,
            temperature=temperature,
            http_options=types.HttpOptions(timeout=timeout),
            **json_only,
        )

    def parse(res):
        return _parse(res, schema) if schema else res.text

    label = _CALL_LABELS.get(getattr(schema, "__name__", ""), "하쿠" if schema is None else "Gemini")
    # 헤징까지 기다리는 시간. 따로 주지 않으면 HEDGE_AFTER_SECONDS. (문제 생성·채점은 SLOW_CALL_HEDGE_AFTER_SECONDS)
    hedge_seconds = HEDGE_AFTER_SECONDS if hedge_after is None else hedge_after

    # 오늘 사용량을 다 쓴 모델은 한동안 건너뛴다. (부를 때마다 0.5초씩 버리고 실패하므로)
    # 단, 맨 뒤 모델은 넘어갈 곳이 없으므로 건너뛰지 않는다.
    # 최근에 시간 초과로 실패한 모델(_slow_until)은 지금 응답하는 모델들 뒤로 미룬다. 순서만 바꾸고 빼지는 않는다.
    now = time.time()
    usable = [m for m in models[:-1] if _day_exhausted_until.get(m, 0) <= now]
    fast = [m for m in usable if _slow_until.get(m, 0) <= now]
    tries = fast + [m for m in usable if m not in fast] + models[-1:]

    def attempt(i, model):
        """한 모델에 요청한다. 다른 일꾼(스레드)에서 돈다. 돌려주는 것: (결과, 맨 뒤 모델인지)"""
        is_last = i == len(tries) - 1
        started = time.time()
        try:
            if is_last:
                # 맨 뒤 모델은 잠깐 혼잡(503)하거나 서버 오류(500)가 나면 조금 기다렸다가 두 번 더 시도한다.
                # (맨 뒤 gemma 는 500 이 자주 나지만 0.5초 만에 실패하므로 다시 부르는 비용이 적다)
                res = _generate_with_retry(
                    attempts=3, model=model, contents=contents, config=config(LAST_MODEL_TIMEOUT_MS)
                )
            else:
                res = client.models.generate_content(model=model, contents=contents, config=config(MODEL_TIMEOUT_MS))
            value = parse(res)
        except Exception as e:
            if "PerDay" in str(e):
                _day_exhausted_until[model] = time.time() + DAY_EXHAUSTED_SKIP_SECONDS
            if _is_timeout_error(e):
                _slow_until[model] = time.time() + SLOW_MODEL_SKIP_SECONDS
            _log_call(label, model, False, time.time() - started, e)
            raise
        _log_call(label, model, True, time.time() - started)
        return value, is_last

    running = {}  # 기다리는 중인 요청 → 모델 이름
    next_index = 0
    last_error = None

    def launch():
        nonlocal next_index
        model = tries[next_index]
        running[_gemini_executor.submit(attempt, next_index, model)] = model
        next_index += 1

    launch()
    while running:
        can_hedge = hedge_seconds > 0 and next_index < len(tries) and len(running) < MAX_PARALLEL_MODELS
        # 첫 헤징은 hedge_seconds 를 기다리고, 그 뒤로는 SECOND_HEDGE_GAP_SECONDS 만 기다린다. (이미 첫 모델이 멈춰 있으면 혼잡한 때라서)
        wait_seconds = hedge_seconds if len(running) < 2 else SECOND_HEDGE_GAP_SECONDS
        done, _ = wait(running, timeout=wait_seconds if can_hedge else None, return_when=FIRST_COMPLETED)

        if not done:
            # 정해진 시간 안에 아무도 답하지 않았다 → 기다리던 모델은 그대로 두고 다음 모델도 같이 부른다.
            if GEMINI_TIMING_LOG:
                app.logger.info(
                    "[Gemini] %s %s 가 %g초 넘게 답이 없어 %s 도 같이 요청",
                    label, "/".join(running.values()), wait_seconds, tries[next_index],
                )
            launch()
            continue

        for future in done:
            winner = running.pop(future)
            try:
                value, is_last = future.result()
                # 먼저 불렀는데 아직 답하지 않은 모델은 멈춘 것으로 보고 한동안 뒤로 미룬다. (_slow_until)
                # 시간 초과(504)는 24초 뒤에야 와서, 그 전에 오는 다음 요청도 멈춘 모델부터 부르게 되기 때문이다.
                for other in running.values():
                    if tries.index(other) < tries.index(winner):
                        _slow_until[other] = time.time() + SLOW_MODEL_SKIP_SECONDS
                return value, is_last and len(models) > 1
            except Exception as e:
                last_error = e

        # 실패한 모델이 있으면 바로 다음 모델을 부른다. (동시에 기다리는 수는 MAX_PARALLEL_MODELS 까지)
        if next_index < len(tries) and len(running) < MAX_PARALLEL_MODELS:
            launch()

    app.logger.warning("모든 모델 실패 (더 넘어갈 모델 없음): %s", str(last_error)[:300])
    raise last_error


# Gemini 무료 사용량을 다 썼을 때 화면에 보여줄 문구.
QUOTA_MESSAGE = "오늘 Gemini 무료 사용량이 초과됐어요. (한도는 모델마다 따로) 내일 다시 시도하거나 .env 에서 모델을 바꿔주세요."


def _is_timeout_error(e):
    """오류가 응답 시간 초과(504 DEADLINE_EXCEEDED, 요청 타임아웃)인지 본다. (_slow_until)"""
    text = str(e)
    return "DEADLINE_EXCEEDED" in text or "504" in text or "timed out" in text.lower() or isinstance(e, TimeoutError)


def _is_quota_error(e):
    """오류(또는 오류 문구)가 Gemini 사용량 초과(429)인지 본다."""
    text = str(e)
    return "RESOURCE_EXHAUSTED" in text or "429" in text


# ─────────────────────────────────────────────
# 정오 판별: ask_haku() 가 하쿠와 동시에 부른다
# ─────────────────────────────────────────────
def _last_haku_text(history):
    """대화 기록에서 하쿠가 마지막으로 한 말. 없으면 빈 문자열."""
    if not isinstance(history, list):
        return ""
    for turn in reversed(history):
        if isinstance(turn, dict) and turn.get("role") == "sensei" and str(turn.get("text") or "").strip():
            return str(turn["text"]).strip()
    return ""


def _check(message, history, known_concepts=()):
    """정오 판별. 구조는 ask_haku 와 같고 프롬프트 / 모델 / 응답 형식만 다르다.

    시스템은 하쿠의 답을 모르고, 하쿠는 판정을 모른다 (서로 다른 Gemini 호출).
    돌려주는 것은 CheckResult(is_correct, feedback, 대답 수준). Gemini 호출이 실패하면 예외가 그대로 올라간다.
    대답 수준(level_reason, is_explanation, level)도 같은 호출에서 받는다. (prompts.CHECK_WITH_LEVEL)

    대화 전체가 아니라 "하쿠의 마지막 질문 + 이번 설명" 만 보낸다. (judge_level 과 같은 방식)
    예전에는 대화 전체를 보내서, 맞는 설명을 해도 앞에서 이미 지적한 틀린 문장을 다시 판정해
    같은 알림이 또 뜨고 틀린 횟수(gap_records)가 두 번 쌓였다.
    """
    question = _last_haku_text(history)[:MAX_MESSAGE_CHARS]
    if question:
        text = f"하쿠의 질문: {question}\n사용자의 설명: {message}"
    else:
        text = f"사용자의 설명: {message}"
    # 전에 다룬 개념 이름을 같이 보내서, 같은 개념이면 같은 이름을 쓰게 한다.
    # (예전에는 "판 구조론" / "판의 이동", "지진" / "지진 규모와 진도" 처럼 같은 개념이 이름만 달라 따로 쌓였다)
    if known_concepts:
        text += (
            "\n\n이 학생이 전에 다룬 개념: " + ", ".join(known_concepts)
            + "\n이번 설명의 핵심 개념이 이 중 하나와 같은 개념이면 concept 에 그 이름을 글자 그대로 써. "
            "더 넓거나 좁은 다른 개념이면 새 이름을 써. "
            "이 목록은 concept 이름을 맞추는 데만 써. 목록에 없는 새 주제라고 해서 is_off_topic 을 true 로 하지 마."
        )
    contents = [types.Content(role="user", parts=[types.Part(text=text)])]

    # CHECK_MODELS 를 앞에서부터 시도한다. (앞 모델이 분당 한도에 걸리면 다음 모델로)
    # temperature=0: 같은 설명에 매번 같은 판정이 나오도록 무작위성을 끈다. (켜 두면 같은 문장도 가끔 통과됐다)
    result, _ = _generate_with_models(CHECK_MODELS, contents, prompts.CHECK_WITH_LEVEL, CheckResult, temperature=0)
    return result


# 개념 이름의 최대 길이. 프로필의 "다시 볼 개념" 에 한 줄로 보여야 하므로 길면 자른다.
CONCEPT_MAX_LENGTH = 20


def _clean_concept(concept):
    """Gemini 가 준 개념 이름을 다듬는다. 따옴표와 앞뒤 공백을 빼고, 너무 길면 자른다. 없으면 빈 문자열."""
    text = str(concept or "").strip().strip("'\"‘’“”").strip()
    return text[:CONCEPT_MAX_LENGTH]


# 프론트가 보내는 "전에 다룬 개념 이름" 의 최대 개수. store.js 의 KNOWN_CONCEPTS_LIMIT 와 같은 값.
KNOWN_CONCEPTS_LIMIT = 30


def _concept_key(name):
    """개념 이름을 비교할 때 쓰는 열쇠. 띄어쓰기와 영문 대소문자는 무시한다. (store.js 의 conceptKey 와 같은 규칙)"""
    return re.sub(r"\s+", "", str(name or "")).lower()


def _known_concepts(data):
    """요청의 concepts(전에 다룬 개념 이름들)를 다듬는다. 글자가 아닌 값과 빈 이름은 빼고, 같은 개념은 한 번만, 최대 KNOWN_CONCEPTS_LIMIT 개."""
    raw = data.get("concepts")
    if not isinstance(raw, list):
        return []
    names, seen = [], set()
    for item in raw:
        if not isinstance(item, str):
            continue
        name = _clean_concept(item)
        key = _concept_key(name)
        if key and key not in seen:
            seen.add(key)
            names.append(name)
        if len(names) >= KNOWN_CONCEPTS_LIMIT:
            break
    return names


def _match_known_concept(concept, known_concepts):
    """Gemini 가 준 개념 이름이 전에 다룬 개념과 띄어쓰기·대소문자만 다르면 전에 쓰던 이름으로 바꾼다."""
    key = _concept_key(concept)
    return next((name for name in known_concepts if _concept_key(name) == key), concept) if key else concept


# 하쿠가 호칭을 부른 뒤, 이만큼의 대답 동안은 다시 부르지 않는다. (4 = 다섯 번에 한 번쯤)
NICKNAME_COOLDOWN = 4


def _called_recently(history, nickname):
    """하쿠의 최근 NICKNAME_COOLDOWN 개 대답에 사용자의 호칭(닉네임 또는 "선생님")이 있었는지."""
    if not isinstance(history, list):
        return False
    names = [n for n in (nickname, "선생님") if n]
    haku_texts = [str(t.get("text") or "") for t in history if isinstance(t, dict) and t.get("role") == "sensei"]
    return any(name in text for text in haku_texts[-NICKNAME_COOLDOWN:] for name in names)


# 학습과 상관없는 말(예: "히히 똥")을 했을 때 하쿠 대신 보여주는 경고.
OFF_TOPIC_MESSAGE = "학습과 관련 없는 말은 하쿠가 배울 수 없어요. 오늘 공부한 내용을 하쿠에게 설명해 주세요."


# 정오 판별을 하쿠와 동시에 돌리기 위한 일꾼. 요청마다 만들지 않고 서버가 켜질 때 한 번만 만든다.
_check_executor = ThreadPoolExecutor(max_workers=8)


def _level_from(data):
    """요청에 담긴 사용자 수준(1~5, 프론트가 users.level_current 를 보낸다). 수준이 높을수록 하쿠의 질문과 시험지 문제가 어려워진다.

    없거나, 숫자가 아니거나, 범위 밖이면 None (수준 없이 평소처럼). True/False 는 숫자로 치지 않는다.
    """
    level = data.get("level")
    if isinstance(level, bool) or not isinstance(level, int) or not LEVEL_MIN <= level <= LEVEL_MAX:
        return None
    return level


# ─────────────────────────────────────────────
# 1) 하쿠 꼬리질문 + 정오 판별 (동시에)
# ─────────────────────────────────────────────
# Gemini 가 빈 대답을 돌려줬을 때 하쿠가 대신 하는 말. 캐릭터를 지키고, 정답이나 힌트는 담지 않는다.
# (예: "네가 알려줄래?" 처럼 역할을 뒤집는 말에 모델이 대답을 비우는 경우가 있었다. 빈 말풍선이 대화에 저장되고 흐름이 한 칸 밀렸다)
HAKU_EMPTY_FALLBACK = "음… 하쿠가 잘 못 알아들었어. 다시 한 번 설명해 줄래?"
# [모르겠어] 힌트: 시스템 알림에 보여 줄 힌트 한 문장을 만든다. 실패하면 None (힌트 없이 하쿠의 말만 보낸다)
# 대화 전체가 아니라 최근 몇 마디와 하쿠의 마지막 질문만 보낸다. 힌트는 지금 막힌 질문에 대한 것이므로.
HINT_HISTORY_LIMIT = 12
HINT_MAX_CHARS = 120
# 힌트에 정답이 들어 있으면 다시 만드는 횟수 (처음 포함). 다 실패하면 힌트 없이 하쿠의 말만 보낸다.
HINT_ATTEMPTS = 2


class HintResult(BaseModel):
    answer: str = Field(description="하쿠의 마지막 질문에 대한 정답 핵심 단어. 학생에게 보여 주지 않는다. 정답이 여럿이면 쉼표로.")
    hint: str = Field(description="정답 단어가 들어가지 않은, 생각할 방향을 알려 주는 한 문장 존댓말 힌트.")


def _hint_requests_in_a_row(history):
    """대화 끝에서부터 사용자가 연달아 힌트를 요청한 횟수. (하쿠의 말은 건너뛰고, 설명을 만나면 멈춘다)"""
    count = 0
    for turn in reversed(history if isinstance(history, list) else []):
        if not isinstance(turn, dict) or turn.get("role") != "user":
            continue
        if "힌트" in str(turn.get("text") or "") and "모르겠" in str(turn.get("text") or ""):
            count += 1
        else:
            break
    return count


def _make_hint(history):
    lines = []
    for turn in (history if isinstance(history, list) else [])[-HINT_HISTORY_LIMIT:]:
        if not isinstance(turn, dict) or turn.get("role") not in ("user", "sensei"):
            continue
        text = str(turn.get("text") or "").strip()[:MAX_MESSAGE_CHARS]
        if text:
            lines.append(f"{'학생' if turn['role'] == 'user' else '하쿠'}: {text}")
    last_question = _last_haku_text(history)
    request_text = "지금까지의 대화:\n" + ("\n".join(lines) or "(없음)") + f"\n\n하쿠의 마지막 질문: {last_question or '(없음)'}"
    # 바로 앞에서도 힌트를 달라고 했으면(연달아 [모르겠어]) 몇 번째인지 알려서 더 구체적인 힌트를 받는다. (HINT_PROMPT ⑥)
    asked = _hint_requests_in_a_row(history) + 1
    if asked > 1:
        request_text += f"\n\n학생이 힌트를 연달아 {asked}번째 요청했어. 앞의 힌트로는 떠올리지 못했으니 한 걸음 더 구체적으로 줘."
    # 정답이 힌트에 그대로 들어가면(예: '적혈구가 산소와 결합할 때…') 힌트가 아니라 정답이다.
    # 그래서 Gemini 에게 정답(answer)도 같이 적게 하고, 힌트에 정답이 들어 있으면 버리고 한 번 더 만든다.
    for _ in range(HINT_ATTEMPTS):
        contents = [types.Content(role="user", parts=[types.Part(text=request_text)])]
        try:
            result, _ = _generate_with_models(CHECK_MODELS, contents, prompts.HINT_PROMPT, HintResult)
        except Exception as e:
            app.logger.warning("힌트를 만들지 못함: %s", e)
            return None
        hint = str(result.hint or "").strip().strip('"').strip()[:HINT_MAX_CHARS]
        if hint and not _contains_answer(hint, result.answer):
            return hint
        app.logger.info("힌트에 정답(%s)이 들어 있어서 다시 만듦: %s", result.answer, hint)
        request_text += f"\n\n방금 만든 힌트에 정답 '{result.answer}' 가 들어 있었어. 이 단어를 빼고 다시 만들어 줘."
    return None


def _contains_answer(hint, answer):
    """힌트에 정답 단어가 들어 있는지. 띄어쓰기는 무시한다. 한 글자짜리 정답은 우연히 겹치기 쉬워 보지 않는다."""
    squash = lambda text: re.sub(r"\s+", "", str(text or ""))
    words = [squash(w) for w in re.split(r"[,/·]| 또는 | 혹은 ", str(answer or ""))]
    return any(len(w) >= 2 and w in squash(hint) for w in words)


# 틀린 설명 뒤에 하쿠의 질문을 다시 받지 못했을 때(혼잡 등) 쓰는 문장. 틀린 말을 이어 묻지 않고 다시 설명해 달라고만 한다.
HAKU_RETHINK_FALLBACK = "어? 나 헷갈려. 방금 그 부분 다시 한 번 생각해서 알려줄래?"


def _ask_haku_text(contents, system_instruction):
    """하쿠의 대답 문장. 빈 대답이면 한 번 더 묻고, 그래도 비어 있으면 HAKU_EMPTY_FALLBACK."""
    for _ in range(2):
        text, _ = _generate_with_models(HAKU_MODELS, contents, system_instruction)
        text = str(text or "").strip()
        if text:
            return text
        app.logger.warning("하쿠가 빈 대답을 돌려줌 (다시 시도)")
    return HAKU_EMPTY_FALLBACK


# [더 쉽게] / [모르겠어] 버튼이 보내는 정해진 말. frontend/src/scripts/chat.js 의 EASIER_MESSAGE / DONT_KNOW_MESSAGE 와 같아야 한다.
# 이 말이면 정오 판별과 수준 판단을 하지 않는다. (ask_haku)
BUTTON_MESSAGES = {
    "방금 질문을 더 쉽게 다시 물어봐줄래?",
    "음... 모르겠어. 힌트를 줄 수 있어?",
}


def _level_fields(check):
    """정오 판별 결과에 같이 온 대답 수준을 응답에 넣을 모양으로. 레벨은 1~5 안으로 맞춘다.
    is_explanation 이 false(질문, "모르겠어" 같은 말, 한 단어 답)면 chat.js 가 수준을 기록하지 않는다.
    """
    level = min(max(check.level, LEVEL_MIN), LEVEL_MAX)
    if check.is_explanation:
        app.logger.info("대답 수준: %d (%s)", level, check.level_reason)
    else:
        app.logger.info("대답 수준: 판단 안 함 (%s)", check.level_reason)
    return {"is_explanation": check.is_explanation, "level": level, "level_reason": check.level_reason}


def _haku_reply(check, **fields):
    """하쿠의 대답을 보낸다. 대답이 다 준비된 이때 대화 에너지를 빼고, 남은 에너지(energy)를 같이 보낸다. (backend/energy.py)"""
    try:
        status = energy.spend_chat(request.headers)
    except energy.EnergyError as e:
        return _energy_fail(e)
    left = {"energy": status} if status else {}
    return jsonify(ok=True, **fields, **_level_fields(check), **left)


@app.post("/ask-haku")
def ask_haku():
    """하쿠 꼬리질문 반환. 하쿠가 대답하면 에너지를 1개 쓴다. (모자라면 Gemini 를 부르지 않고 402)"""
    # 프론트가 보낸 JSON을 파이썬 딕셔너리로 변환
    data = request.get_json(silent=True) or {}

    # 사용자가 방금 한 말을 꺼낸다.
    message = data.get("message")

    # 지금까지의 대화 기록 (선택). 프론트가 안 보내면 그냥 이번 메시지 하나로만 대화한다.
    history = data.get("history", [])

    # 하쿠가 사용자를 부를 이름 (선택). 처음 로그인할 때 이름 정하기 화면에서 정한 닉네임이다.
    # 프롬프트에 그대로 들어가므로 프론트의 최대 길이(16글자)를 넘는 부분은 자른다.
    nickname = str(data.get("nickname") or "").strip()[:16]
    system_instruction = prompts.SYSTEM_PROMPT
    # 호칭은 가끔만 부른다. 최근 하쿠의 말에 이미 호칭이 있었으면 이번에는 부르지 말라고 한다.
    if _called_recently(history, nickname):
        system_instruction += prompts.NO_NICKNAME_PROMPT
    elif nickname:
        system_instruction += prompts.NICKNAME_PROMPT.format(nickname=nickname)

    # 사용자 수준 1~5 (선택). 높을수록 하쿠가 더 어렵게 묻는다. 범위 밖이거나 숫자가 아니면 무시한다.
    level = _level_from(data)
    if level:
        system_instruction += prompts.LEVEL_PROMPT.format(level=level)

    # [더 쉽게] 버튼으로 보낸 말이면(easier: true) 이번 한 번은 수준 규칙보다 "쉽게 묻기" 가 먼저다.
    # 맨 뒤에 붙여야 앞의 LEVEL_PROMPT("4~5 는 단순한 질문 금지") 보다 우선으로 읽힌다.
    if data.get("easier") is True:
        system_instruction += prompts.EASIER_PROMPT

    # message 가 비어 있으면 Gemini 호출 자체가 400 으로 터진다.
    # 여기서 미리 걸러서 프론트가 읽을 수 있는 형태로 돌려준다.
    if not message or not str(message).strip():
        return jsonify(ok=False, error="message 가 비어 있습니다."), 400
    if _too_long(message):
        return jsonify(ok=False, error=TOO_LONG_MESSAGE), 400

    # 에너지가 있는지 먼저 본다. 여기서는 확인만 하고, 하쿠가 대답한 뒤에 뺀다. (_haku_reply)
    try:
        energy.require_chat(request.headers)
    except energy.EnergyError as e:
        return _energy_fail(e)

    # 정오 판별을 먼저 다른 일꾼에게 맡겨 두고, 그동안 하쿠를 부른다.
    # 예전에는 판별이 끝나야 하쿠를 불러서, 기다리는 시간이 둘을 더한 만큼이었다.
    # 지금은 둘 중 오래 걸리는 쪽만큼만 기다린다. 대부분의 설명은 맞으므로 하쿠의 질문을 그대로 쓴다.
    # 판별이 "틀림" 이면 그때만 하쿠를 한 번 더 불러서, 틀린 부분을 다시 설명해 달라는 질문으로 바꾼다. (아래)
    # [더 쉽게] / [모르겠어] 버튼이 보낸 정해진 말이면 판별할 내용이 없으므로 정오 판별을 부르지 않는다. (Gemini 1번 아낌)
    # 플래그만 믿지 않고 말도 정해진 문장인지 확인한다. (아무 말에나 easier: true 를 붙여 판별을 건너뛰지 못하게)
    is_button = str(message).strip() in BUTTON_MESSAGES and (data.get("easier") is True or data.get("hint") is True)
    known_concepts = _known_concepts(data)
    check_future = None if is_button else _check_executor.submit(_check, message, history, known_concepts)
    # [모르겠어] 버튼이면(hint: true) 힌트도 같이 만든다. 하쿠는 정답을 모르므로 힌트는 시스템이 따로 준다.
    hint_future = _check_executor.submit(_make_hint, history) if data.get("hint") is True else None

    # 이전 대화 + 이번 메시지를 순서대로 이어 붙여서 맥락을 유지한다.
    contents = _history_to_contents(history)
    contents.append(types.Content(role="user", parts=[types.Part(text=str(message))]))

    try:
        # HAKU_MODELS 를 앞에서부터 시도한다. (앞 모델이 분당 한도에 걸리면 다음 모델로)
        # contents = 매번 바뀌는 값 (지금까지의 대화 + 사용자가 방금 한 말)
        # system_instruction = 대화 내내 같은 값 (하쿠의 역할 지시 + 사용자 호칭)
        # 프롬프트를 contents 에 사용자 말과 같이 붙여 보내면
        # Gemini 가 그걸 '사용자가 한 말'로 취급해 캐릭터가 무너진다.
        # 반드시 system_instruction 으로 분리해서 넣을 것.
        question = _ask_haku_text(contents, system_instruction)
    except Exception as e:
        # Gemini 쪽 오류(키 문제, 네트워크, 모델명 오타 등)를 그대로 500 HTML 로 터뜨리면
        # 프론트의 res.json() 이 깨진다. JSON 으로 감싸서 돌려준다.
        return _fail("하쿠가 응답하지 못했어요. 잠시 후 다시 보내 주세요.", e)

    # question 이 실제 하쿠의 문장이다. 이제 정오 판별이 끝나기를 기다린다.
    # 버튼이 보낸 말이면 판별하지 않았으므로, 학습과 관련 있고 틀린 데 없는 "설명 아닌 말" 로 본다.
    if check_future is None:
        check = CheckResult(
            is_off_topic=False, concept="", is_correct=True, feedback="",
            level_reason="버튼으로 보낸 정해진 말", is_explanation=False, level=LEVEL_MIN,
        )
    else:
        check = None
    try:
        check = check or check_future.result()
    except Exception as e:
        # 판별을 못 했는데 하쿠의 대답만 보여주면 "틀린 말도 통과"된 것처럼 보이므로 여기서 멈춘다.
        app.logger.warning("정오 판별 실패: %s", e)
        busy = "정오 판별 서버가 지금 바빠요. 잠시 후 다시 보내주세요."
        return jsonify(ok=False, error=QUOTA_MESSAGE if _is_quota_error(e) else busy)

    # 학습과 상관없는 말이면 하쿠의 대답은 버리고 경고만 보낸다. (chat.js 가 시스템 알림으로 띄운다)
    # 하쿠가 대답한 것이 아니므로 에너지도 빼지 않는다.
    if check.is_off_topic:
        return jsonify(ok=True, off_topic=True, warning=OFF_TOPIC_MESSAGE)

    # 힌트를 만들었으면 같이 보낸다. (chat.js 가 하쿠 말풍선 위 "시스템 알림" 으로 띄운다)
    if hint_future is not None:
        hint = hint_future.result()
        if hint:
            return _haku_reply(check, question=question, is_correct=True, concept="", hint=hint)

    # 정오 판별 결과는 하쿠의 말과 따로 보낸다.
    # 틀렸으면 chat.js 가 feedback 을 하쿠 말풍선이 아니라 "시스템 알림" 박스로 띄운다.
    # concept 은 이 설명이 다룬 개념 이름이다. 프론트가 취약 개념(gap_records)을 기록할 때 쓴다. (설명이 아니면 빈 문자열)
    concept = _match_known_concept(_clean_concept(check.concept), known_concepts)
    if not check.is_correct:
        feedback = check.feedback or "방금 설명에 틀린 부분이 있어요."
        # 처음 만든 하쿠의 질문은 틀린 말을 믿고 이어 묻는 질문이라(예: '달이 어떻게 판을 끌어당겨?') 버리고,
        # 사용자가 그 부분을 다시 생각해서 바르게 말하게 하는 질문으로 다시 받는다. (prompts.WRONG_ANSWER_PROMPT)
        try:
            question = _ask_haku_text(
                contents, system_instruction + prompts.WRONG_ANSWER_PROMPT.format(feedback=feedback)
            )
        except Exception as e:
            app.logger.warning("틀린 설명에 대한 하쿠의 질문을 받지 못해서 기본 문장을 씀: %s", e)
            question = HAKU_RETHINK_FALLBACK
        return _haku_reply(check, question=question, is_correct=False, feedback=feedback, concept=concept)
    return _haku_reply(check, question=question, is_correct=True, concept=concept)


# ─────────────────────────────────────────────
# 2) 요청 검사: 모든 주소의 요청이 처리되기 전에 실행된다
#    Gemini 를 부르는 주소는 로그인한 사용자만, 정해진 횟수까지만 쓸 수 있다. (backend/security.py)
# ─────────────────────────────────────────────
PROTECTED_PATHS = {"/ask-haku", "/check-system", "/generate-quiz", "/grade-quiz", "/judge-level"}


@app.before_request
def protect_gemini_routes():
    # 브라우저가 진짜 요청 전에 보내는 확인 요청(OPTIONS)은 토큰이 없으므로 통과시킨다. (CORS 가 처리)
    if request.method == "OPTIONS" or request.path not in PROTECTED_PATHS:
        return None

    try:
        user_id = security.require_user(request.headers)
    except security.AuthError as e:
        return jsonify(ok=False, error=e.message, auth=True), e.status

    limited = security.check_rate_limit(user_id)
    if limited:
        return jsonify(ok=False, error=limited, rate_limited=True), 429
    return None


# ─────────────────────────────────────────────
# 3) 응답 다듬기: 모든 주소의 응답이 나가기 직전에 실행된다
# ─────────────────────────────────────────────
@app.after_request
def replace_quota_error(response):
    """어느 주소든(원래 있던 /ask-haku 포함) 사용량 초과로 실패하면 에러 문구를 QUOTA_MESSAGE 로 바꾼다."""
    if not response.is_json:
        return response

    data = response.get_json(silent=True) or {}
    if data.get("ok") is False and _is_quota_error(data.get("error", "")):
        response.set_data(json.dumps({"ok": False, "error": QUOTA_MESSAGE}, ensure_ascii=False))
        response.status_code = 429

    return response


# ─────────────────────────────────────────────
# (예전 코드) 아래 주석 두 덩어리는 처음에 만들어 둔 빈 틀이다. 지금은 실행되지 않는다.
# 실제로 동작하는 /check-system, /generate-quiz 는 바로 아래 "그 밖의 주소" 에 있다.
# ─────────────────────────────────────────────
# @app.post("/check-system")
# def check_system():
#     """정오 판별 반환"""
#     data = request.get_json()
#     message = data.get("message")

#     res = client.models.generate_content(
#          model=HAKU_MODEL,
#         contents=message,
#          config=types.GenerateContentConfig(
#              system_instruction=prompts.SYSTEM_PROMPT,
#          ),
#     )

#     return jsonify(ok=True, feedback=res.text) 


# @app.post("/generate-quiz")
# def generate_quiz():
#     """시험지 생성"""
#     data = request.get_json()
#     return jsonify(ok=True, items=[])


# ─────────────────────────────────────────────
# 그 밖의 주소
# ─────────────────────────────────────────────
@app.get("/")
def health():
    """서버가 켜져 있는지 확인하는 주소. 배포한 뒤 브라우저로 열어 보면 된다. (DEPLOY.md)
    Gemini 를 부르지 않고 로그인도 필요 없다. 비밀 값은 돌려주지 않고, 설정이 되어 있는지만 알려 준다.
    """
    return jsonify(
        ok=True,
        service="sensei-backend",
        gemini_key=bool(os.getenv("GEMINI_API_KEY")),
        supabase=bool(os.getenv("SUPABASE_URL") and os.getenv("SUPABASE_ANON_KEY")),
        auth_disabled=security.auth_disabled(),
        frontend_origins=security.allowed_origins(),
    )


@app.post("/check-system")
def check_system():
    """정오 판별만 따로 해보고 싶을 때 쓰는 주소. (채팅에서는 위의 ask_haku 가 하쿠와 동시에 판별한다)

    받는 것:     {message, history?, concepts?}  (concepts = 전에 다룬 개념 이름들. /ask-haku 와 같다)
    돌려주는 것: {ok: true, is_correct: true | false, feedback: "...", concept, is_explanation, level, level_reason}
    """
    data = request.get_json(silent=True) or {}
    message = data.get("message")

    if not message or not str(message).strip():
        return jsonify(ok=False, error="message 가 비어 있습니다."), 400
    if _too_long(message):
        return jsonify(ok=False, error=TOO_LONG_MESSAGE), 400

    try:
        known_concepts = _known_concepts(data)
        result = _check(message, data.get("history", []), known_concepts)
    except Exception as e:
        return _fail("정오 판별에 실패했어요. 잠시 후 다시 시도해 주세요.", e)

    return jsonify(
        ok=True, is_correct=result.is_correct, feedback=result.feedback, concept=_match_known_concept(_clean_concept(result.concept), known_concepts),
        **_level_fields(result),
    )


# 문제 검사: Gemini 가 만든 문제가 시험지에 저장해도 되는 모양인지 확인하고, 프론트가 쓰는 모양으로 바꾼다.
# 쓸 수 없는 문제면 ValueError 를 낸다. 깨진 문제가 DB 에 한 번 저장되면 시험지에 계속 남기 때문이다.
# 빈칸 표시는 괄호 안이 공백뿐인 것: (    ), ( ), 전각 （  ） 등. "print()" 처럼 아예 빈 괄호는 빈칸이 아니다.
BLANK_PATTERN = re.compile(r"[(（]\s+[)）]")
# Gemini 가 혼잡할 때 한글을 조합용 자모(U+1100~U+11FF)로 쪼개서 뜻이 깨진 글을 낸 적이 있다.
# 보통 글에는 나오지 않는 글자라서, 이것이 섞여 있으면 깨진 문제로 본다. ("ㄱ", "ㅏ" 같은 보통 자모는 괜찮다)
BROKEN_HANGUL_PATTERN = re.compile(r"[\u1100-\u11ff]")


def _blank_item(question, answers):
    """빈칸 문제 → {type: "blank", question, answers}. 빈칸이 없거나 정답 수가 빈칸 수와 다르면 ValueError."""
    question = question.strip()
    answers = [a.strip() for a in answers if a.strip()]
    blanks = len(BLANK_PATTERN.findall(question))
    if blanks == 0:
        raise ValueError("빈칸 (    ) 이 없는 빈칸 문제가 나왔어요.")
    if len(answers) != blanks:
        raise ValueError(f"빈칸은 {blanks}개인데 정답은 {len(answers)}개인 문제가 나왔어요.")
    return {"type": "blank", "question": question, "answers": answers}


def _choice_item(question, choices, answer_index):
    """객관식 문제 → {type: "choice", question, choices, answers: [정답 보기의 글]}.

    지문이 비었거나, 정답 번호가 올바르지 않거나, 보기가 2개 미만이면 ValueError.
    """
    question = question.strip()
    choices = [c.strip() for c in choices]
    if not question:
        raise ValueError("지문이 비어 있는 객관식 문제가 나왔어요.")
    if not 0 <= answer_index < len(choices) or not choices[answer_index]:
        raise ValueError("정답 번호가 올바르지 않은 객관식 문제가 나왔어요.")
    answer = choices[answer_index]
    # 빈 보기와 겹치는 보기는 뺀다. 정답 글은 위에서 먼저 꺼내 두었으므로 번호가 밀려도 정답은 그대로다.
    choices = list(dict.fromkeys(c for c in choices if c))
    if len(choices) < 2:
        raise ValueError("보기가 2개도 안 되는 객관식 문제가 나왔어요.")
    return {"type": "choice", "question": question, "choices": choices, "answers": [answer]}


# 문제를 만들 때 "이미 낸 문제" 로 보내는 최대 개수
PREVIOUS_LIMIT = 30


# 시험지 문제를 집중해서 낼 개념 이름(focus)의 최대 길이. quiz.js 의 FOCUS_MAX_LENGTH 와 같은 값.
FOCUS_MAX_CHARS = 50


@app.post("/generate-quiz")
def generate_quiz():
    """지금까지의 대화로 시험지 문제를 하나 만든다. [퀴즈 풀기] 를 눌렀을 때 호출된다.

    받는 것:     {history, previous?, type?, level?, focus?}  (previous = 이미 낸 문제의 지문들, level = 사용자 수준 1~5)
        level 을 보내면 수준이 높을수록 더 어려운 문제를 낸다. (QUIZ_LEVEL_PROMPT)
        focus(개념 이름)를 보내면 그 개념을 묻는 문제를 낸다. (프로필의 "다시 볼 개념" 에서 시험지를 열었을 때)
        type 을 안 보내면(지금의 quiz.js) QUIZ_MODELS 가 한 번의 호출로 빈칸 주관식 / 객관식 중 더 맞는 유형을 고르고
        그 유형으로 문제를 만든다. (GENERATE_ANY_QUIZ. 예전에는 유형 고르기를 따로 불러서 1초 남짓 더 걸렸다)
        type 에 "blank" | "choice" 를 보내면 그 유형으로만 만든다. (GENERATE_QUIZ / GENERATE_CHOICE_QUIZ)
    돌려주는 것: {ok: true, items: [{type, question: "...", answers: ["...", ...], choices?: [...]}]}  (문제는 최대 1개)
        type 이 "choice"(객관식)면 choices 에 보기들이 오고, answers 에는 정답 보기 1개만 담긴다.
        대화에 문제로 낼 내용이 없으면 items 가 빈 목록이고, Gemini 가 깨진 문제를 주면 ok: false 다.
        맨 뒤(마지막 수단) 모델로 만들었으면 notice 에 QUIZ_FALLBACK_NOTICE 가 같이 온다.
        에너지가 문제 한 개 값(3개)보다 적으면 Gemini 를 부르지 않고 402 (no_energy: true) 다.
        에너지를 빼는 것은 여기가 아니라 사용자가 시험지 화면에서 문제를 열 때다. (backend/energy.py)
    """
    data = request.get_json(silent=True) or {}
    history = data.get("history", [])
    contents = _history_to_contents(history, include_system=True, limit=QUIZ_HISTORY_LIMIT)

    if not contents:
        return jsonify(ok=False, error="대화 기록이 없어서 문제를 만들 수 없어요."), 400

    try:
        energy.require_quiz(request.headers)
    except energy.EnergyError as e:
        return _energy_fail(e)

    # 이미 낸 문제들 (선택). 프론트가 보내주면 그것과 겹치지 않는 새 문제를 만들게 한다.
    # 시험지에 문제가 쌓여 갈 때, 같은 문제가 또 나오지 않게 하기 위한 것.
    previous = data.get("previous", [])
    if not isinstance(previous, list):
        previous = []
    # 이미 낸 문제는 최근 PREVIOUS_LIMIT 개만 보낸다. (시험지가 아주 길어져도 요청이 끝없이 커지지 않게)
    previous = [q.strip()[:MAX_MESSAGE_CHARS] for q in previous if isinstance(q, str) and q.strip()][-PREVIOUS_LIMIT:]

    # 유형: 정해서 보냈으면 그대로, 안 보냈으면(이상한 값 포함) None → 문제를 만들면서 Gemini 가 고른다.
    quiz_type = data.get("type")
    if quiz_type not in ("blank", "choice"):
        quiz_type = None

    # 대화가 하쿠(model) 의 말로 끝나면 Gemini 가 "무엇을 하라는 건지" 모르므로
    # 마지막에 사용자 요청 한 줄을 붙인다.
    request_text = "지금까지 대화로 시험지를 만들어줘."
    focus = data.get("focus")
    focus = focus.strip()[:FOCUS_MAX_CHARS] if isinstance(focus, str) else ""
    if focus:
        request_text += (
            f"\n이번 문제는 '{focus}' 개념을 묻는 문제로 만들어줘. 사용자가 이 개념을 어려워해서 복습하려는 거야. "
            "대화에서 이 개념이 나온 부분을 바탕으로 만들고, 대화에 이 개념이 없으면 대화의 다른 내용으로 만들어줘."
        )
    if previous:
        request_text += (
            "\n아래는 이미 낸 문제야. ([ ] 안은 그 문제의 유형) 이 문제들과 겹치지 않게, 대화의 다른 내용으로 새 문제를 만들어줘.\n"
            + "\n".join(f"- [{'빈칸 주관식' if BLANK_PATTERN.search(q) else '객관식'}] {q}" for q in previous)
        )
    contents.append(types.Content(role="user", parts=[types.Part(text=request_text)]))

    # 유형에 맞는 프롬프트와 응답 형식으로 문제를 만든다. 유형이 없으면 고르기와 만들기를 한 번에.
    if quiz_type == "choice":
        prompt, schema = prompts.GENERATE_CHOICE_QUIZ, ChoiceResult
    elif quiz_type == "blank":
        prompt, schema = prompts.GENERATE_QUIZ, QuizResult
    else:
        prompt, schema = prompts.GENERATE_ANY_QUIZ, AnyQuizResult
    # 사용자 수준을 보냈으면 그 수준에 맞는 난이도로 만들게 한다. (높을수록 어렵게)
    level = _level_from(data)
    if level:
        prompt += prompts.QUIZ_LEVEL_PROMPT.format(level=level)

    try:
        result, used_fallback = _generate_with_models(
            QUIZ_MODELS, contents, prompt, schema, hedge_after=SLOW_CALL_HEDGE_AFTER_SECONDS
        )
    except Exception as e:
        return _fail("문제를 만들지 못했어요. 새로고침하면 다시 만들어요.", e)

    # 마지막 수단 모델로 만들었으면 퀴즈 화면에 안내 문구를 같이 띄운다.
    notice = {"notice": QUIZ_FALLBACK_NOTICE} if used_fallback else {}

    # 시험지는 한 문제만 낸다. Gemini 가 여러 개를 줘도 첫 번째만 쓴다.
    # 대화에 문제로 낼 내용이 없어서 빈 목록이 오면 그대로 돌려준다. (quiz.js 가 안내 문구를 띄운다)
    if not result.items:
        return jsonify(ok=True, items=[], **notice)
    item = result.items[0]
    if quiz_type is None:
        quiz_type = item.type
        app.logger.info("문제 유형: %s (%s)", item.type, item.reason)

    try:
        if quiz_type == "choice":
            quiz_item = _choice_item(item.question, item.choices, item.answer_index)
        else:
            quiz_item = _blank_item(item.question, item.answers)
        texts = [quiz_item["question"], *quiz_item["answers"], *quiz_item.get("choices", [])]
        if any(BROKEN_HANGUL_PATTERN.search(text) for text in texts):
            raise ValueError("글자가 깨진 문제가 나왔어요.")
    except ValueError as e:
        # 실패로 돌려보내면 quiz.js 가 저장하지 않으므로, 다음에 퀴즈 화면을 열 때 다시 만든다.
        app.logger.warning("쓸 수 없는 문제라서 버림: %s %r", e, item)
        return jsonify(ok=False, error=f"문제를 만들지 못했어요: {e} 새로고침하면 다시 만들어요."), 500

    return jsonify(ok=True, items=[quiz_item], **notice)


# 레벨의 범위. 프론트(user.js)의 LEVEL_MIN / LEVEL_MAX 와 같은 값.
LEVEL_MIN, LEVEL_MAX = 1, 5


@app.post("/judge-level")
def judge_level():
    """사용자의 대답 하나가 어느 학교급 학생이 할 만한 설명인지 판단한다. (레벨 1~5)

    채팅에서 사용자가 메시지를 보낼 때마다 chat.js 가 하쿠의 대답과 따로 부른다. (하쿠는 이 결과를 기다리지 않는다)
    받는 것:     {message, question?}  (question = 이 대답 바로 전에 하쿠가 한 말. 무엇에 대한 대답인지 알려준다)
    돌려주는 것: {ok: true, is_explanation: true | false, level: 1~5, reason: "..."}
        is_explanation 이 false(질문, "모르겠어" 같은 말, "무슨 색이야?" 에 "초록색이야" 처럼 한 단어 답)면 level 은 쓰지 않는다.
    판단한 레벨을 DB 에 기록하고 사용자의 레벨을 움직이는 것은 프론트(store.js / user.js)가 한다.
    """
    data = request.get_json(silent=True) or {}
    message = str(data.get("message") or "").strip()
    question = str(data.get("question") or "").strip()

    if not message:
        return jsonify(ok=False, error="message 가 비어 있습니다."), 400
    if _too_long(message):
        return jsonify(ok=False, error=TOO_LONG_MESSAGE), 400
    question = question[:MAX_MESSAGE_CHARS]

    # 대화 전체가 아니라 하쿠의 마지막 질문과 이번 대답만 보낸다. 판단할 대답이 무엇인지 헷갈리지 않게.
    text = f"하쿠의 질문: {question}\n사용자의 대답: {message}" if question else f"사용자의 설명: {message}"

    try:
        contents = [types.Content(role="user", parts=[types.Part(text=text)])]
        # prompts.py 의 대답 수준 판단 프롬프트
        result, _ = _generate_with_models(LEVEL_MODELS, contents, prompts.JUDGE_LEVEL, LevelResult)
    except Exception as e:
        app.logger.warning("대답 수준을 판단하지 못함: %s", e)
        return _fail("대답 수준을 판단하지 못했어요.", e)

    # Gemini 가 범위 밖의 숫자를 줘도 1~5 안으로 맞춘다.
    level = min(max(result.level, LEVEL_MIN), LEVEL_MAX)
    # 설명이 아니라서 판단하지 않은 대답(is_explanation false)은 화면이 저장하지 않으므로, 로그에도 그렇게 남긴다.
    if result.is_explanation:
        app.logger.info("대답 수준: %d (%s)", level, result.reason)
    else:
        app.logger.info("대답 수준: 판단 안 함 (%s)", result.reason)
    return jsonify(ok=True, is_explanation=result.is_explanation, level=level, reason=result.reason)


# 한 번에 채점하는 최대 문제 수
GRADE_ITEMS_LIMIT = 30


@app.post("/grade-quiz")
def grade_quiz():
    """빈칸 주관식 답을 채점한다. [채점하기] 를 눌렀을 때 quiz.js 가 부른다.

    객관식과, 글자가 정답과 똑같은 빈칸 답은 quiz.js 가 직접 채점하고, 판단이 필요한 빈칸 답만 여기로 온다.
    ("S" 와 "황" 처럼 표기만 다른 답을 정답으로 보려고 Gemini 에게 맡긴다)

    받는 것:     {items: [{question, answers: ["정답", ...], user_answer: "..."}]}
    돌려주는 것: {ok: true, results: [true | false, ...]}  (items 와 같은 순서)
    """
    data = request.get_json(silent=True) or {}
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return jsonify(ok=False, error="채점할 문제가 없어요."), 400
    if len(items) > GRADE_ITEMS_LIMIT:
        return jsonify(ok=False, error=f"한 번에 {GRADE_ITEMS_LIMIT}문제까지 채점할 수 있어요."), 400

    lines = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            return jsonify(ok=False, error="채점할 문제의 형식이 이상해요."), 400
        answers = item.get("answers") if isinstance(item.get("answers"), list) else []
        lines.append(
            f"[{i}] 문제: {item.get('question', '')}\n"
            f"    정답: {' / '.join(str(a) for a in answers)}\n"
            f"    사용자의 답: {item.get('user_answer') or '(빈 답)'}"
        )
    contents = [types.Content(role="user", parts=[types.Part(text="\n".join(lines))])]

    try:
        result, _ = _generate_with_models(
            GRADE_MODELS, contents, prompts.GRADE_QUIZ, GradeResult, hedge_after=SLOW_CALL_HEDGE_AFTER_SECONDS
        )
    except Exception as e:
        return _fail("채점하지 못했어요. 잠시 후 다시 제출해 주세요.", e)

    # 돌려받은 번호로 맞춘다. Gemini 가 빠뜨린 문제는 오답으로 본다.
    graded = {r.index: r.is_correct for r in result.results}
    return jsonify(ok=True, results=[graded.get(i, False) for i in range(len(items))])


if __name__ == "__main__":
    # debug=True 면 파일 저장 시 서버가 자동 재시작된다. 개발 중에만 켤 것.
    app.run(debug=True, port=5000)