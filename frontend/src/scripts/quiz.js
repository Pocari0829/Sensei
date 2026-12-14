// ─────────────────────────────────────────────
// quiz.html 전용 스크립트.
// [퀴즈 풀기] 로 들어오면 그 세션의 대화로 백엔드(/generate-quiz)가 문제를 만들고
// (빈칸 / 객관식 중 어느 유형으로 낼지도 백엔드의 Gemini 가 고른다),
// 만든 문제와 사용자가 쓴 답은 DB(quiz_items)에 저장한다. 자세한 흐름은 아래 "시험지 생성 연결".
// 맨 위 부제목은 ?topic=(개념 복습으로 들어왔을 때)이 있으면 그 개념, 없으면 그 대화의 주제로 채운다. (showSubtitle)
// ─────────────────────────────────────────────

// ─────────────────────────────────────────────
// (추가) 시험지 생성 연결
// [퀴즈 풀기] 로 이 페이지에 들어오면(?session=세션 id), 그 세션의 대화를
// 백엔드 /generate-quiz 로 보내고, 받은 문제로 예시 카드(Q1, Q2)를 바꿔 그린다.
// 만든 문제는 대화마다 DB(quiz_items)에 저장해서 쌓아 둔다. 대화를 더 나눈 뒤 다시 들어오면
// 예전 문제는 그대로 두고 새 문제를 하나 더 만들어 아래에 덧붙인다.
// quiz.html 은 건드리지 않고, 화면에 뜬 뒤에 카드만 교체한다.
// (import 는 모듈 맨 위가 아니어도 동작한다)
// ─────────────────────────────────────────────
import * as store from "./store.js";
import { SLOW_NOTICE_MS, generateQuiz, gradeQuiz } from "./api.js";
import { getLevel } from "./user.js";
import { openQuizItem, refreshEnergy, showEnergy } from "./energy.js";

// 나중에 채점할 때 쓰려고 받은 정답을 여기 보관해둔다. (화면에는 안 보임)
let currentQuizItems = [];
// 지금 화면의 시험지 {items, userAnswers, messageCount}. [채점하기] 가 쓴다.
let currentQuiz = null;
// 문제를 만드는 중인지. 다 만들 때까지 [채점하기] 를 막는다. (일부만 먼저 채점하면 "새 문제를 모두 맞혔다" 를 따질 수 없다)
let isMakingQuiz = false;

// ─────────────────────────────────────────────
// 답 저장: 사용자가 쓴(고른) 답을 문제마다 DB(quiz_items.user_answer)에 저장한다.
// 빈칸 문제는 글자를 칠 때마다 저장하면 요청이 너무 많아지므로,
// 입력이 멈추고 잠깐 뒤에 저장하고, 입력칸을 벗어날 때는 바로 저장한다.
// ─────────────────────────────────────────────
const ANSWER_SAVE_DELAY = 600;
const answerSaveTimers = new Map();

function saveAnswer(item, value) {
  // DB 에 저장되지 않은 문제(id 없음)는 답도 저장할 곳이 없다.
  if (!item?.id) return;
  store.saveQuizAnswer(item.id, value).catch((err) => console.warn("답을 저장하지 못했어요:", err));
}

function saveAnswerSoon(item, value) {
  clearTimeout(answerSaveTimers.get(item?.id));
  answerSaveTimers.set(
    item?.id,
    setTimeout(() => {
      answerSaveTimers.delete(item?.id);
      saveAnswer(item, value);
    }, ANSWER_SAVE_DELAY),
  );
}

/** 기다리던 저장이 있으면 지금 바로 저장한다. */
function saveAnswerNow(item, value) {
  if (!answerSaveTimers.has(item?.id)) return;
  clearTimeout(answerSaveTimers.get(item?.id));
  answerSaveTimers.delete(item?.id);
  saveAnswer(item, value);
}

function escapeQuizHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

/** 객관식 문제인지. (예전에 저장된 문제는 type 이 없으므로 빈칸 문제로 본다) */
function isChoice(item) {
  return item.type === "choice" && Array.isArray(item.choices) && item.choices.length > 0;
}

