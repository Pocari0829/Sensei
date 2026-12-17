// ─────────────────────────────────────────────
// chat.html 전용 스크립트.
// 예전에는 chat.html(학습 시작) → conversation.html(대화) → teaching.html(가르치는 중)
// 세 개의 "정적" 페이지를 하드코딩된 말풍선과 함께 오가는 구조였다.
// 지금은 이 페이지 하나에서, 실제로 보낸 메시지에 맞춰 말풍선을 그때그때 그리고
// 백엔드(/ask-haku)를 호출해 하쿠의 대답을 실시간으로 붙인다.
// 대화는 store.js 를 통해 DB(sessions)에 저장한다.
// ─────────────────────────────────────────────

import * as store from "./store.js";
import { SLOW_NOTICE_MS, askHaku, generateQuiz } from "./api.js";
import { chatEnergyShortage, refreshEnergy, showEnergy } from "./energy.js";
import { applyAnswerLevel, getLevel, getNickname, getSurvey, lowerLevel } from "./user.js";
import { NICKNAME_PAGE, getCurrentUser } from "./auth.js";

const phoneEl = document.querySelector(".phone");
const dragHint = document.getElementById("drag-hint");
const dragHintText = document.getElementById("drag-hint-text");
const topicHeader = document.getElementById("topic-header");
const topicNameEl = document.getElementById("topic-name");
const stage = document.getElementById("stage");
const stageBubble = document.getElementById("stage-bubble");
const stageFeedback = document.getElementById("stage-feedback");
const messageList = document.getElementById("message-list");
const alertBanner = document.getElementById("alert-banner");
const quickActions = document.getElementById("quick-actions");
const composerForm = document.getElementById("composer");
const composerInput = document.getElementById("composer-input");
const sendBtn = document.getElementById("send-btn");
const easierBtn = document.getElementById("easier-btn");
const dontKnowBtn = document.getElementById("dontknow-btn");
const quizBtn = document.getElementById("quiz-btn");

// 설문을 아직 안 한 사람이 가는 화면.
const SURVEY_PAGE = "./survey.html";

let activeSession = null;
// 메시지를 보내고 하쿠의 대답을 기다리는 중인지. 이동안 보내기 버튼은 [멈추기] 버튼이 된다.
let isSending = false;
// 지금 진행 중인 전송의 AbortController. [멈추기]를 누르면 abort() 해서 하쿠에게 보낸 요청을 취소한다.
let sendController = null;

// 캐릭터 화면("character", 기본값) ↔ 전체 대화 목록("list"). 대화 중에만 "list"로 바뀔 수 있고,
// 손잡이(#drag-hint)를 드래그/탭하면 바뀐다. 메시지를 보내면 항상 "character"로 돌아온다.
let view = "character";

// [더 쉽게] / [모르겠어] 버튼이 보내는 말. 사용자가 직접 한 설명이 아니므로 설명 횟수에서 뺀다.
const EASIER_MESSAGE = "방금 질문을 더 쉽게 다시 물어봐줄래?";
// 하쿠의 대답이 SLOW_NOTICE_MS(15초) 넘게 오지 않을 때 위쪽 알림 칸에 띄우는 안내. 대답이 오면 지운다.
const SLOW_REPLY_MESSAGE = "하쿠가 생각이 조금 길어지고 있어요. 조금만 더 기다려 주세요.";
// [퀴즈 풀기] 를 눌렀는데 문제를 만드는 데 SLOW_NOTICE_MS 넘게 걸릴 때 버튼에 보여주는 글.
const SLOW_QUIZ_BUTTON_TEXT = "조금만 더 기다려 주세요...";
const DONT_KNOW_MESSAGE = "음... 모르겠어. 힌트를 줄 수 있어?";

// [멈추기] 를 누른 뒤 남은 에너지를 다시 읽기까지 기다리는 시간. 하쿠의 대답은 보통 1~3초면 끝난다.
const STOPPED_ENERGY_REFRESH_MS = 5000;

// 직접 설명을 이만큼 해야 [퀴즈 풀기] 를 누를 수 있다. (기획서 예상 문제점 ③: 설명이 거의 없으면 낼 문제가 없다)
const MIN_EXPLANATIONS_FOR_QUIZ = 3;

/** 세션에서 사용자가 직접 한 설명의 수. 버튼으로 보낸 말과 학습과 상관없는 말은 세지 않는다. */
function countExplanations(session) {
  const messages = session?.messages ?? [];
  return messages.filter(
    (m, i) =>
      m.role === "user" && m.text !== EASIER_MESSAGE && m.text !== DONT_KNOW_MESSAGE && !store.isOffTopicAt(messages, i),
  ).length;
}

/** 설명 횟수에 맞춰 [퀴즈 풀기] 를 켜고 끈다. 모자라면 버튼에 "퀴즈 풀기 1/3" 처럼 진행 정도를 보여준다. */
function updateQuizBtn() {
  const count = countExplanations(activeSession);
  const ready = count >= MIN_EXPLANATIONS_FOR_QUIZ;
  quizBtn.disabled = !ready;
  quizBtn.textContent = ready ? "퀴즈 풀기" : `퀴즈 풀기 ${count}/${MIN_EXPLANATIONS_FOR_QUIZ}`;
  quizBtn.title = ready ? "" : `하쿠에게 ${MIN_EXPLANATIONS_FOR_QUIZ}번 이상 설명하면 퀴즈를 풀 수 있어요.`;
}

// 하쿠가 부르는 이름. DB(users.nickname)에서 불러오고, 하쿠에게 질문할 때 같이 보낸다.
let nickname = null;
// 내 수준 1~5 (users.level_current). 하쿠에게 질문할 때 같이 보내서, 높을수록 하쿠가 더 어렵게 묻게 한다.
// 설명의 수준을 판단하거나 "더 쉽게" 를 누르면 바뀌므로 그때마다 새 값으로 바꿔 둔다. 못 불러왔으면 null (수준 없이 대화).
let level = null;
// 내가 전에 다룬 개념 이름들. 하쿠에게 질문할 때 같이 보내서, 같은 개념이면 같은 이름으로 받는다. (knownConcepts)
// 막혔던 개념(gap_records)은 처음에 불러오고, 대화에서 새로 받은 개념은 그때그때 더한다.
let savedConcepts = [];

function escapeHtml(text) {
  const div = document.createElement("div");
  div.textContent = text;
  return div.innerHTML;
}

function bubbleRowUser(text) {
  return `
    <div class="bubble-row bubble-row--user">
      <div class="bubble bubble--user">${escapeHtml(text)}</div>
    </div>`;
}

