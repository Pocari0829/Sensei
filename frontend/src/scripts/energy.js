// ─────────────────────────────────────────────
// 에너지: 대화 한 번에 1개, 문제 한 개에 3개를 쓰고, 새로 만든 문제를 모두 맞히면 3개를 돌려받는다. 20분에 1개씩 채워진다.
// 규칙의 숫자와 계산은 모두 DB 안에 있다. (supabase/2026-12-14_energy.sql) 화면은 DB 가 알려준 값을 보여주기만 한다.
//
//   대화       백엔드(/ask-haku)가 하쿠의 대답을 보낼 때 빼고, 남은 에너지를 같이 보내 준다. (chat.js)
//   문제       시험지 화면에서 문제를 열 때 뺀다. (openQuizItem, quiz.js)
//              채팅에서 미리 만들어 둔 문제는 [퀴즈 풀기] 를 눌러 시험지를 열 때 빠진다.
//   모두 정답   채점 결과를 저장할 때 DB 가 돌려준다. 새 문제 중 하나라도 틀리면 돌려받지 못한다. (store.js 의 saveQuizGrades)
//
// 상단 바의 배지(#energy-badge)를 누르면 에너지 창이 열린다. 가득 찰 때까지 남은 시간과
// 다음 1개까지 남은 시간(1초마다 줄어듦)을 보여준다. (openSheet) 창은 처음 열 때 이 파일이 만든다.
//
// SQL 을 아직 실행하지 않았으면(함수 없음 오류 PGRST202) 에너지를 보여주지 않고, 예전처럼 제한 없이 동작한다.
// ─────────────────────────────────────────────

import { supabase } from "./supabase.js";

const NO_FUNCTION = "PGRST202";
const UNAVAILABLE_MESSAGE = "에너지를 확인하지 못했어요. 잠시 후 다시 시도해 주세요.";

// 마지막으로 받은 에너지 {energy, max, refill_seconds, next_in, chat_cost, quiz_cost}. 아직 모르거나 에너지를 쓰지 않으면 null.
let current = null;
// current 를 받은 시각(ms). 남은 시간은 받은 next_in 에서 그 뒤로 지난 시간을 빼서 계산한다.
let receivedAt = 0;
let refillTimer = null;

/** 받은 에너지를 기억하고 상단 바의 배지(#energy-badge)에 보여준다. 다음 1개가 채워질 때 한 번 더 읽는다. */
export function showEnergy(status) {
  if (!status) return;
  current = status;
  receivedAt = Date.now();

  clearTimeout(refillTimer);
  if (status.next_in) refillTimer = setTimeout(refreshEnergy, (status.next_in + 1) * 1000);

  const badge = document.getElementById("energy-badge");
  if (badge) {
    badge.querySelector(".energy-badge__count").textContent = status.energy;
    badge.classList.toggle("energy-badge--low", status.energy < status.quiz_cost);
    badge.setAttribute("aria-label", `에너지 ${status.energy}개. 남은 시간 보기`);
    badge.hidden = false;
    if (!badge.dataset.bound) {
      badge.dataset.bound = "1";
      badge.addEventListener("click", openSheet);
    }
  }
  if (sheet?.open) renderSheet();
}

/** 지금 에너지를 DB 에서 다시 읽어 보여준다. 읽지 못하면 화면은 그대로 둔다. */
export async function refreshEnergy() {
  const before = current;
  const { data, error } = await supabase.rpc("my_energy");
  if (error) {
    if (error.code !== NO_FUNCTION) console.warn("에너지를 불러오지 못했어요:", error);
    return;
  }
  // 읽는 사이에 에너지를 써서 새 값을 받았으면, 늦게 온 이 값은 예전 값일 수 있으므로 버린다.
  if (current === before) showEnergy(data);
}

/** 에너지가 모자랄 때의 안내. 백엔드(energy.py 의 _shortage)와 같은 문구. */
function shortageMessage(status, cost, action) {
  const wait = status.next_in ? ` 약 ${Math.max(1, Math.round(status.next_in / 60))}분 뒤에 1개가 채워져요.` : "";
  return `에너지가 부족해요. ${action} 에너지 ${cost}개가 필요한데 지금 ${status.energy}개 있어요.${wait}`;
}

/**
 * 대화할 에너지가 모자라면 안내 문구를, 충분하면 빈 문자열을 돌려준다.
 * 모자라 보이면 그사이 채워졌을 수 있으므로 DB 에서 한 번 더 확인한다.
 * (에너지를 아직 모르면 막지 않는다. 백엔드가 한 번 더 확인한다)
 */
export async function chatEnergyShortage() {
  if (current && current.energy < current.chat_cost) await refreshEnergy();
  return current && current.energy < current.chat_cost ? shortageMessage(current, current.chat_cost, "대화하려면") : "";
}

/**
 * 문제 하나의 에너지를 내고 연다. 이미 낸 문제면 다시 빠지지 않는다.
 * @returns {Promise<{ok: true} | {ok: false, error: string}>}  에너지가 모자라면 error 에 안내 문구.
 */