function quizCard(item, index) {
  const n = index + 1;

  if (isChoice(item)) {
    const options = item.choices
      .map(
        (choice, k) => `
        <label class="q-choice">
          <input type="radio" name="q-${index}" value="${k}" />
          <span class="q-choice__num">${k + 1}</span>
          <span class="q-choice__text">${escapeQuizHtml(choice)}</span>
        </label>`,
      )
      .join("");

    return `
    <div class="card q-card" data-index="${index}">
      <p class="q-card__label">문제 ${n}. <span class="q-card__type">객관식</span></p>
      <p class="q-card__text">${escapeQuizHtml(item.question)}</p>
      <div class="q-choices" role="radiogroup" aria-label="문제 ${n} 보기">${options}</div>
    </div>`;
  }

  const count = item.answers?.length ?? 0;
  const placeholder =
    count > 1 ? `빈칸 ${count}개의 답을 순서대로 입력하세요...` : "답을 입력하세요...";

  return `
    <div class="card q-card" data-index="${index}">
      <p class="q-card__label">문제 ${n}.</p>
      <p class="q-card__text">${escapeQuizHtml(item.question)}</p>
      <textarea rows="2" placeholder="${placeholder}" aria-label="문제 ${n} 답안"></textarea>
    </div>`;
}

// 안내 카드("만드는 중이에요..." 같은 글)는 화면에 하나만 있고, 이 id 로 찾는다.
const NOTE_ID = "quiz-note";

// 시험지에 있어야 하는 최소 문제 수. 이보다 적으면 대화가 그대로여도 모자란 만큼 만든다. (팀 논의 D3, 2026-12-14 에 3개로 결정)
// 채팅에서 미리 만든 1문제가 먼저 보이고, 나머지는 시험지 화면에서 하나씩 이어서 만든다.
const MIN_QUIZ_ITEMS = 3;

// 대화가 짧아서 3문제를 다 못 만들 때가 있다. (백엔드가 "낼 내용이 더 없다" 고 답함)
// 그때 대화 길이를 이 브라우저에 적어 두고, 대화가 그대로인 동안에는 모자란 문제를 다시 만들지 않는다.
// 적어 두지 않으면 시험지를 열 때마다 Gemini 를 불러서 같은 "못 만들었어요" 를 받는다.
function emptyMarkKey(sessionId) {
  return `sensei.quiz-empty.${sessionId}`;
}

/** 이 세션에서 "더 낼 내용이 없다" 를 받았을 때의 대화 길이. 없으면 -1. */
function readEmptyMark(sessionId) {
  try {
    const value = localStorage.getItem(emptyMarkKey(sessionId));
    return value === null ? -1 : Number(value);
  } catch {
    return -1;
  }
}

function writeEmptyMark(sessionId, talkLength) {
  try {
    localStorage.setItem(emptyMarkKey(sessionId), String(talkLength));
  } catch {
    // 저장소가 막혀 있으면(시크릿 모드 등) 다음에 한 번 더 시도할 뿐이다.
  }
}
// 개념 이름(?focus=)의 최대 길이. 주소에 긴 글을 넣어도 백엔드로 그대로 가지 않게. (백엔드의 FOCUS_MAX_CHARS 와 같은 값)
const FOCUS_MAX_LENGTH = 50;
// 문제 만들기나 채점이 SLOW_NOTICE_MS(15초) 넘게 걸릴 때 안내 카드에 보여주는 글.
const SLOW_QUIZ_NOTE = "문제를 만드는 데 시간이 조금 걸리고 있어요. 조금만 더 기다려 주세요...";
const SLOW_GRADE_NOTE = "채점이 조금 늦어지고 있어요. 조금만 더 기다려 주세요...";
// 새로 만든 문제를 모두 맞혀서 에너지를 돌려받았을 때 시험지 맨 아래에 보여주는 글.
const ALL_CORRECT_NOTE = "새 문제를 모두 맞혔어요! 에너지를 돌려받았어요.";
const MAKING_BUTTON_TEXT = "문제 만드는 중...";

function infoCard(text) {
  return `
    <div class="card q-card" id="${NOTE_ID}">
      <p class="q-card__text">${escapeQuizHtml(text)}</p>
    </div>`;
}

/** 예시 카드를 모두 지우고 새 카드 HTML 로 바꾼다. */
function replaceCards(html) {
  const cards = document.querySelectorAll(".q-card");
  const anchor = cards[0]?.previousElementSibling;
  cards.forEach((c) => c.remove());
  anchor?.insertAdjacentHTML("afterend", html);
}