function bubbleRowSensei(text) {
  return `
    <div class="bubble-row">
      <img class="avatar" src="../../public/mascot.png" alt="" />
      <div class="bubble bubble--sensei">${escapeHtml(text)}</div>
    </div>`;
}

function systemAlert(text) {
  return `
    <div class="system">
      <p class="system__title">시스템 알림</p>
      <p class="system__text">${escapeHtml(text)}</p>
    </div>`;
}

/** 정오 판별에서 틀렸을 때의 알림 박스. 하쿠 말풍선, 보통 시스템 알림(보라)과 구분되게 빨간색이다. */
function wrongAlert(text) {
  return `
    <div class="system system--wrong" aria-label="정오 판별">
      <p class="system__title">시스템 알림</p>
      <p class="system__text">${escapeHtml(text)}</p>
    </div>`;
}

/**
 * 저장된 메시지 하나를 화면에 그린다.
 *   user   → 사용자 말풍선
 *   system → 정오 판별 알림 (어디가 틀렸는지 짚는 빨간 박스)
 *            kind 가 OFF_TOPIC 이면 학습과 상관없는 말에 대한 경고 (보통 시스템 알림 박스)
 *            kind 가 HINT 이면 [모르겠어] 에 대한 힌트 (보통 시스템 알림 박스)
 *   check  → 예전 방식의 정오 판별 알림 ("틀렸어요." 만 저장된 대화). system 과 똑같이 그린다.
 *   sensei → 하쿠 말풍선
 */
function renderMessage(m) {
  if (m.role === "user") return bubbleRowUser(m.text);
  if (m.kind === store.OFF_TOPIC || m.kind === store.HINT) return systemAlert(m.text);
  if (m.role === "system" || m.role === "check") return wrongAlert(m.text);
  return bubbleRowSensei(m.text);
}

/**
 * 저장 실패 등 시스템 알림을 띄운다. 캐릭터 화면/대화 목록 어느 쪽을 보고 있어도(심지어 세션이
 * 아직 없어도) 입력창 바로 위 고정된 자리(#alert-banner)에 뜬다 — 화면을 강제로 바꾸지 않는다.
 */
function showAlert(text) {
  alertBanner.hidden = false;
  alertBanner.innerHTML = systemAlert(text);
}

function hideAlert() {
  alertBanner.hidden = true;
  alertBanner.innerHTML = "";
}

/** 지금 보는 세션을 주소(?session=)에 남긴다. 새로고침하거나 퀴즈에서 돌아와도 같은 세션이 열린다. */
function showSessionInUrl(id) {
  window.history.replaceState(null, "", `?session=${encodeURIComponent(id)}`);
}

/**
 * 캐릭터 화면(#stage)에 보여줄 말풍선 하나를 정한다.
 * 목록(#message-list)과 달리 캐릭터 화면은 항상 "지금 하쿠가 하고 있는 말" 한 줄만 보여준다.
 *   - 대화 전: 이번 접속의 인사말 (greetingText. 고르기 전이면 "안녕!")
 *   - 그 밖: 가장 최근 하쿠의 말. 그 턴에 정오 판별에서 틀렸으면(system / 예전 check) 말풍선 위에 빨간 알림도 띄운다.
 *     학습과 상관없는 말을 했으면(kind OFF_TOPIC) 보라색 경고를 띄우고, 말풍선은 그 전 하쿠의 말을 그대로 둔다.
 *   - 마지막이 사용자 말(하쿠 답을 기다리는 중이거나 [멈추기]로 취소함): 그 직전 하쿠 말을 그대로 유지해서 보여준다
 *     (답이 오면 render()가 다시 불려서 새 말로 바뀐다)
 */
function renderStage(messages) {
  // 앞의 하쿠 말이 아직 한 글자씩 찍히는 중이면 먼저 멈춘다.
  // 안 멈추면 새로 넣은 문장 뒤에 앞 문장의 남은 글자가 계속 붙는다. (예: '…알려줄래?럼 아')
  stopTyping();
  // 처음에는 숨겨 둔 말풍선(chat.html)을 이때 켠다. (불러오기 전에 "안녕!" 이 잠깐 보였다가 바뀌지 않게)
  stageBubble.hidden = false;
  stageBubble.classList.remove("is-typing");
  stageBubble.removeAttribute("aria-label");
  stageFeedback.hidden = true;
  stageFeedback.innerHTML = "";

  if (messages.length === 0) {
    stageBubble.className = "chat-greeting";
    stageBubble.textContent = greetingText ?? "안녕!";
    return;
  }

  // 마지막 사용자 말 앞뒤로 끊어서, 가장 최근 턴의 하쿠 쪽 메시지(알림 + 하쿠 말)만 모은다.
  const waiting = messages[messages.length - 1].role === "user";
  let i = messages.length - 1;
  while (i >= 0 && messages[i].role === "user") i -= 1;
  const turn = [];
  while (i >= 0 && messages[i].role !== "user") {
    turn.unshift(messages[i]);
    i -= 1;
  }

  const feedback = turn.find((m) => m.role === "system" || m.role === "check");
  const offTopic = feedback?.kind === store.OFF_TOPIC;
  // 힌트는 틀렸다는 뜻이 아니므로 빨간 박스가 아니라 보통 시스템 알림으로 보여준다.
  const isHint = feedback?.kind === store.HINT;
  if (feedback && !waiting) {
    stageFeedback.innerHTML = offTopic || isHint ? systemAlert(feedback.text) : wrongAlert(feedback.text);
    stageFeedback.hidden = false;
  }

  // 학습과 상관없는 말에는 하쿠가 대답하지 않으므로, 그 전에 하쿠가 한 말을 그대로 보여준다.
  const hakuText = (offTopic ? messages : turn).findLast((m) => m.role === "sensei")?.text;
  if (!hakuText) {
    // 아직 하쿠가 한 마디도 안 한 상태(첫 메시지를 보내자마자 [멈추기] 등) — 인사말로 둔다.
    // (대답을 기다리는 중이면 바로 뒤에 showStageTyping() 이 "..." 로 바꾼다)
    stageBubble.className = "chat-greeting";
    stageBubble.textContent = greetingText ?? "안녕!";
    return;
  }
  stageBubble.className = "chat-greeting chat-greeting--talk";
  stageBubble.textContent = hakuText;
}

