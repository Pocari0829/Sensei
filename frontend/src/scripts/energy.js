// ─────────────────────────────────────────────
// 에너지: 대화 한 번에 1개, 문제 한 개에 3개를 쓰고, 새로 만든 문제를 모두 맞히면 3개를 돌려받는다. 20분에 1개씩 채워진다.
// 규칙의 숫자와 계산은 모두 DB 안에 있다. (supabase/2026-12-14_energy.sql) 화면은 DB 가 알려준 값을 보여주기만 한다.
//
//   대화       백엔드(/ask-haku)가 하쿠의 대답을 보낼 때 빼고, 남은 에너지를 같이 보내 준다. (chat.js)
//   문제       시험지 화면에서 문제를 열 때 뺀다. (openQuizItem, quiz.js)
//              채팅에서 미리 만들어 둔 문제는 [퀴즈 풀기] 를 눌러 시험지를 열 때 빠진다.
//   모두 정답   채점 결과를 저장할 때 DB 가 돌려준다. 새 문제 중 하나라도 틀리면 돌려받지 못한다. (store.js 의 saveQuizGrades)
//
// SQL 을 아직 실행하지 않았으면(함수 없음 오류 PGRST202) 에너지를 보여주지 않고, 예전처럼 제한 없이 동작한다.
// ─────────────────────────────────────────────

import { supabase } from "./supabase.js";

const NO_FUNCTION = "PGRST202";
const UNAVAILABLE_MESSAGE = "에너지를 확인하지 못했어요. 잠시 후 다시 시도해 주세요.";

// 마지막으로 받은 에너지 {energy, max, refill_seconds, next_in, chat_cost, quiz_cost}. 아직 모르거나 에너지를 쓰지 않으면 null.
let current = null;
let refillTimer = null;

/** 받은 에너지를 기억하고 상단 바의 배지(#energy-badge)에 보여준다. 다음 1개가 채워질 때 한 번 더 읽는다. */
export function showEnergy(status) {
  if (!status) return;
  current = status;

  clearTimeout(refillTimer);
  if (status.next_in) refillTimer = setTimeout(refreshEnergy, (status.next_in + 1) * 1000);

  const badge = document.getElementById("energy-badge");
  if (!badge) return;
  badge.querySelector(".energy-badge__count").textContent = status.energy;
  badge.classList.toggle("energy-badge--low", status.energy < status.quiz_cost);
  badge.setAttribute("aria-label", `에너지 ${status.energy}개`);
  badge.title = `${Math.round(status.refill_seconds / 60)}분에 1개씩, ${status.max}개까지 채워져요.`;
  badge.hidden = false;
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