export async function openQuizItem(itemId) {
  const { data, error } = await supabase.rpc("open_quiz_item", { p_item_id: itemId });
  if (error) {
    if (error.code === NO_FUNCTION) return { ok: true };
    console.warn("문제를 열지 못했어요:", error);
    return { ok: false, error: UNAVAILABLE_MESSAGE };
  }
  showEnergy(data);
  return data.ok ? { ok: true } : { ok: false, error: shortageMessage(data, data.quiz_cost, "문제를 열려면") };
}

// ─────────────────────────────────────────────
// 에너지 창: 배지를 누르면 화면 아래에서 올라온다. 바깥을 누르거나 Esc, [닫기] 로 닫는다.
// ─────────────────────────────────────────────

const BOLT_ICON = `<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M13 2 4 14h6l-1 8 9-12h-6z" /></svg>`;

let sheet = null;
let tickTimer = null;

/** 다음 1개가 채워질 때까지 남은 초. 가득 차 있으면 0. */
function secondsToNext() {
  if (!current?.next_in) return 0;
  return Math.max(0, current.next_in - (Date.now() - receivedAt) / 1000);
}

/** 가득 찰 때까지 남은 초. 다음 1개까지 남은 시간 + 나머지 개수만큼의 충전 시간. */
function secondsToFull() {
  if (!current?.next_in) return 0;
  return secondsToNext() + Math.max(0, current.max - current.energy - 1) * current.refill_seconds;
}

/** "4시간 58분", "12분" 처럼. 분은 올림해서, 남은 시간이 조금이라도 있으면 "1분" 으로 보인다. */
function formatDuration(seconds) {
  const minutes = Math.max(1, Math.ceil(seconds / 60));
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours === 0) return `${rest}분`;
  return rest === 0 ? `${hours}시간` : `${hours}시간 ${rest}분`;
}

/** "12:05" 처럼 분:초. */
function formatClock(seconds) {
  const total = Math.ceil(seconds);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function buildSheet() {
  sheet = document.createElement("dialog");
  sheet.className = "energy-sheet";
  sheet.id = "energy-sheet";
  sheet.setAttribute("aria-labelledby", "energy-sheet-title");
  sheet.innerHTML = `
    <div class="energy-sheet__body">
      <div class="energy-sheet__head">
        <h2 class="energy-sheet__title" id="energy-sheet-title">에너지</h2>
        <button type="button" class="energy-sheet__close" aria-label="닫기">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6 6 18" /></svg>
        </button>
      </div>
      <div class="energy-sheet__status">
        <span class="energy-sheet__state"></span>
        <span class="energy-sheet__full">${BOLT_ICON}<span class="energy-sheet__full-time"></span></span>
      </div>
      <div class="energy-meter" role="progressbar" aria-valuemin="0" aria-label="남은 에너지">
        <div class="energy-meter__fill"></div>
        <span class="energy-meter__text"></span>
      </div>
      <p class="energy-sheet__next"></p>
    </div>`;
  document.body.append(sheet);

  sheet.querySelector(".energy-sheet__close").addEventListener("click", () => sheet.close());
  // 창 바깥(어두운 배경)을 누르면 닫는다. 창 안을 누르면 대상이 창 안의 요소라서 닫히지 않는다.
  sheet.addEventListener("click", (e) => {
    if (e.target === sheet) sheet.close();
  });
  sheet.addEventListener("close", () => clearInterval(tickTimer));
}

/** 창의 내용을 지금 에너지와 남은 시간으로 다시 그린다. 열려 있는 동안 1초마다 부른다. */
function renderSheet() {
  if (!sheet || !current) return;
  const { energy, max } = current;
  const full = !current.next_in;

  sheet.querySelector(".energy-sheet__state").textContent = full ? "가득 찼어요" : "충전 중";
  sheet.querySelector(".energy-sheet__full").hidden = full;
  sheet.querySelector(".energy-sheet__full-time").textContent = full ? "" : formatDuration(secondsToFull());
  sheet.querySelector(".energy-sheet__full").setAttribute("aria-label", full ? "" : `가득 찰 때까지 ${formatDuration(secondsToFull())}`);

  const meter = sheet.querySelector(".energy-meter");
  meter.setAttribute("aria-valuemax", String(max));
  meter.setAttribute("aria-valuenow", String(energy));
  meter.classList.toggle("energy-meter--low", energy < current.quiz_cost);
  sheet.querySelector(".energy-meter__fill").style.width = `${Math.min(100, (energy / max) * 100)}%`;
  sheet.querySelector(".energy-meter__text").textContent = `${energy} / ${max}`;

  const minutes = Math.round(current.refill_seconds / 60);
  sheet.querySelector(".energy-sheet__next").innerHTML = full
    ? `에너지를 쓰면 ${minutes}분마다 1개씩 다시 채워져요.`
    : `다음 1개까지 <strong>${formatClock(secondsToNext())}</strong> · ${minutes}분마다 1개씩, ${max}개까지`;
}

/** 에너지 창을 연다. 열려 있는 동안 남은 시간이 1초마다 줄어든다. */
function openSheet() {
  if (!current) return;
  if (!sheet) buildSheet();
  renderSheet();
  sheet.showModal();
  clearInterval(tickTimer);
  tickTimer = setInterval(renderSheet, 1000);
}