/** 현재 세션 상태(activeSession)와 화면 모드(view)에 맞춰 화면 전체를 다시 그린다. */
function render() {
  const messages = activeSession?.messages ?? [];
  const hasMessages = messages.length > 0;

  // 대화가 없으면(세션 자체가 없으면) 목록을 볼 수 없다 — 항상 캐릭터 화면으로.
  if (!hasMessages) view = "character";

  const showList = hasMessages && view === "list";

  // 전체 대화 목록을 보고 있을 때만 연한 배경으로, 캐릭터와 대화하는 중(기본 화면)에는 흰 배경을 유지한다.
  phoneEl.classList.toggle("phone--tinted", showList);

  dragHint.hidden = !hasMessages;
  if (dragHintText) {
    dragHintText.textContent =
      view === "list" ? "아래로 내려서 하쿠에게 돌아가기" : "위로 올려서 전체 대화 보기";
  }
  // 손잡이 자리: 하쿠 화면에서는 하쿠 바로 아래(#stage 맨 끝, 아래에서 위로 끌어올리는 느낌),
  // 목록에서는 목록 맨 위(끌어올린 목록의 윗변을 잡고 내리는 느낌).
  dragHint.classList.toggle("drag-hint--list", showList);
  // (이미 그 자리면 옮기지 않는다 — 옮기면 화살표 애니메이션이 메시지마다 다시 돈다)
  if (showList && dragHint.nextElementSibling !== messageList) messageList.before(dragHint);
  if (!showList && stage.lastElementChild !== dragHint) stage.append(dragHint);
  // 대화 중 하쿠 화면은 화면 전체가 "위로 쓸어 올리기" 영역이다 (아래 stage 의 pointer 이벤트).
  stage.classList.toggle("stage--swipeable", hasMessages);

  topicHeader.hidden = !hasMessages;
  stage.hidden = showList;
  messageList.hidden = !showList;
  quickActions.hidden = !hasMessages;
  updateQuizBtn();

  renderStage(messages);

  if (!hasMessages) return;

  topicNameEl.textContent = activeSession.topic || "학습 중";
  if (showList) {
    messageList.innerHTML =
      `<p class="day-divider">오늘</p>` +
      messages.map(renderMessage).join("");
    messageList.scrollTop = messageList.scrollHeight;
  }
}

/** view를 바꾸고 다시 그린다. 대화가 없으면(세션이 없으면) "list"로 못 간다 (render()가 되돌린다). */
function setView(next) {
  if (view === next) return;
  view = next;
  render();
}

// ─────────────────────────────────────────────
// 손잡이(#drag-hint) 드래그/탭으로 캐릭터 화면 ↔ 전체 대화 목록을 전환한다.
// 위로 드래그 = 목록 보기, 아래로 드래그 = 캐릭터 화면으로 돌아가기.
// 많이 움직이지 않고 눌렀다 뗀 정도(탭)는 지금 화면의 반대쪽으로 그냥 토글한다
// (마우스로 드래그하기 번거로운 데스크톱에서도 쓸 수 있게).
// ─────────────────────────────────────────────
const DRAG_THRESHOLD = 32; // 이만큼(px) 움직여야 "드래그"로 친다
const TAP_THRESHOLD = 8; // 이보다 적게 움직이면 "탭"으로 친다

let dragStartY = null;

dragHint.addEventListener("pointerdown", (e) => {
  dragStartY = e.clientY;
  // 손잡이는 세로 50px 정도라서, 조금만 길게 드래그해도 손가락/마우스가
  // 손잡이 영역 밖으로 빠져나간다. pointer capture를 걸어두면 이후
  // pointermove/pointerup이 실제 위치와 무관하게 이 요소로 계속 전달된다.
  dragHint.setPointerCapture?.(e.pointerId);
});

dragHint.addEventListener("pointerup", (e) => {
  if (dragStartY === null) return;
  const delta = e.clientY - dragStartY;
  dragStartY = null;
  dragHint.releasePointerCapture?.(e.pointerId);

  if (Math.abs(delta) < TAP_THRESHOLD) {
    setView(view === "list" ? "character" : "list");
  } else if (delta < -DRAG_THRESHOLD) {
    setView("list");
  } else if (delta > DRAG_THRESHOLD) {
    setView("character");
  }
});

dragHint.addEventListener("pointercancel", () => {
  dragStartY = null;
});

// 키보드로도 쓸 수 있게: 손잡이에 포커스를 두고 Enter/Space = 탭과 같다.
dragHint.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  e.preventDefault();
  setView(view === "list" ? "character" : "list");
});

// 손잡이를 정확히 잡지 않아도 되게, 대화 중에는 하쿠 화면(#stage) 아무 데서나 위로 쓸어 올리면 목록이 열린다.
// 여기서는 탭은 무시한다 (말풍선이나 하쿠를 그냥 눌렀다고 화면이 바뀌면 안 되니까).
let stageSwipeStartY = null;

stage.addEventListener("pointerdown", (e) => {
  if (!stage.classList.contains("stage--swipeable")) return;
  // 손잡이는 #stage 안에 있지만 자기 이벤트(탭 토글 포함)를 따로 처리한다.
  // 여기서 pointer capture 를 또 걸면 손잡이의 pointerup 이 #stage 로 가버려서 탭이 안 먹는다.
  if (dragHint.contains(e.target)) return;
  stageSwipeStartY = e.clientY;
  stage.setPointerCapture?.(e.pointerId);
});

stage.addEventListener("pointerup", (e) => {
  if (stageSwipeStartY === null) return;
  const delta = e.clientY - stageSwipeStartY;
  stageSwipeStartY = null;
  stage.releasePointerCapture?.(e.pointerId);
  if (delta < -DRAG_THRESHOLD) setView("list");
});

stage.addEventListener("pointercancel", () => {
  stageSwipeStartY = null;
});

/**
 * 하쿠의 대답을 기다리는 중인지 표시한다. 입력창은 막지 않아서(다음 말을 미리 써 둘 수 있게)
 * 보내기 버튼만 [멈추기] 모양으로 바꾼다. 기다리는 동안 Enter 로는 보내지지 않는다 (sendMessage 가 무시).
 */
function setSending(sending) {
  isSending = sending;
  sendBtn.classList.toggle("is-stop", sending);
  sendBtn.setAttribute("aria-label", sending ? "대답 멈추기" : "보내기");
}

/** [멈추기]: 진행 중인 전송을 취소한다. 화면 정리는 sendMessage 가 취소를 알아채고 한다. */
function stopSending() {
  sendController?.abort();
}

// 기다리는 중에 보내기 버튼(= 멈추기)을 누르면 보내지 않고 멈춘다.
sendBtn.addEventListener("click", (e) => {
  if (!isSending) return;
  e.preventDefault();
  stopSending();
});