/**
 * 하단 진행 막대: 전체 문제 중 답을 쓴(또는 이미 채점된) 문제의 비율.
 * 답을 쓸 때마다 차오르고, 전부 채점되면 100% 가 된다.
 * (예전에는 quiz.html 에 적힌 width: 50% 그대로라 몇 문제를 풀든 항상 절반이었다)
 */
function updateProgress(quiz) {
  const fill = document.querySelector(".progress-bar__fill");
  const bar = document.querySelector(".progress-bar");
  if (!fill) return;
  const items = quiz?.items ?? [];
  const done = items.filter(
    (item, i) => item.isCorrect === true || item.isCorrect === false || String(quiz.userAnswers?.[i] ?? "").trim() !== "",
  ).length;
  const percent = items.length > 0 ? Math.round((done / items.length) * 100) : 0;
  fill.style.width = `${percent}%`;
  bar?.setAttribute("aria-valuenow", String(percent));
}

function updatePager(total) {
  const pager = document.querySelector(".pager");
  const pagerText = document.querySelector(".pager-text");
  if (pager) {
    pager.innerHTML = Array.from({ length: total }, (_, i) =>
      i === 0 ? `<span class="is-active"></span>` : `<span></span>`,
    ).join("");
  }
  if (pagerText) pagerText.textContent = total > 0 ? `1 / ${total}` : "0 / 0";
  // 문제가 없으면 막대도 비운다. (문제가 있으면 그린 뒤 updateFooter 가 채운다)
  if (total === 0) updateProgress(null);
}

/**
 * from 번째 문제부터: 저장된 답을 채우고, 고칠 때마다 같이 저장되게 한다.
 * 빈칸 문제는 입력한 글을, 객관식은 고른 보기의 글을 userAnswers 에 넣고 DB 에 저장한다.
 */
function bindAnswers(quiz, from = 0) {
  const setAnswer = (i, value) => {
    quiz.userAnswers = quiz.userAnswers ?? [];
    quiz.userAnswers[i] = value;
    updateProgress(quiz);
  };

  document.querySelectorAll(".q-card[data-index]").forEach((card) => {
    const i = Number(card.dataset.index);
    if (i < from) return;
    const item = quiz.items[i];
    const saved = quiz.userAnswers?.[i] ?? "";

    const textarea = card.querySelector("textarea");
    if (textarea) {
      textarea.value = saved;
      textarea.addEventListener("input", () => {
        setAnswer(i, textarea.value);
        saveAnswerSoon(item, textarea.value);
      });
      textarea.addEventListener("blur", () => saveAnswerNow(item, textarea.value));
      return;
    }

    const choices = item?.choices ?? [];
    card.querySelectorAll('input[type="radio"]').forEach((radio) => {
      radio.checked = saved !== "" && choices[Number(radio.value)] === saved;
      radio.addEventListener("change", () => {
        if (!radio.checked) return;
        setAnswer(i, choices[Number(radio.value)]);
        saveAnswer(item, choices[Number(radio.value)]);
      });
    });
  });
}

/** 저장된 문제를 전부 그린다. note 가 있으면 맨 아래에 안내 카드를 하나 덧붙인다. */
function showQuiz(quiz, note = "") {
  currentQuiz = quiz;
  currentQuizItems = quiz.items;
  replaceCards(quiz.items.map(quizCard).join("") + (note ? infoCard(note) : ""));
  updatePager(quiz.items.length);
  bindAnswers(quiz);
  applyGrades(quiz);
}

/** 맨 아래 안내 카드의 글만 바꾼다. 이미 그려진 문제 카드는 건드리지 않는다. */
function setNote(text) {
  const el = document.querySelector(`#${NOTE_ID} .q-card__text`);
  if (el) el.textContent = text;
}

/**
 * 안내 카드 자리에 새 문제 카드(from 번째부터)를 끼워 넣는다.
 * 전체를 다시 그리지 않으므로, 예전 문제에 입력 중이던 답과 커서가 그대로 유지된다.
 */
