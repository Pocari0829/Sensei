# 디자인을 바꿀 때 체크리스트

> 팀 논의 D15. 2026-12-14 main 기준으로 코드에서 뽑았습니다.
> 화면 스크립트(`frontend/src/scripts/*.js`)는 HTML 요소를 **id, 클래스, `data-*`, `name`** 으로 찾습니다.
> 아래 표에 있는 것을 지우거나 이름을 바꾸면 버튼이 안 눌리거나 화면이 비어 보입니다.
> 바꿔야 하면 표의 "쓰는 파일"도 같이 고칩니다.

---

## 1. 지켜야 할 규칙 6가지

1. **표에 있는 id 는 그대로 둡니다.** 위치·모양·태그(div → section 등)는 바꿔도 됩니다. 단, 버튼은 `<button>`, 입력칸은 `<input>`/`<textarea>` 로 둡니다.
2. **표에 있는 클래스는 지우지 않습니다.** 새 클래스를 더 붙이는 건 괜찮습니다. (`class="pill pill--primary"` 에 `my-new-style` 을 더하는 식)
3. **`hidden` 이 붙은 요소는 스크립트가 켜고 끕니다.** CSS 로 그 요소에 `display: flex` 같은 값을 주면 `hidden` 이 무시되어 항상 보입니다.
   그럴 때는 같이 `#id[hidden] { display: none; }` 을 적습니다. (예: `.badge--button[hidden]`)
4. **스크립트가 붙였다 떼는 상태 클래스**(아래 3번 표)는 CSS 에 모양이 있어야 합니다. 이름을 바꾸면 스크립트도 바꿉니다.
5. **카드·말풍선처럼 여러 개 나오는 것은 HTML 파일이 아니라 JS 안에 있습니다.** (아래 4번 표) 모양을 바꾸려면 그 JS 의 HTML 문자열을 고칩니다.
6. **`<script>` 줄은 지우지 않습니다.** 페이지 맨 아래의 `guard.js`(로그인 확인), `menu.js`(☰ 메뉴), 화면 스크립트, `pwa.js`(오프라인 안내·앱 설치) 입니다.

---

## 2. 화면별로 지켜야 할 id·클래스

### 공통: ☰ 메뉴 (`menu.js`) — 채팅, 학습 기록, 프로필, 빈틈 시험지, 시험지
| 지킬 것 | 하는 일 |
|---|---|
| `#btn-menu` | ☰ 버튼 (메뉴 열기) |
| `#btn-menu-close` | 메뉴 닫기 버튼 |
| `#menu-overlay` | 메뉴 뒤 어두운 배경 (누르면 닫힘) |
| `#menu` | 메뉴 서랍 |
| `#menu-nickname` | 메뉴 위쪽 닉네임 |
| `#btn-logout` | 로그아웃 |
| 메뉴 링크 `href` | `./chat.html`, `./chat.html?new`, `./history.html`, `./quiz-list.html`, `./profile.html` (주소를 바꾸지 않습니다) |

### 공통: 알림 (`notice.js`) — 채팅, 학습 기록, 프로필
| 지킬 것 | 하는 일 |
|---|---|
| `#alert-banner` | 오류·안내 문구 자리 (`hidden`) |

### 공통: 남은 에너지 (`energy.js`) — 채팅, 시험지
| 지킬 것 | 하는 일 |
|---|---|
| `#energy-badge` (`<button>`), 그 안의 `.energy-badge__count` | 위쪽 오른쪽의 남은 에너지 (`hidden`). 적으면 `energy-badge--low` 가 붙음. 누르면 에너지 창이 열림 |

### 로그인 `index.html` (`login.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `#google-login-btn` | Google 로그인 버튼이 **이 안에 그려집니다.** 비워 두고 크기만 정합니다 |
| `#kakao-login-btn` | 카카오 로그인 버튼 |
| `#login-form`, `#login-email`, `#login-password`, `#login-password-confirm`, `#login-submit` | 이메일 로그인·가입 |
| `#login-mode-btn`, `#login-mode-text` | 로그인 ↔ 가입 전환 |
| `#login-error`, `#login-info` | 오류·안내 문구 (`hidden`) |