// ─────────────────────────────────────────────
// 타이핑 효과: 하쿠의 대사를 한 글자씩 찍어 보여준다.
// render() 가 말풍선을 통째로 다시 그린 "직후"에 호출해서,
// 마지막 하쿠 말풍선의 글자만 지웠다가 하나씩 되채운다.
// (store 에는 이미 전체 문장이 들어있으므로 내용이 사라질 걱정은 없다)
// ─────────────────────────────────────────────

// 한 글자가 찍히는 간격(ms). 키우면 느려진다.
// 15 = 빠름,  28 = 지금,  50 = 느긋함
const TYPING_SPEED = 28;

let typingTimer = null;

/** 한 글자씩 찍고 있던 타이핑을 멈춘다. 말풍선을 새로 그리기 전에 부른다. (renderStage, showStageTyping) */
function stopTyping() {
  clearInterval(typingTimer);
  typingTimer = null;
}

/** 글자를 하나씩 el 에 채워 넣는다. el.textContent 에 이미 들어있는 완성된 문장을 대상으로 한다. */
function typeElementText(el, onTick) {
  if (!el) return;

  // 한글은 한 글자가 한 칸이지만 이모지는 두 칸을 차지한다.
  // Array.from 을 쓰면 이모지도 깨지지 않고 한 글자로 센다.
  const chars = Array.from(el.textContent);

  el.textContent = "";
  el.classList.add("is-typing");

  // 이전 타이핑이 돌고 있었다면 멈춘다 (연속 전송 대비).
  clearInterval(typingTimer);

  let i = 0;
  typingTimer = setInterval(() => {
    el.textContent += chars[i];
    i += 1;
    onTick?.();

    if (i >= chars.length) {
      clearInterval(typingTimer);
      el.classList.remove("is-typing");
    }
  }, TYPING_SPEED);
}

/** 전체 대화 목록에서 마지막 하쿠 말풍선을 타이핑 효과로 보여준다. (view === "list" 일 때) */
function typeLastSenseiBubbleInList() {
  const bubbles = messageList.querySelectorAll(".bubble--sensei");
  typeElementText(bubbles[bubbles.length - 1], () => {
    // 글자가 늘어나 말풍선이 길어지므로 따라 내려간다.
    // 단, 맨 아래를 보고 있을 때만. 위로 올려 이전 대화를 보는 중이면 끌어내리지 않는다.
    const nearBottom = messageList.scrollHeight - messageList.scrollTop - messageList.clientHeight < 40;
    if (nearBottom) messageList.scrollTop = messageList.scrollHeight;
  });
}

/** 캐릭터 화면(#stage-bubble)의 말을 타이핑 효과로 보여준다. (기본 화면, view === "character" 일 때) */
function typeStageBubble() {
  typeElementText(stageBubble);
}

/** 하쿠의 대답을 기다리는 동안 캐릭터 화면에 "..." 점 세 개를 보여준다. */
function showStageTyping() {
  stopTyping();
  stageBubble.classList.remove("is-typing");
  stageBubble.className = "chat-greeting typing-dots";
  stageBubble.setAttribute("aria-label", "하쿠가 생각하는 중");
  stageBubble.innerHTML = "<span></span><span></span><span></span>";
}

/**
 * 메시지를 보낸다.
 * skipLevel: 버튼이 보내는 정해진 말("더 쉽게", "모르겠어")처럼 사용자의 설명이 아니면 true. 수준 판단을 하지 않는다.
 */
