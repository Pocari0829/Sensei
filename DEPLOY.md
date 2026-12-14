# Vercel 배포

같은 저장소로 Vercel 프로젝트를 **두 개** 만든다.

| | 프론트 | 백엔드 |
|---|---|---|
| 하는 일 | 화면 (HTML/JS/CSS, PWA) | 하쿠·정오 판별·문제 생성·채점 (Flask + Gemini) |
| Root Directory | 비워 둠 (저장소 맨 위) | `backend` |
| 설정 파일 | 맨 위 `vercel.json` (`node build_config.mjs` 로 `config.js` 를 만든다) | `backend/vercel.json` (Flask). 이 파일이 없으면 맨 위 `vercel.json` 이 백엔드에도 적용돼서 빌드가 실패한다. Flask `app` 은 `backend/app.py` 에서 알아서 찾는다 |
| 주소 예 | `https://sensei.vercel.app` | `https://sensei-api.vercel.app` |

왜 둘로 나누나: 프론트는 정적 파일이고 백엔드는 파이썬 서버라서 빌드 방법이 다르다.
하나로 합칠 수도 있지만(Vercel Services, 베타) 설정이 복잡해서 지금은 나눈다.

배포 순서: **백엔드 → 프론트 → 백엔드에 프론트 주소 넣기 → Supabase·Google 에 프론트 주소 넣기**
(서로의 주소가 필요해서 이 순서가 편하다)

---

## 1. 백엔드 프로젝트

1. Vercel → **Add New… → Project** → GitHub 의 `Pocari0829/Sensei` → **Import**
2. **Root Directory** → `Edit` → `backend` 선택
3. **Framework Preset** 이 `Flask` 로 잡히는지 확인 (`backend/requirements.txt` 에 Flask 가 있어서 자동으로 잡힌다)
4. **Environment Variables** 에 아래 값을 넣는다. 값은 내 컴퓨터의 `.env` 에서 복사한다.

   | 이름 | 값 |
   |---|---|
   | `GEMINI_API_KEY` | Gemini 키 (**비밀**) |
   | `HAKU_MODEL`, `CHECK_MODEL`, `QUIZ_MODEL`, `GRADE_MODEL`, `LEVEL_MODEL` | `.env` 와 같은 값 |
   | `SUPABASE_URL` | `https://<프로젝트 ref>.supabase.co` |
   | `SUPABASE_ANON_KEY` | Publishable key (`sb_publishable_...`) |
   | `FRONTEND_ORIGINS` | 일단 `http://localhost:8000` (프론트를 배포한 뒤 3단계에서 고친다) |

   - `AUTH_DISABLED` 는 **넣지 않는다.** (넣으면 로그인 없이 누구나 Gemini 를 쓸 수 있다)
   - `.env` 의 `FLASK_DEBUG`, `PORT`, `API_BASE_URL`, `GOOGLE_CLIENT_ID` 는 백엔드에 필요 없다.
   - `RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_PER_DAY` 는 안 넣으면 기본값(30, 600).
5. **Deploy**
6. 다 되면 백엔드 주소를 브라우저로 열어 본다. 이렇게 나오면 성공:

   ```json
   {"ok": true, "service": "sensei-backend", "gemini_key": true, "supabase": true, "auth_disabled": false, ...}
   ```

   `gemini_key` 나 `supabase` 가 `false` 면 환경변수를 확인하고 **Redeploy** 한다. (환경변수는 다시 배포해야 반영된다)

## 2. 프론트 프로젝트

1. Vercel → **Add New… → Project** → 같은 저장소 → **Import**
2. **Root Directory** 는 그대로 (저장소 맨 위). Framework Preset 은 `Other` (맨 위 `vercel.json` 이 정한다)
3. **Environment Variables**

   | 이름 | 값 |
   |---|---|
   | `SUPABASE_URL` | 백엔드와 같은 값 |
   | `SUPABASE_ANON_KEY` | 백엔드와 같은 값 |
   | `GOOGLE_CLIENT_ID` | `.env` 와 같은 값 (`...apps.googleusercontent.com`) |
   | `API_BASE_URL` | 1단계의 백엔드 주소 (예: `https://sensei-api.vercel.app`, 끝에 `/` 없이) |

   이 네 값은 브라우저에 그대로 보이는 값이다. (`config.js`) **Gemini 키는 여기에 넣지 않는다.**
4. **Deploy** → 프론트 주소를 적어 둔다. (예: `https://sensei.vercel.app`)

## 3. 백엔드에 프론트 주소 넣기 (CORS)

백엔드 프로젝트 → **Settings → Environment Variables** → `FRONTEND_ORIGINS` 를 고친다.

```
https://sensei.vercel.app,http://localhost:8000
```

쉼표로 여러 개, 끝에 `/` 없이. 저장한 뒤 **Deployments → 맨 위 → Redeploy**.
백엔드 주소(`/`)를 다시 열어서 `frontend_origins` 에 프론트 주소가 들어 있으면 된다.

> 이게 빠지면 화면에서 하쿠에게 말을 걸 때 "Failed to fetch" 가 뜬다. (브라우저가 응답을 막는다)

## 4. Supabase 와 Google 에 프론트 주소 넣기

로그인이 배포 주소에서도 되게 한다.

- **Supabase** → Authentication → **URL Configuration**
  - Site URL: 프론트 주소 (`https://sensei.vercel.app`)
  - Redirect URLs 에 추가: `https://sensei.vercel.app/**`
  - (이메일 가입 확인 메일, 카카오 로그인이 끝나고 돌아올 주소다. `http://localhost:8000/**` 는 개발용으로 남겨 둔다)
- **Google Cloud Console** → API 및 서비스 → 사용자 인증 정보 → OAuth 클라이언트(웹) → **승인된 JavaScript 원본**에 프론트 주소 추가
  - Google 로그인 버튼이 이 주소에서 뜨게 한다. 반영까지 몇 분 걸릴 수 있다.

## 5. 확인

프론트 주소에서:
1. Google / 이메일 로그인
2. 채팅: 설명 보내기, [더 쉽게], [모르겠어]
3. 시험지: 문제 만들기, 채점
4. 학습 기록, 프로필

---

## 알아 둘 것 (Vercel 의 서버는 항상 켜져 있는 서버가 아니다)

- **처음 요청이 느릴 수 있다.** 한동안 요청이 없으면 서버가 꺼졌다가 다음 요청 때 켜진다. (몇 초)
- **요청 제한(`security.py`)과 "느린 모델 뒤로 미루기"(`_slow_until`)는 서버 메모리에 있다.**
  Vercel 은 요청이 많으면 서버를 여러 개 띄우고, 다시 배포하면 비운다. 그래서 요청 제한은 서버마다 따로 세지고 가끔 초기화된다.
  지금 규모(학교 프로젝트)에서는 괜찮다. 사용자가 많아지면 Redis 같은 공용 저장소로 옮길 것.
- **함수 실행 시간**: Hobby(무료) 요금제는 요청 하나에 최대 300초. 우리 요청은 15초 안팎이라 넉넉하다.
- **Hobby 요금제는 비상업용만** 쓸 수 있다. 돈을 받는 서비스가 되면 Pro 로 바꿔야 한다.
- **미리보기 배포(Preview)** 주소는 배포할 때마다 바뀌어서 `FRONTEND_ORIGINS` 에 없다. 그래서 미리보기 화면에서는 하쿠 대화가 막힌다. 확인은 본 배포(Production) 주소에서 한다.
- `Procfile`(gunicorn)은 Railway / Render 같은 곳에 배포할 때 쓰는 파일이다. Vercel 은 쓰지 않는다.