### 이름 정하기 `nickname.html` (`nickname.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `#nickname-form`, `#nickname-input`, `#nickname-next` | 닉네임 입력과 다음 버튼 |
| `#nickname-error` | 오류 문구 (`hidden`) |

### 시작 설문 `survey.html` (`survey.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `#survey-form`, `#survey-submit` | 설문 폼과 제출 버튼 |
| `#survey-progress` | "0 / 5" 진행 표시 |
| `#survey-error` | 오류 문구 (`hidden`) |
| `.q-card` | 문항 하나를 감싸는 칸 (답 안 한 문항으로 스크롤할 때 씀) |
| `name="purpose"`, `level`, `subject`, `daily_time`, `concern` | 문항 이름. **`value` 값도 그대로** 둡니다 (DB `users.survey` 에 그 글자로 저장됨) |

### 채팅 `chat.html` (`chat.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `.phone` | 화면 전체 틀 (대화 목록을 펼치면 색이 바뀜) |
| `#topic-header`, `#topic-name` | 위쪽 대화 제목 (`hidden`) |
| `#stage` | 하쿠와 말풍선이 있는 가운데 영역 |
| `#stage-bubble` | 하쿠의 마지막 말 (`hidden`) |
| `#stage-feedback` | 바로잡기 알림 (`hidden`) |
| `#drag-hint`, `#drag-hint-text` | "위로 올려서 전체 대화 보기" (`hidden`) |
| `#message-list` | 전체 대화 목록 (`hidden`) |
| `#quick-actions` | 아래 버튼 묶음 (`hidden`) |
| `#easier-btn`, `#dontknow-btn` | [더 쉽게] [모르겠어] |
| `#quiz-btn` | [퀴즈 풀기 n/3] |
| `#composer`, `#composer-input`, `#send-btn` | 입력칸과 보내기 버튼 (보내는 중에는 멈추기 버튼이 됨) |

### 학습 기록 `history.html` (`history.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `#history-list` | 카드 목록이 그려지는 자리 (비워 둡니다) |
| `#new-session-btn` | [+ 새 세션] |

### 빈틈 시험지 목록 `quiz-list.html` (`quiz-list.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `#quiz-list` | 카드 목록이 그려지는 자리 (비워 둡니다) |
| `.sort-tab` + `data-sort="wrong"`, `"made"`, `"studied"` | 정렬 버튼 3개. `aria-pressed` 로 선택 표시 |

### 시험지 `quiz.html` (`quiz.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `#quiz-sub` | 부제목 ("광합성 · 대화 복습") |
| `#stuck-chip` | [+ 막히기 쉬운 문제] (`hidden`) |
| `.quiz-footer` 안의 `.pill--primary` | [채점하기] 버튼 |
| `.progress-bar`, `.progress-bar__fill` | 아래 진행 막대 |
| `.pager-text` | "1 / 3" 표시 |
| `.pager` | (있으면) 점 표시. 지금 HTML 에는 없음 |

### 프로필 `profile.html` (`profile.js`, `dashboard.js`)
| 지킬 것 | 하는 일 |
|---|---|
| `#avatar-btn`, `#avatar-img`, `#avatar-input`, `#avatar-reset-btn` | 프로필 사진 고르기·되돌리기 |
| `#nickname-text`, `#edit-nickname-btn`, `#nickname-edit`, `#nickname-input`, `#save-nickname-btn` | 닉네임 보기·편집 |
| `#stat-topic` | 최근 학습 주제 |
| `#logout-btn` | 로그아웃 |
| `#streak`, `#activity-chart`, `#activity-summary` | 학습 일수 카드 (차트가 이 안에 그려짐) |
| `#accuracy-body`, `#accuracy-chart`, `#accuracy-correct`, `#accuracy-graded`, `#accuracy-message`, `#accuracy-empty` | 퀴즈 정답률 카드 |
| `#gap-list`, `#gap-empty` | 다시 볼 개념 목록 |

---

## 3. 스크립트가 붙였다 떼는 상태 클래스

CSS 에 이 클래스의 모양이 있어야 합니다.