async function sendMessage(rawText, { skipLevel = false } = {}) {
  const text = rawText.trim();
  if (!text || isSending) return;

  // 메시지를 보내면 항상 캐릭터 화면으로 돌아온다 — 대화 목록을 보고 있었더라도,
  // 지금 막 주고받는 말은 캐릭터와 실시간으로 대화하는 느낌으로 보여주기 위해서다.
  view = "character";
  hideAlert();

  const controller = new AbortController();
  sendController = controller;
  setSending(true);
  composerInput.value = "";

  // 이번 전송이 끝났다. (대답을 받았거나, 실패했거나, 멈췄거나)
  const finish = () => {
    if (sendController === controller) sendController = null;
    setSending(false);
    composerInput.focus();
  };

  // 이번에 보낸 사용자 말과 그 말이 들어간 세션. [멈추기] 를 누르면 이 말을 대화에서 뺀다. (아래 stopIfAborted)
  let sentMessage = null;
  let sentSession = null;

  // 보낸 말을 "안 보낸 것" 으로 되돌리고 끝낸다. ([멈추기] 를 눌렀을 때, 에너지가 모자랄 때)
  //   예전에는 멈춘 말이 대화에 남아서 설명 횟수에 들어가고, 다음 말을 보내면 하쿠가 멈춘 말에 대답했다.
  //   그래서 멈춘 말은 대화와 DB 에서 빼고, 직접 쓴 말이면 입력칸에 되돌려 놓는다. (버튼으로 보낸 말은 되돌리지 않는다)
  //   캐릭터 화면의 "..." 는 원래 모습(직전 하쿠의 말)으로 되돌린다.
  const undoSend = () => {
    if (!sentMessage || sentSession?.messages.at(-1) !== sentMessage) {
      render();
      finish();
      return;
    }
    sentSession.messages.pop();
    // 첫 말이었으면 그 말로 지은 주제 이름도 지운다. (다음에 보내는 첫 말로 다시 짓는다)
    if (sentSession.messages.length === 0) sentSession.topic = null;
    const typedByUser = text !== EASIER_MESSAGE && text !== DONT_KNOW_MESSAGE;
    if (typedByUser && !composerInput.value.trim()) composerInput.value = text;
    render();
    // 저장이 끝난 뒤에 다음 말을 보낼 수 있게 한다. (바로 보내면 두 저장의 순서가 뒤바뀌어 새 말이 지워질 수 있다)
    store
      .saveSession(sentSession)
      .catch((err) => console.warn("멈춘 말을 대화에서 빼지 못했어요:", err))
      .finally(finish);
  };

  // [멈추기]로 취소됐으면 되돌린다. 늦게 오는 대답은 받지 않는다 (요청 자체를 취소했다).
  const stopIfAborted = () => {
    if (!controller.signal.aborted) return false;
    undoSend();
    // 이미 백엔드로 간 말은 하쿠가 끝까지 대답을 만들므로 에너지도 빠진다. 그 무렵에 다시 읽어서 숫자를 맞춘다.
    setTimeout(refreshEnergy, STOPPED_ENERGY_REFRESH_MS);
    return true;
  };

  // 저장에 실패하면 보낸 말을 입력칸에 되돌려 놓고 멈춘다. (그 사이 새로 써 둔 글이 있으면 덮어쓰지 않는다)
  const stopWithAlert = (message) => {
    if (!composerInput.value.trim()) composerInput.value = text;
    showAlert(message);
    finish();
  };

  // 에너지가 없으면 대화에 남기지 않고 바로 알려준다.
  const shortage = await chatEnergyShortage();
  if (shortage) {
    stopWithAlert(shortage);
    return;
  }

  // 첫 메시지면 이때 DB 에 세션을 만든다.
  if (!activeSession) {
    try {
      activeSession = await store.createSession();
    } catch (err) {
      stopWithAlert(`대화를 시작하지 못했어요. 다시 보내주세요. (${err.message})`);
      return;
    }
    showSessionInUrl(activeSession.id);
  }
  if (stopIfAborted()) return;

  // 하쿠의 대답을 기다리는 사이에 "새 주제" 를 눌러도, 대답은 원래 세션에 붙도록 붙잡아 둔다.
  const session = activeSession;

  // 하쿠에게는 "이번 메시지 이전까지"의 대화만 history로 넘긴다. (학습과 상관없는 말과 그 경고는 뺀다)
  const historyBeforeThisTurn = store.messagesForAI(session.messages);

  try {
    await store.addMessage(session, "user", text);
  } catch (err) {
    session.messages.pop();
    stopWithAlert(`메시지를 저장하지 못했어요. 다시 보내주세요. (${err.message})`);
    return;
  }
  sentMessage = session.messages.at(-1);
  sentSession = session;
  render();
  if (stopIfAborted()) return;

  // 방금 한 설명이 어느 수준인지도 판단받는다. 하쿠의 대답과 따로 돌고, 기다리지 않는다.
  showStageTyping();

  // 15초가 지나도 대답이 없으면 "조금만 더 기다려 주세요" 를 띄운다. 대답이 오면(또는 멈추면) 지운다.
  const slowTimer = setTimeout(() => showAlert(SLOW_REPLY_MESSAGE), SLOW_NOTICE_MS);
  const result = await askHaku(text, historyBeforeThisTurn, nickname, {
    signal: controller.signal,
    level,
    easier: text === EASIER_MESSAGE,
    hint: text === DONT_KNOW_MESSAGE,
    concepts: knownConcepts(session),
  });
  clearTimeout(slowTimer);
  if (alertBanner.textContent.includes(SLOW_REPLY_MESSAGE)) hideAlert();
  if (stopIfAborted()) return;

  // 다른 탭에서 에너지를 다 쓴 경우 등. 하쿠가 대답하지 않았으므로 보낸 말도 되돌린다.
  if (result.no_energy) {
    undoSend();
    showAlert(result.error);
    refreshEnergy();
    return;
  }
  showEnergy(result.energy);

  // 응답을 받자마자 일단 캐릭터 화면을 "..." 가 아닌 평소 모습으로 되돌려 둔다.
  // (성공하면 바로 아래에서 새 말로 다시 그린다. 실패해도 "..." 가 그대로 남지 않는다)
  render();

  if (result.ok && result.off_topic) {
    // 학습과 상관없는 말이면 하쿠는 대답하지 않고 경고만 남긴다. (설명 횟수에도 안 들어간다)
    session.messages.push({ role: "system", kind: store.OFF_TOPIC, text: result.warning, ts: Date.now() });
    if (session === activeSession) render();
    store
      .saveSession(session)
      .catch((err) => showAlert(`방금 대화를 저장하지 못했어요. 다음 메시지를 보낼 때 같이 저장돼요. (${err.message})`));
  } else if (result.ok) {
    // 이 설명이 다룬 개념 이름을 사용자 말에 붙여 둔다. (아래 addMessage 가 대화 전체를 저장할 때 같이 저장된다)
    // [더 쉽게] 를 누르면 가장 최근 개념을 취약 개념으로 기록한다. (lastConcept)
    const userMessage = session.messages.findLast((m) => m.role === "user");
    if (result.concept && userMessage) userMessage.concept = result.concept;

    // 이 설명의 수준(레벨 1~5)도 같이 왔다. 기록하고 내 수준을 움직인다. (버튼으로 보낸 말은 하지 않는다)
    if (!skipLevel) recordAnswerLevel(session, text, result);

    // 정오 판별에서 틀렸으면, 하쿠의 대답 앞에 "시스템 알림" 을 끼워 넣는다. (사용자 말 → 알림 → 하쿠 순서)
    // 아래 addMessage 가 대화 전체를 저장하므로 여기서는 붙이기만 한다.
    // 하쿠에게 보내는 대화 기록에서는 백엔드가 이 알림을 뺀다. (하쿠는 판정을 모른다)
    const isWrong = result.is_correct === false;
    if (isWrong) {
      session.messages.push({ role: "system", text: result.feedback, ts: Date.now() });
    }
    // [모르겠어] 에 대한 힌트가 왔으면 하쿠의 대답 앞에 "시스템 알림" 으로 끼워 넣는다. (사용자 말 → 힌트 → 하쿠)
    if (result.hint) {
      session.messages.push({ role: "system", kind: store.HINT, text: `힌트: ${result.hint}`, ts: Date.now() });
    }

    let saveError = null;
    try {
      await store.addMessage(session, "sensei", result.question);
    } catch (err) {
      saveError = err;
    }

    if (session === activeSession) {
      render();
      if (view === "list") typeLastSenseiBubbleInList();
      else typeStageBubble();
      if (saveError) {
        showAlert(`방금 대답을 저장하지 못했어요. 다음 메시지를 보낼 때 같이 저장돼요. (${saveError.message})`);
      }
    }

    // 정오 판별에서 틀렸으면 DB 에도 따로 기록해 둔다. (system_corrections, gap_records)
    if (isWrong) {
      recordWrongAnswer(session, text, result.feedback, result.concept);
    }

    // [퀴즈 풀기] 가 열렸으면 첫 문제를 화면 뒤에서 미리 만들어 둔다. (아래 "퀴즈 미리 만들기" 참고)
    if (!saveError) prefetchQuiz(session);
  } else {
    showAlert(result.error || "답변을 가져오지 못했어요. 다시 시도해주세요.");
  }

  finish();
}

/**
 * 정오 판별에서 틀렸을 때: 틀린 설명과 피드백(system_corrections),
 * 모르는 개념(gap_records)을 기록한다. 실패해도 대화는 계속한다.
 * 개념 이름은 정오 판별이 알려준 개념(예: "아미노산")이다. 받지 못했으면 세션 주제를 쓴다.
 */