function appendNewCards(quiz, from, scroll = from > 0) {
  const note = document.getElementById(NOTE_ID);
  if (!note) {
    showQuiz(quiz);
    return;
  }

  const html = quiz.items
    .slice(from)
    .map((item, k) => quizCard(item, from + k))
    .join("");
  note.insertAdjacentHTML("beforebegin", html);
  note.remove();

  currentQuiz = quiz;
  currentQuizItems = quiz.items;
  updatePager(quiz.items.length);
  bindAnswers(quiz, from);
  applyGrades(quiz);

  // 예전 문제 아래에 붙었으면, 새 문제가 보이도록 그쪽으로 내려간다.
  // (한 번에 여러 문제를 만들 때 두 번째부터는 내려가지 않는다. 첫 문제를 읽는 중일 수 있으므로)
  if (scroll) {
    document.querySelectorAll(".q-card")[from]?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
}

// ─────────────────────────────────────────────
// 맨 위 부제목: "광합성 · 개념 복습" (프로필의 다시 볼 개념, [+ 막히기 쉬운 문제] 로 들어옴)
//            또는 "광합성은 엽록체에서… · 대화 복습" (채팅의 [퀴즈 풀기], 시험지 목록으로 들어옴)
// ─────────────────────────────────────────────
// ?topic= 은 채팅·시험지 목록도 대화 주제로 넘기므로, 대화 주제와 다를 때만 개념 복습으로 본다.
function showSubtitle(topic, session) {
  const subEl = document.getElementById("quiz-sub");
  if (!subEl) return;
  const sessionTopic = session?.topic || null;
  if (topic && topic !== sessionTopic) subEl.textContent = `${topic} · 개념 복습`;
  else if (sessionTopic || topic) subEl.textContent = `${sessionTopic || topic} · 대화 복습`;
  else subEl.textContent = "대화 복습";
}

// ─────────────────────────────────────────────
// [+ 막히기 쉬운 문제]: 내가 가장 자주 막힌 개념(틀린 횟수 + "더 쉽게"·"모르겠어" 횟수)으로 문제를 하나 더 만든다.
// 프로필의 "다시 볼 개념" 과 같은 목록(store.getProfileStats 의 gaps, 많이 막힌 순서로 3개)을 쓰고,
// 누르면 그 개념을 배운 대화의 시험지로 가서 그 개념 문제를 만든다. (?focus= 흐름은 loadQuiz 가 그대로 처리)
// 방금 이 개념으로 들어왔으면(?topic=) 같은 개념을 또 고르지 않고 다음 개념을 고른다.
// 막힌 개념이 하나도 없으면 버튼을 숨긴 채로 둔다.
// ─────────────────────────────────────────────
async function setupStuckChip(currentTopic) {
  const chip = document.getElementById("stuck-chip");
  if (!chip) return;
  let gaps;
  try {
    ({ gaps } = await store.getProfileStats());
  } catch (err) {
    console.warn("막힌 개념을 불러오지 못했어요:", err);
    return;
  }
  const current = store.conceptKey(currentTopic);
  const gap = gaps.find((g) => store.conceptKey(g.concept) !== current) ?? gaps[0];
  if (!gap) return;

  chip.title = `'${gap.concept}' 문제 만들기`;
  chip.setAttribute("aria-label", `막히기 쉬운 문제: '${gap.concept}' 문제 만들기`);
  chip.hidden = false;
  chip.addEventListener("click", () => {
    chip.disabled = true;
    const params = new URLSearchParams({ topic: gap.concept, focus: gap.concept });
    if (gap.sessionId) params.set("session", gap.sessionId);
    window.location.href = `./quiz.html?${params}`;
  });
}

/**
 * 아직 에너지를 내지 않은 문제를 연다. 채팅에서 미리 만들어 둔 문제가 여기서 열리면서 에너지가 빠진다. (문제마다 한 번만)
 * 에너지가 모자라면 열지 못한 문제를 시험지에서 감추고 안내 문구를 돌려준다. 문제는 DB 에 남아서 다음에 열 수 있다.
 */
async function openUnpaidItems(quiz) {
  for (const item of quiz.items.filter((it) => !it.isPaid)) {
    const opened = await openQuizItem(item.id);
    if (!opened.ok) {
      quiz.userAnswers = quiz.userAnswers.filter((_, i) => quiz.items[i].isPaid);
      quiz.items = quiz.items.filter((it) => it.isPaid);
      return opened.error;
    }
    item.isPaid = true;
  }
  return "";
}

async function loadQuiz() {
  refreshEnergy();
  // 채팅의 [퀴즈 풀기] 가 넘겨준 세션. 없으면(주소로 바로 들어옴) 가장 최근에 대화한 세션.
  const params = new URLSearchParams(window.location.search);
  const sessionId = params.get("session");
  // 프로필의 "다시 볼 개념" 에서 들어왔으면 그 개념. 이 개념을 묻는 새 문제를 하나 만든다.
  const focus = params.get("focus")?.trim().slice(0, FOCUS_MAX_LENGTH) || null;
  const topic = params.get("topic")?.trim() || null;
  setupStuckChip(topic);
  if (focus) {
    // 새로고침하거나 뒤로 가기로 다시 들어왔을 때 또 만들지 않게, 주소에서 focus 를 지운다.
    params.delete("focus");
    history.replaceState(null, "", `${window.location.pathname}?${params}`);
  }
  let session;
  let quiz;
  try {
    session = sessionId ? await store.getSession(sessionId) : await store.getLatestSession();
    // 이 대화로 지금까지 만든 문제들. 없으면 빈 시험지에서 시작한다.
    quiz = session ? await store.getQuiz(session.id) : null;
    showSubtitle(topic, session);
  } catch (err) {
    showSubtitle(topic, null);
    replaceCards(infoCard(`대화를 불러오지 못했어요. 잠시 후 새로고침해 주세요. (${err.message})`));
    updatePager(0);
    return;
  }

  // 학습과 상관없는 말과 그 경고는 빼고 보낸다.
  const talk = store.messagesForAI(session?.messages ?? []);

  if (talk.length === 0) {
    replaceCards(infoCard("아직 하쿠와 나눈 대화가 없어요. 먼저 설명을 해주세요!"));
    updatePager(0);
    return;
  }

  const shortage = await openUnpaidItems(quiz);
  if (shortage) {
    showQuiz(quiz, shortage);
    return;
  }

  // 만들 문제 수:
  //   시험지가 MIN_QUIZ_ITEMS 개보다 적으면 → 모자란 만큼 (대화가 그대로여도. 채팅에서 미리 만든 1문제 뒤를 채운다)
  //     단, 지금 대화 길이에서 이미 "더 낼 내용이 없다" 를 받았으면 채우지 않는다. (readEmptyMark)
  //   충분하면 → 마지막으로 문제를 만든 뒤에 대화가 늘었을 때만 1개
  //   대화도 그대로면(새로고침, 그냥 다시 들어옴) 저장된 문제만 보여주고 Gemini 를 부르지 않는다.
  //   "다시 볼 개념" 에서 들어왔으면(focus) → 대화가 그대로여도 그 개념 문제를 1개. (첫 번째로 만드는 문제가 그 개념 문제)
  const hasNewTalk = talk.length > quiz.messageCount;
  const topUp = readEmptyMark(session.id) === talk.length ? 0 : MIN_QUIZ_ITEMS - quiz.items.length;
  const toMake = Math.max(topUp, hasNewTalk || focus ? 1 : 0);
  if (toMake === 0) {
    showQuiz(quiz);
    return;
  }

  // 예전 문제는 먼저 그대로 보여주고, 그 아래에 "만드는 중" 안내를 붙인다.
  // 백엔드는 한 번에 한 문제를 만드므로 toMake 번 부른다.
  // 한 문제가 만들어질 때마다 바로 보여주고, 다음 문제는 그 아래에서 이어서 만든다.
  const firstNote = focus
    ? `'${focus}' 문제를 만드는 중이에요...`
    : quiz.items.length > 0
      ? "문제를 더 만드는 중이에요..."
      : "대화를 바탕으로 문제를 만드는 중이에요...";
  isMakingQuiz = true;
  showQuiz(quiz, firstNote);
  try {
    await makeQuizItems(session, quiz, talk, toMake, focus);
  } finally {
    isMakingQuiz = false;
    updateFooter(quiz);
  }
}

/** 문제를 toMake 개까지 하나씩 만들어 보여준다. 실패하거나 낼 내용이 없으면 거기서 멈추고 안내를 남긴다. */
async function makeQuizItems(session, quiz, talk, toMake, focus) {
  let notice = "";
  for (let made = 0; made < toMake; made += 1) {
    if (made > 0) {
      document.querySelectorAll(".q-card")[quiz.items.length - 1]?.insertAdjacentHTML(
        "afterend",
        infoCard("다음 문제를 만드는 중이에요..."),
      );
    }

    // 15초가 지나도 문제가 안 오면 "만드는 중" 안내 카드의 글을 "조금만 더 기다려 주세요" 로 바꾼다.
    const slowTimer = setTimeout(() => setNote(SLOW_QUIZ_NOTE), SLOW_NOTICE_MS);
    const result = await addOneQuizItem(session, quiz, talk, made === 0 && quiz.items.length > 0, made === 0 ? focus : null);
    clearTimeout(slowTimer);
    if (result.notice) notice = result.notice;

    // 시험지가 비어 있는데 대화에 낼 만한 내용이 없으면, 채팅으로 돌려보내서 더 설명하게 한다.
    // (chat.js 가 ?notice=need-more 를 보고 "아직 문제를 만들 수 없어요…" 알림을 띄운다)
    if (result.empty && quiz.items.length === 0) {
      const params = new URLSearchParams({ session: session.id, notice: "need-more" });
      window.location.replace(`./chat.html?${params}`);
      return;
    }

    // 실패하거나 낼 내용이 없으면 거기서 멈춘다. 이미 만든 문제는 화면과 DB 에 그대로 남는다.
    // 낼 내용이 없었으면 대화 길이를 적어 둬서, 대화가 늘기 전에는 다시 부르지 않는다.
    if (result.empty) writeEmptyMark(session.id, talk.length);
    if (!result.ok) {
      setNote(result.error);
      return;
    }
  }

  // 마지막 수단 모델로 만든 문제가 있었으면 맨 아래에 안내 카드를 붙인다. (저장하지 않으므로 다시 들어오면 사라진다)
  if (notice) {
    const cards = document.querySelectorAll(".q-card");
    cards[cards.length - 1]?.insertAdjacentHTML("afterend", infoCard(notice));
  }
}

/**
 * 문제를 하나 만들어 DB 에 저장하고, 안내 카드 자리에 그린다. scroll 이면 새 문제 쪽으로 화면을 내린다.
 * focus(개념 이름)를 주면 그 개념을 묻는 문제를 만든다.
 * 돌려주는 것: {ok: true, notice?} | {ok: false, error, empty?}
 *   empty 는 대화에서 문제로 낼 만한 내용을 찾지 못했을 때 true 다.
 *   notice 는 백엔드가 마지막 수단 모델로 만들었을 때의 "오늘 사용량이 많아서…" 안내다.
 */
async function addOneQuizItem(session, quiz, history, scroll, focus = null) {
  // 이미 낸 문제를 같이 보내서, 겹치지 않는 새 문제를 받는다.
  // 문제 유형(빈칸 주관식 / 객관식)은 정해서 보내지 않는다. 백엔드의 Gemini 가 대화 내용에 더 맞는 쪽을 고른다.
  // 내 수준(1~5)도 같이 보내서, 수준이 높을수록 더 어려운 문제를 받는다. 못 읽으면 수준 없이 만든다.
  const level = await getLevel().catch((err) => {
    console.warn("수준을 불러오지 못했어요:", err);
    return null;
  });
  const result = await generateQuiz(history, quiz.items.map((item) => item.question), level, focus);

  // 실패해도 예전 문제는 화면에 그대로 남는다. 저장도 바꾸지 않으므로 다음에 다시 시도된다.
  if (!result.ok) {
    return { ok: false, error: result.error || "문제를 만들지 못했어요. 다시 시도해주세요." };
  }

  const newItems = result.items ?? [];
  if (newItems.length === 0) {
    const error = "대화에서 문제를 만들 만한 내용을 더 찾지 못했어요.";
    return { ok: false, empty: true, error: result.notice ? `${error} ${result.notice}` : error };
  }

  // 새 문제를 DB 에 저장한다. 실패하면 문제를 보여주지 않는다.
  // (저장된 문제가 아니면 답도 저장할 수 없으므로. 다음에 들어오면 다시 만든다)
  let savedItems;
  try {
    savedItems = await store.addQuizItems(session.id, newItems, history.length);
  } catch (err) {
    return { ok: false, error: `문제를 저장하지 못했어요. 잠시 후 다시 들어와 주세요. (${err.message})` };
  }

  // 새 문제의 에너지를 낸다. 그사이 모자라게 됐으면 보여주지 않고, 다음에 시험지를 열 때 다시 연다.
  for (const item of savedItems.filter((it) => !it.isPaid)) {
    const opened = await openQuizItem(item.id);
    if (!opened.ok) return { ok: false, error: opened.error };
    item.isPaid = true;
  }

  // 예전 문제는 그대로 두고 뒤에 추가만 한다.
  const before = quiz.items.length;
  quiz.items.push(...savedItems);
  quiz.messageCount = history.length;
  appendNewCards(quiz, before, scroll);
  return { ok: true, notice: result.notice };
}

// ─────────────────────────────────────────────
// 채점: 아래쪽의 [채점하기] 를 누르면 아직 채점하지 않은 문제를 채점하고 결과를 카드에 보여준다.
//   객관식      고른 보기가 정답 보기와 같으면 정답. (Gemini 를 부르지 않는다)
//   빈칸 주관식  띄어쓰기·문장부호·대소문자를 빼고 정답과 글자가 같으면 바로 정답.
//               다르면 백엔드(/grade-quiz)의 Gemini 가 뜻이 같은지 본다. ("S" 와 "황" 같은 표기 차이)
// 채점 결과는 DB(quiz_items.is_correct)에 저장되고, 채점한 문제는 답을 고칠 수 없다.
// 대화를 더 해서 새 문제가 붙으면 그 문제만 다시 채점할 수 있다.
// ─────────────────────────────────────────────
const submitBtn = document.querySelector(".quiz-footer .pill--primary");

/** 비교용으로 띄어쓰기, 문장부호, 대소문자를 뺀다. */
function normalizeAnswer(text) {
  return String(text ?? "")
    .toLowerCase()
    .replace(/[\s.,·:;!?'"()[\]{}~\-]/g, "");
}

/** 빈칸 답이 정답과 글자로 똑같은지. 빈칸이 여러 개면 쉼표·빗금·줄바꿈으로 나눠 순서대로 비교한다. */
function sameAsAnswers(answers, userAnswer) {
  const parts = answers.length > 1 ? String(userAnswer).split(/[,/\n]/) : [userAnswer];
  return parts.length === answers.length && answers.every((a, i) => normalizeAnswer(a) === normalizeAnswer(parts[i]));
}

/** 채점한 문제 카드에 결과를 보여주고 답을 못 고치게 막는다. */
function applyGrades(quiz) {
  document.querySelectorAll(".q-card[data-index]").forEach((card) => {
    const item = quiz.items[Number(card.dataset.index)];
    if (!item || item.isCorrect === null || item.isCorrect === undefined) return;

    card.classList.toggle("q-card--correct", item.isCorrect);
    card.classList.toggle("q-card--wrong", !item.isCorrect);
    card.querySelectorAll("textarea, input").forEach((el) => (el.disabled = true));

    if (!card.querySelector(".q-result")) {
      const text = item.isCorrect ? "정답이에요!" : `오답이에요. 정답: ${item.answers.join(", ")}`;
      card.insertAdjacentHTML("beforeend", `<p class="q-result">${escapeQuizHtml(text)}</p>`);
    }
  });
  updateFooter(quiz);
}

/** 채점할 문제가 남았으면 [채점하기], 다 채점했으면 점수와 [기록 보기] 를 보여준다. */
function updateFooter(quiz) {
  updateProgress(quiz);
  if (!submitBtn) return;
  const graded = quiz.items.filter((item) => item.isCorrect === true || item.isCorrect === false);
  const ungraded = quiz.items.length - graded.length;
  const doneText = ungraded > 0 ? "채점하기" : "기록 보기";
  submitBtn.textContent = isMakingQuiz ? MAKING_BUTTON_TEXT : doneText;

  const pagerText = document.querySelector(".pager-text");
  if (pagerText && graded.length > 0) {
    pagerText.textContent = `정답 ${graded.filter((item) => item.isCorrect).length} / ${graded.length}`;
  }
}

async function gradeAll() {
  const quiz = currentQuiz;
  const todo = quiz.items.map((item, i) => i).filter((i) => quiz.items[i].isCorrect === null);
  const answerOf = (i) => String(quiz.userAnswers?.[i] ?? "").trim();

  // 바로 채점할 수 있는 것부터. 판단이 필요한 빈칸 답만 Gemini 에게 보낸다.
  const results = new Map();
  const needGemini = [];
  for (const i of todo) {
    const item = quiz.items[i];
    const answer = answerOf(i);
    if (!answer) results.set(i, false);
    else if (isChoice(item)) results.set(i, answer === item.answers[0]);
    else if (sameAsAnswers(item.answers, answer)) results.set(i, true);
    else needGemini.push(i);
  }

  if (needGemini.length > 0) {
    const res = await gradeQuiz(
      needGemini.map((i) => ({ question: quiz.items[i].question, answers: quiz.items[i].answers, user_answer: answerOf(i) })),
    );
    if (!res.ok) throw new Error(res.error || "채점하지 못했어요.");
    needGemini.forEach((i, k) => results.set(i, Boolean(res.results[k])));
  }

  const grades = [];
  for (const [i, isCorrect] of results) {
    const item = quiz.items[i];
    item.isCorrect = isCorrect;
    // 채점한 답과 저장된 답이 어긋나지 않게, 기다리던 답 저장은 취소하고 채점 결과와 함께 저장한다.
    clearTimeout(answerSaveTimers.get(item.id));
    answerSaveTimers.delete(item.id);
    grades.push({ id: item.id, answer: answerOf(i), isCorrect });
  }
  applyGrades(quiz);
  // 새 문제를 모두 맞혔으면 저장하는 순간 DB 가 에너지를 돌려준다. 저장이 끝나면 안내와 에너지 배지에 보여준다.
  store
    .saveQuizGrades(quiz.sessionId, grades)
    .then((energy) => {
      if (energy) showEnergy(energy);
      else refreshEnergy();
      if (!energy) return;
      // 돌려받지 못했으면 왜 그런지도 알려준다.
      const correct = grades.filter((g) => g.isCorrect).length;
      if (energy.rewarded) showGradeNote(ALL_CORRECT_NOTE);
      else if (correct < grades.length) {
        showGradeNote(`새 문제 ${grades.length}개 중 ${correct}개를 맞혔어요. 새 문제를 모두 맞혀야 에너지를 돌려받아요.`);
      }
    })
    .catch((err) => console.warn("채점 결과를 저장하지 못했어요:", err));
}

/**
 * 채점에 실패했거나 문제를 모두 맞혔을 때 시험지 맨 아래에 안내 카드(문제를 만들 때 쓰는 것과 같은 카드)를 띄운다.
 * 예전에는 window.alert 팝업이었는데, 팝업은 화면을 막고 다른 화면의 알림과 모양도 달라서 바꿨다.
 * text 가 비어 있으면 카드를 지운다. (다시 채점을 누를 때)
 */
function showGradeNote(text) {
  document.getElementById(NOTE_ID)?.remove();
  if (!text) return;
  const cards = document.querySelectorAll(".q-card");
  const last = cards[cards.length - 1];
  if (!last) return;
  last.insertAdjacentHTML("afterend", infoCard(text));
  document.getElementById(NOTE_ID)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

submitBtn?.addEventListener("click", async (e) => {
  if (isMakingQuiz) {
    e.preventDefault();
    return;
  }
  const hasUngraded = currentQuiz?.items.some((item) => item.isCorrect === null);
  // 채점할 문제가 없으면 원래 링크(학습 기록)로 간다.
  if (!hasUngraded) return;
  e.preventDefault();
  if (submitBtn.getAttribute("aria-disabled") === "true") return;

  submitBtn.setAttribute("aria-disabled", "true");
  submitBtn.textContent = "채점하는 중...";
  showGradeNote("");
  // 15초가 지나도 채점이 안 끝나면 시험지 아래에 "조금만 더 기다려 주세요" 카드를 띄운다. (끝나면 지운다)
  const slowTimer = setTimeout(() => showGradeNote(SLOW_GRADE_NOTE), SLOW_NOTICE_MS);
  try {
    await gradeAll();
    clearTimeout(slowTimer);
    showGradeNote("");
  } catch (err) {
    clearTimeout(slowTimer);
    showGradeNote(`채점하지 못했어요. 잠시 후 다시 눌러 주세요. (${err.message})`);
    updateFooter(currentQuiz);
  } finally {
    submitBtn.removeAttribute("aria-disabled");
  }
});

document.addEventListener("DOMContentLoaded", loadQuiz);
