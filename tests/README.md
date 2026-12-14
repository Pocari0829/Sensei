# 백엔드 테스트

진짜 Gemini 와 Supabase 는 부르지 않는다. 가짜로 바꿔 끼워서 사용량을 쓰지 않고, 인터넷 없이 4초 안팎이면 끝난다.

## 돌리는 법

저장소 맨 위 폴더에서:

```
pip install -r requirements-dev.txt   # 처음 한 번 (pytest 설치)
python -m pytest
```

`124 passed` 처럼 나오면 통과. `FAILED` 가 있으면 그 줄의 테스트 이름이 무엇이 깨졌는지 알려 준다.
GitHub 에 푸시하거나 PR 을 올리면 자동으로도 돈다. (`.github/workflows/tests.yml`, PR 화면의 Checks)

특정 파일만: `python -m pytest tests/test_hedging.py`
이름으로 골라서: `python -m pytest -k 힌트`

## 무엇을 보나

| 파일 | 내용 |
|---|---|
| `test_ask_haku.py` | 메시지 종류별 Gemini 호출 수 (일반 2번, 더 쉽게 1번, 모르겠어 2번), 틀린 설명 다시 묻기, 학습과 상관없는 말, 빈 대답, 수준·개념 이름 다듬기 |
| `test_hedging.py` | 모델 고르기: 평소 1번만 부르기, 실패하면 바로 다음 모델, 두 모델이 멈춰도 15초 안, 멈춘 모델 뒤로 미루기, 하루 사용량 초과 모델 건너뛰기 |
| `test_concepts.py` | 전에 다룬 개념 이름을 정오 판별에 보내기, 띄어쓰기·대소문자만 다르면 전에 쓰던 이름으로 맞추기 |
| `test_hint.py` | 힌트에 정답 단어가 들어가면 다시 만들기, 두 번 다 새면 힌트 안 보내기, 연달아 요청하면 더 구체적으로 |
| `test_quiz.py` | 깨진 문제 거르기 (빈칸 없음, 정답 수, 보기, 깨진 한글), 마지막 수단 모델 안내, 채점 |
| `test_energy.py` | 에너지가 없으면 Gemini 를 부르지 않기, 하쿠가 대답했을 때만 빼기, SQL 실행 전에도 동작하기 |
| `test_security.py` | 로그인 확인, 토큰 기억, 요청 제한 (1분·하루), 사용량 초과 안내 |

## 새 테스트 쓰기

`conftest.py` 의 `fake_gemini` 가 가짜 Gemini 다.

```python
def test_예시(api, fake_gemini):
    fake_gemini.handlers["haku"] = lambda call: "하쿠의 대답"           # 하쿠는 "haku"
    fake_gemini.handlers["CheckResult"] = lambda call: check_result()   # 나머지는 응답 형식 이름
    fake_gemini.delays["check-1"] = 0.5                                 # 이 모델은 0.5초 뒤에 답한다 (STUCK 이면 멈춤)
    body = api.post("/ask-haku", json={"message": "...", "history": []}).get_json()
    assert fake_gemini.names() == [...]                                 # 부른 순서
```

헤징 시간은 실제 값의 비율대로 줄여 쓴다. (5초 → 0.2초, 6초 → 0.3초, 1초 → 0.05초)