function recordWrongAnswer(session, text, feedback, concept) {
  store
    .addCorrection(session.id, text, feedback)
    .catch((err) => console.warn("틀린 설명을 저장하지 못했어요:", err));

  // 개념 이름을 못 받았으면(질문, 인사 등) 기록하지 않는다. 세션 주제를 대신 넣으면 대화 제목이 개념처럼 쌓인다.
  if (concept) {
    rememberConcept(concept);
    store
      .recordGap(concept, "wrong")
      .catch((err) => console.warn("모르는 개념을 저장하지 못했어요:", err));
  }
}

/** 세션에서 가장 최근에 설명한 개념 이름. 하나도 없으면 빈 문자열 (기록하지 않는다). */
function lastConcept(session) {
  return session?.messages?.findLast((m) => m.role === "user" && m.concept)?.concept || "";
}

/** 막혔던 개념 목록에 이름을 더한다. (같은 개념이 이미 있으면 그대로) */
function rememberConcept(name) {
  if (!name || savedConcepts.some((c) => store.conceptKey(c) === store.conceptKey(name))) return;
  savedConcepts = [name, ...savedConcepts].slice(0, store.KNOWN_CONCEPTS_LIMIT);
}

/**
 * 하쿠에게 보낼 "전에 다룬 개념 이름". 이 대화에서 받은 개념(최근 것부터)과 막혔던 개념을 합친다.
 * 같은 개념(띄어쓰기·대소문자만 다름)은 한 번만. 최대 store.KNOWN_CONCEPTS_LIMIT 개.
 */
function knownConcepts(session) {
  const fromSession = (session?.messages ?? [])
    .filter((m) => m.role === "user" && m.concept)
    .map((m) => m.concept)
    .reverse();
  const seen = new Set();
  const names = [];
  for (const name of [...fromSession, ...savedConcepts]) {
    const key = store.conceptKey(name);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    names.push(name);
    if (names.length >= store.KNOWN_CONCEPTS_LIMIT) break;
  }
  return names;
}

/**
 * 방금 한 설명의 수준(레벨 1~5)을 answer_levels 에 기록하고, 내 수준(users.level_score / level_current)을 그쪽으로 조금 움직인다.
 * 수준은 백엔드(/ask-haku)가 정오 판별과 같은 Gemini 호출에서 판단해서 하쿠의 대답과 같이 보내 준다.
 *   (예전에는 /judge-level 을 따로 불러서 메시지 하나에 Gemini 를 한 번 더 썼다)
 * 질문, "모르겠어", 한 단어로 답하는 질문의 답("무슨 색이야?" → "초록색")은 is_explanation 이 false 라서 기록하지 않는다.
 * 실패해도 대화는 계속한다. (화면에는 영향 없음)
 */
function recordAnswerLevel(session, text, result) {
  if (!result.is_explanation || !result.level) return;
  store
    .addAnswerLevel(session.id, text, result.level, result.level_reason || "")
    .then(async () => {
      // 바뀐 수준은 다음 질문부터 하쿠에게 보낸다.
      level = await applyAnswerLevel(result.level);
    })
    .catch((err) => console.warn("설명의 수준을 기록하지 못했어요:", err));
}

composerForm.addEventListener("submit", (e) => {
  e.preventDefault();
  sendMessage(composerInput.value);
});

/** 대화할 에너지가 없으면 알림을 띄우고 true. (버튼이 보낼 말을 보내기 전에 본다) */
async function blockedByEnergy() {
  const shortage = await chatEnergyShortage();
  if (shortage) showAlert(shortage);
  return Boolean(shortage);
}

easierBtn.addEventListener("click", async () => {
  // 에너지가 없으면 보내지 못하므로, 개념 기록과 수준 낮추기도 하지 않는다. (확인하는 사이에 보내기 시작했을 수 있어 두 번 본다)
  if (isSending || (await blockedByEnergy()) || isSending) return;
  // "더 쉽게" 를 눌렀다 = 방금 다루던 개념을 어려워한다. 가장 최근에 설명한 개념을 모르는 개념에 기록한다.
  const concept = lastConcept(activeSession);
  if (concept) {
    rememberConcept(concept);
    store
      .recordGap(concept, "easy")
      .catch((err) => console.warn("모르는 개념을 저장하지 못했어요:", err));
  }
  // 내 수준 점수(users.level_score)도 반 단계 내린다. (user.js 의 EASIER_STEP) 저장을 기다리지 않고 바로 하쿠에게 보낸다.
  // 바로 보내는 이 한 번은 확실히 쉬운 질문이 오게 한 단계 낮춰 보내고, 저장이 끝나면 DB 값으로 맞춘다.
  if (level) level = Math.max(1, level - 1);
  lowerLevel()
    .then((next) => {
      level = next;
    })
    .catch((err) => console.warn("수준을 낮추지 못했어요:", err));
  sendMessage(EASIER_MESSAGE, { skipLevel: true });
});
dontKnowBtn.addEventListener("click", async () => {
  if (isSending || (await blockedByEnergy()) || isSending) return;
  // "모르겠어" 를 눌렀다 = 방금 다루던 개념에서 막혔다. [더 쉽게] 와 똑같이 모르는 개념에 기록한다. (프로필의 "막힘 N번")
  const concept = lastConcept(activeSession);
  if (concept) {
    rememberConcept(concept);
    store
      .recordGap(concept, "easy")
      .catch((err) => console.warn("모르는 개념을 저장하지 못했어요:", err));
  }
  sendMessage(DONT_KNOW_MESSAGE, { skipLevel: true });
});

// ─────────────────────────────────────────────
// 퀴즈 미리 만들기
//   [퀴즈 풀기] 가 열리면(설명 MIN_EXPLANATIONS_FOR_QUIZ 번 이상) 그 대화에 아직 문제가 하나도 없을 때,
//   하쿠의 대답 직후 화면 뒤에서 첫 문제를 만들어 DB 에 저장해 둔다. (대화마다 한 번만)
//   그러면 [퀴즈 풀기] 를 눌렀을 때 시험지가 기다림 없이 바로 뜬다.
//   만들 때는 에너지를 빼지 않는다. [퀴즈 풀기] 를 눌러 시험지 화면에서 열 때 뺀다. (quiz.js 의 openUnpaidItems)
//   저장하는 방식(addQuizItems 의 messageCount)은 quiz.js 와 같아서, 그 뒤로 대화가 더 이어졌으면
//   시험지 화면이 미리 만든 문제를 바로 보여주고, 최소 문제 수(quiz.js 의 MIN_QUIZ_ITEMS)까지 이어서 만든다.
// ─────────────────────────────────────────────