| 클래스 | 붙는 곳 | 뜻 | 쓰는 파일 |
|---|---|---|---|
| `menu-open` | `<body>` | 메뉴가 열림 | `menu.js` |
| `phone--tinted` | `.phone` | 전체 대화 목록을 펼침 | `chat.js` |
| `stage--swipeable` | `#stage` | 대화가 있어서 위로 밀 수 있음 | `chat.js` |
| `drag-hint--list` | `#drag-hint` | 목록이 펼쳐진 상태의 안내 | `chat.js` |
| `is-typing` | 하쿠 말풍선 | 하쿠가 답을 쓰는 중 | `chat.js` |
| `is-stop` | `#send-btn` | 보내기 → 멈추기 버튼 | `chat.js` |
| `is-leaving` | 처음 환영 화면 | 사라지는 중 | `chat.js` |
| `q-card--correct`, `q-card--wrong` | 시험지 문제 칸 | 채점 결과 | `quiz.js` |
| `energy-badge--low` | `#energy-badge` | 문제 한 개를 열 에너지도 없음 | `energy.js` |
| `is-busy` | 프로필 사진 | 사진 저장 중 | `profile.js` |
| `offline-banner` | 화면 위 | 인터넷이 끊김 | `offline.js` |

---

## 4. HTML 파일이 아니라 JS 안에 있는 모양

여러 개 나오는 카드·말풍선은 스크립트가 HTML 문자열로 만듭니다. 모양을 바꾸려면 이 파일을 고칩니다.

| 무엇 | 파일 | 안에서 스크립트가 찾는 것 (지킬 것) |
|---|---|---|
| 학습 기록 카드 | `history.js` | `.session`(+ `data-id`, `data-topic`), `.session__link`, `.session__topic`, `.session__action`, `[data-rename]`, `.session__edit`, `[data-cancel]`, `.session__delete` |
| 빈틈 시험지 카드 | `quiz-list.js` | `.session__link` (링크 주소 `quiz.html?session=`) |
| 시험지 문제 칸 | `quiz.js` | `.q-card`(+ `data-index`), `.q-card__text`, `textarea`, `input[type="radio"]`, `.q-result` |
| 채팅 말풍선 | `chat.js` | `.bubble--sensei` |
| 처음 환영 화면 | `chat.js` | `#welcome`, `.welcome__start` |
| 에너지 창 (⚡ 배지를 누르면 열림) | `energy.js` | `#energy-sheet`, `.energy-sheet__close`, `.energy-sheet__state`, `.energy-sheet__full`, `.energy-sheet__full-time`, `.energy-meter`, `.energy-meter__fill`, `.energy-meter__text`, `.energy-sheet__next` |
| 다시 볼 개념 항목 | `dashboard.js` | (찾지 않음. 모양만 바꾸면 됨) |
| 인터넷 끊김 안내 | `offline.js` | (찾지 않음. 모양은 `.offline-banner` + `.system`) |

---

## 5. 다 바꾼 뒤에

- [ ] `frontend/service-worker.js` 의 `CACHE_NAME` 숫자를 하나 올립니다. (예: `sensei-v9` → `sensei-v10`) 설치한 앱에 남은 옛 CSS 가 새것으로 바뀝니다.
- [ ] 새 그림·아이콘 파일을 추가했으면 `service-worker.js` 의 `PRECACHE` 목록에도 넣습니다.
- [ ] 직접 눌러 보기 (자동 테스트는 백엔드만 검사합니다)
  - [ ] 로그인 → 채팅에서 설명 3번 → [퀴즈 풀기] → 답 쓰고 [채점하기]
  - [ ] [더 쉽게] [모르겠어], 보내는 중 [멈추기]
  - [ ] ☰ 메뉴로 모든 화면 이동, 로그아웃
  - [ ] 학습 기록: 이름 수정, 삭제 확인 창
  - [ ] 빈틈 시험지: 정렬 3가지, 카드 누르기
  - [ ] 프로필: 사진 바꾸기, 닉네임 편집, 다시 볼 개념 누르기
  - [ ] 개발자 도구 콘솔(F12)에 빨간 오류가 없는지
- [ ] PR 의 Vercel 미리보기 주소에서 휴대폰 크기로도 확인합니다.