// 세션 id → 미리 만드는 중인 작업(Promise)
const quizPrefetching = new Map();
// 이미 문제가 있거나 미리 만들어 둔 세션 id (다시 만들지 않는다)
const quizPrefetched = new Set();
// [퀴즈 풀기] 를 눌렀는데 아직 만드는 중이면 이만큼까지 기다렸다가 넘어간다. (그 뒤는 시험지 화면이 이어서 만든다)
const PREFETCH_WAIT_MS = 30000;

function prefetchQuiz(session) {
  if (!session?.id || quizPrefetched.has(session.id) || quizPrefetching.has(session.id)) return;
  if (countExplanations(session) < MIN_EXPLANATIONS_FOR_QUIZ) return;

  const job = (async () => {
    // 이미 문제가 있으면 시험지 화면이 알아서 이어 만든다.
    if ((await store.getQuiz(session.id)).items.length > 0) return true;

    const history = store.messagesForAI(session.messages);
    const myLevel = await getLevel().catch(() => null);
    const result = await generateQuiz(history, [], myLevel);
    if (!result.ok || !result.items?.length) return false;

    // 그사이 시험지 화면에서 문제가 생겼으면 저장하지 않는다. (같은 문제가 두 번 생기지 않게)
    if ((await store.getQuiz(session.id)).items.length > 0) return true;
    await store.addQuizItems(session.id, result.items, history.length);
    return true;
  })()
    .then((done) => {
      // 실패했으면 표시하지 않아서 다음 대답 때 다시 시도한다.
      if (done) quizPrefetched.add(session.id);
    })
    .catch((err) => console.warn("퀴즈를 미리 만들지 못했어요:", err))
    .finally(() => quizPrefetching.delete(session.id));

  quizPrefetching.set(session.id, job);
}

quizBtn.addEventListener("click", async () => {
  if (!activeSession || countExplanations(activeSession) < MIN_EXPLANATIONS_FOR_QUIZ) return;
  const session = activeSession;

  // 미리 만드는 중이면 끝날 때까지(최대 PREFETCH_WAIT_MS) 기다렸다가 넘어간다.
  // 바로 넘어가면 페이지가 바뀌면서 요청이 끊기고, 시험지 화면이 처음부터 다시 만들게 된다.
  const pending = quizPrefetching.get(session.id);
  if (pending) {
    quizBtn.disabled = true;
    quizBtn.textContent = "문제 준비 중...";
    // 15초가 넘으면 버튼 글을 "조금만 더 기다려 주세요..." 로 바꾼다.
    const slowTimer = setTimeout(() => (quizBtn.textContent = SLOW_QUIZ_BUTTON_TEXT), SLOW_NOTICE_MS);
    await Promise.race([pending, new Promise((resolve) => setTimeout(resolve, PREFETCH_WAIT_MS))]);
    clearTimeout(slowTimer);
  }

  // 퀴즈 화면이 어느 세션으로 문제를 낼지 알 수 있게 세션 id 를 같이 넘긴다.
  const params = new URLSearchParams({ session: session.id });
  if (session.topic) params.set("topic", session.topic);
  window.location.href = `./quiz.html?${params}`;
});

// 시험지에서 뒤로 가기로 돌아오면 브라우저가 이 페이지를 그대로 되살린다.
// 그때 버튼이 "문제 준비 중..." 으로 잠겨 있지 않게 다시 그린다.
window.addEventListener("pageshow", (e) => {
  if (!e.persisted) return;
  updateQuizBtn();
  refreshEnergy();
});

// ─────────────────────────────────────────────
// 닉네임: 아직 정하지 않았으면 이름 정하기 화면(nickname.html)에서 먼저 정하고 온다.
// 하쿠에게 질문할 때 같이 보내서 하쿠가 그 이름으로 부르게 한다 (app.py 의 ask_haku).
// 대화 전 인사말은 닉네임 없이 아래 "하쿠의 인사말" 에서 고른다.
// ─────────────────────────────────────────────

/** 닉네임을 불러온다. 아직 없으면 이름 정하기 화면으로 보내고 true 를 돌려준다. */
async function loadNickname() {
  try {
    nickname = await getNickname();
  } catch (err) {
    // 못 불러와도 채팅은 할 수 있어야 하므로, 닉네임 없이 그냥 진행한다.
    console.warn("닉네임을 불러오지 못했어요:", err);
    return false;
  }

  if (!nickname) {
    window.location.replace(NICKNAME_PAGE);
    return true;
  }
  return false;
}

/**
 * 설문을 했는지 확인한다. 아직이면 설문 화면으로 보내고 true 를 돌려준다.
 * 확인하지 못해도 채팅은 할 수 있게 그냥 진행한다.
 */
async function checkSurvey() {
  let survey;
  try {
    survey = await getSurvey();
  } catch (err) {
    console.warn("설문을 불러오지 못했어요:", err);
    return false;
  }
  if (survey === null) {
    window.location.replace(SURVEY_PAGE);
    return true;
  }
  return false;
}

/**
 * 어떤 세션을 열지 정한다.
 *   ?session=<id>  학습 기록에서 눌렀거나, 보던 세션에서 새로고침한 경우 → 그 세션
 *   ?new           "새 주제" 를 누른 경우 → 빈 화면 (첫 메시지를 보낼 때 세션을 만든다)
 *   아무것도 없음   하단 탭으로 들어온 경우 → 가장 최근에 대화한 세션
 */
async function loadSession() {
  const params = new URLSearchParams(window.location.search);
  if (params.has("new")) return;

  try {
    const requestedId = params.get("session");
    activeSession = requestedId ? await store.getSession(requestedId) : await store.getLatestSession();
  } catch (err) {
    showAlert(`대화를 불러오지 못했어요. 새로고침해 주세요. (${err.message})`);
    return;
  }

  if (activeSession) showSessionInUrl(activeSession.id);
  render();
}

// 퀴즈 화면이 "낼 문제가 없다" 며 돌려보낼 때 주소에 붙이는 값 (quiz.js) 과 그때 띄울 알림.
const QUIZ_NOTICES = {
  "need-more": "아직 문제를 만들 수 없어요. 조금만 더 하쿠와 대화해 주세요.",
};

async function init() {
  // 주소의 ?notice= 는 세션을 불러오면서 주소가 바뀌기 전에 먼저 읽어 둔다.
  const quizNotice = QUIZ_NOTICES[new URLSearchParams(window.location.search).get("notice")];
  // "새 대화"(?new)로 왔을 때만 하쿠 화면을 바로 그린다.
  // 그 밖에는 이어서 볼 대화가 있을 수 있으므로, 불러온 뒤(loadSession)에 그린다.
  // (먼저 그리면 학습 기록에서 세션을 눌렀을 때 하쿠의 인사 "안녕!" 이 잠깐 보였다가 최근 하쿠의 말로 바뀐다)
  if (new URLSearchParams(window.location.search).has("new")) render();

  // 내 수준은 기다리지 않고 따로 불러온다. (못 불러와도 수준 없이 대화할 수 있다)
  getLevel()
    .then((value) => {
      level = value;
    })
    .catch((err) => console.warn("수준을 불러오지 못했어요:", err));
  // 에너지도 기다리지 않고 불러온다.
  refreshEnergy();
  // 막혔던 개념 이름도 기다리지 않고 불러온다. (못 불러오면 이 대화의 개념만 보낸다)
  store
    .getConceptNames()
    .then((names) => {
      savedConcepts = names;
    })
    .catch((err) => console.warn("개념 이름을 불러오지 못했어요:", err));

  // 불러오는 동안 입력을 막는다.
  composerInput.disabled = true;
  sendBtn.disabled = true;
  try {
    // 닉네임이 없으면 이름 정하기 화면으로 넘어가므로 세션은 불러오지 않는다.
    const leaving = (await loadNickname()) || (await checkSurvey());
    if (!leaving) {
      greetingText = await chooseVisitGreeting();
      await loadSession();
    }
  } finally {
    composerInput.disabled = false;
    sendBtn.disabled = false;
    composerInput.focus();
  }
  // "새 대화"(?new)로 왔으면 인사말을 고르기 전에 그렸으므로, 고른 인사말로 바꾼다.
  showGreeting();

  // 알림은 저장하지 않는다. loadSession() 이 주소를 ?session= 만 남기고 바꾸므로 새로고침하면 다시 뜨지 않는다.
  if (quizNotice) showAlert(quizNotice);
  else if (nickname) showWelcome();
}

// ─────────────────────────────────────────────
// 하쿠의 인사말: 앱을 켤 때 하나를 골라, 환영 화면과 대화 전 하쿠 화면의 말풍선에 같이 보여준다.
//   처음 만남(이 기기에서 이 계정으로 처음 접속) → FIRST_GREETING
//   그 뒤로 접속할 때                          → RETURN_GREETINGS 중 하나 (랜덤)
// "처음 만남" 은 이 브라우저(localStorage)에 계정별로 기억한다. 저장소가 막혀 있으면 다시 온 사람으로 본다.
// ─────────────────────────────────────────────
const FIRST_GREETING = "안녕! 나는 하쿠라고 해. 앞으로 잘 부탁해!";
const RETURN_GREETINGS = [
  "또 왔네! 보고 싶었어. 오늘은 뭘 알려줄거야?",
  "기다렸어!! 오늘도 열심히 배워볼게!",
  // "벌써"와 "기대된다!" 사이는 줄바꿈 없는 공백( )으로 묶어서, 둘이 갈라지지 않고 같이 다음 줄로 넘어가게 한다.
  "오늘은 또 어떤 새로운 걸 알려줄거야? 벌써 기대된다!",
  "하이! 오늘은 또 어떤 새로운 걸 배워볼까? 준비 완료!",
];
const MET_KEY_PREFIX = "sensei.met.";

// 이번 접속에서 보여주는 인사말. 고르기 전(null)이면 하쿠 화면은 기본 인사("안녕!")를 보여준다.
let greetingText = null;

function pickReturnGreeting() {
  return RETURN_GREETINGS[Math.floor(Math.random() * RETURN_GREETINGS.length)];
}

/** 이번 접속의 인사말을 고른다. 이 계정으로 처음 왔으면 자기소개, 아니면 다시 온 사람용 인사 중 하나. */
async function chooseVisitGreeting() {
  try {
    const user = await getCurrentUser();
    const key = MET_KEY_PREFIX + (user?.id ?? "");
    if (user && !localStorage.getItem(key)) {
      localStorage.setItem(key, "1");
      return FIRST_GREETING;
    }
  } catch {
    // 확인하지 못하면 다시 온 사람으로 본다. (자기소개를 또 하는 것보다 자연스럽다)
  }
  return pickReturnGreeting();
}

/** 아직 대화가 없으면 하쿠 화면의 말풍선을 이번 인사말로 다시 그린다. */
function showGreeting() {
  if (!activeSession?.messages?.length) renderStage([]);
}

// ─────────────────────────────────────────────
// 환영 화면: 로그인한 사람이 앱을 켰을 때, 채팅 화면 위에 하쿠가 크게 나와서 위의 인사말로 반겨 준다.
// 화면을 누르거나 [시작하기] 를 누르면(또는 몇 초 지나면) 사라진다.
// "앱을 켰다" = 이 탭(설치한 앱이면 앱 창)에서 처음 열었다. 다른 화면에 갔다 와도 다시 나오지 않는다.
// 대화 기록에는 저장하지 않는다.
// ─────────────────────────────────────────────
const WELCOMED_KEY = "sensei.welcomed";
// 아무것도 누르지 않아도 이만큼 지나면 사라진다. (ms)
const WELCOME_AUTO_CLOSE = 4000;

function showWelcome() {
  try {
    if (sessionStorage.getItem(WELCOMED_KEY)) return;
    sessionStorage.setItem(WELCOMED_KEY, "1");
  } catch {
    // 저장소가 막혀 있으면(시크릿 모드 등) 화면을 열 때마다 반겨도 괜찮다.
  }

  const text = greetingText ?? pickReturnGreeting();
  phoneEl.insertAdjacentHTML(
    "beforeend",
    `
    <div class="welcome" id="welcome" role="dialog" aria-label="환영 인사">
      <span class="cloud cloud--1"></span>
      <span class="cloud cloud--2"></span>
      <span class="cloud cloud--3"></span>
      <div class="welcome__bubble bubble bubble--sensei bubble--greeting">${escapeHtml(text)}</div>
      <div class="welcome__mascot blob-stage">
        <img src="../../public/mascot.png" alt="하쿠" />
      </div>
      <p class="welcome__sub">오늘 배운 걸 하쿠에게 가르쳐 줘!</p>
      <button type="button" class="pill pill--primary welcome__start">시작하기</button>
    </div>`,
  );

  const el = document.getElementById("welcome");
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    clearTimeout(timer);
    el.classList.add("is-leaving");
    // 사라지는 애니메이션이 끝나면 지운다. (애니메이션을 끈 기기는 바로)
    setTimeout(() => el.remove(), 300);
    composerInput.focus();
  };
  const timer = setTimeout(close, WELCOME_AUTO_CLOSE);
  el.addEventListener("click", close);
  el.querySelector(".welcome__start").focus();
}

document.addEventListener("DOMContentLoaded", init);
