// ─────────────────────────────────────────────
// 백엔드(Flask) 통신 전용 모듈.
// 모든 페이지가 이 한 곳을 통해서만 서버와 이야기한다.
// ─────────────────────────────────────────────

import * as config from "./config.js";
import { supabase } from "./supabase.js";
import { OFFLINE_MESSAGE } from "./offline.js";

// 인터넷은 되는데 백엔드에 닿지 못했을 때(서버가 꺼져 있음, CORS 등)의 안내. (networkErrorMessage)
const SERVER_UNREACHABLE_MESSAGE = "하쿠 서버에 연결하지 못했어요. 잠시 후 다시 시도해 주세요.";

// 백엔드 서버 주소. config.js 의 API_BASE_URL 을 쓴다.
//   개발: serve_frontend.py 가 .env 의 API_BASE_URL 로 만든다. (없으면 아래 기본값)
//   배포: Vercel 환경변수 API_BASE_URL 로 build_config.mjs 가 만든다. (예: https://sensei-api.up.railway.app)
// (import * as 로 읽는 이유: 예전 config.js 에 이 값이 없어도 오류 없이 기본값을 쓰게)
export const API_BASE = (config.API_BASE_URL || "http://127.0.0.1:5000").replace(/\/+$/, "");

// 사용자가 이만큼(15초) 넘게 기다리면 화면에 "조금만 더 기다려 주세요" 안내를 띄운다. (chat.js, quiz.js)
// 백엔드도 이 안에 끝나도록 느린 모델 대신 다음 모델을 같이 부른다. (app.py 의 HEDGE_AFTER_SECONDS)
export const SLOW_NOTICE_MS = 15000;

/**
 * 백엔드 요청에 붙일 헤더. 로그인 토큰을 Authorization 에 넣는다.
 * 백엔드는 이 토큰으로 로그인한 사용자인지 확인한다. (backend/security.py)
 * supabase-js 가 토큰이 만료되기 전에 알아서 새로 받아 두므로 getSession() 값을 그대로 쓰면 된다.
 */
async function authHeaders() {
  const headers = { "Content-Type": "application/json" };
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

/**
 * 하쿠에게 방금 한 설명을 보내고 꼬리질문을 받아온다.
 *
 * @param {string} message - 사용자가 방금 입력한 문장.
 * @param {{role: "user"|"sensei"|"system", text: string}[]} history - 지금까지의 대화 기록 (이번 message는 제외).
 * @param {string|null} nickname - 하쿠가 사용자를 부를 이름. 없으면 이름 없이 대화한다.
 * @param {{signal?: AbortSignal, level?: number|null, easier?: boolean, hint?: boolean, concepts?: string[]}} options
 *   signal: 채팅 화면의 [멈추기] 버튼이 요청을 취소할 때 쓰는 AbortController 의 signal.
 *   level: 사용자 수준 1~5 (users.level_current). 높을수록 하쿠가 더 어렵게 묻는다. 없으면 수준 없이 평소처럼.
 *   easier: [더 쉽게] 버튼으로 보낸 말이면 true. 백엔드가 이번 한 번은 수준 규칙보다 "쉽게 묻기" 를 먼저 따르게 한다.
 *   hint: [모르겠어] 버튼으로 보낸 말이면 true. 백엔드가 힌트도 같이 만든다.
 *   concepts: 사용자가 전에 다룬 개념 이름들. 같은 개념이면 이 이름 그대로 concept 으로 돌려받는다. (이름이 제각각 쌓이지 않게)
 * @returns {Promise<{ok: true, question: string, is_correct: boolean, feedback?: string,
 *                    is_explanation?: boolean, level?: number, level_reason?: string,
 *                    energy?: object} | {ok: false, error: string, aborted?: true, no_energy?: true}>}
 *   is_correct 가 false 면 feedback 이 정오 판별 알림이다. (하쿠의 말이 아니라 "시스템 알림" 박스에 띄운다)
 *   is_explanation / level / level_reason 은 이 설명의 수준(1~5)이다. 정오 판별과 같은 호출에서 같이 판단한다.
 *     is_explanation 이 false(질문, "모르겠어", 한 단어 답, 버튼으로 보낸 말)면 level 은 쓰지 않는다.
 *   energy 는 이번 대화로 1개를 쓰고 남은 에너지다. (energy.js 의 showEnergy) 에너지를 쓰지 않으면 없다.
 *   멈추기로 취소됐으면 aborted: true 다. (오류가 아니므로 알림을 띄우지 않는다)
 *   에너지가 모자라면 no_energy: true 다. (하쿠를 부르지 않았고 에너지도 그대로다)
 */
export async function askHaku(
  message,
  history = [],
  nickname = null,
  { signal, level = null, easier = false, hint = false, concepts = [] } = {},
) {
  try {
    const res = await fetch(`${API_BASE}/ask-haku`, {
      method: "POST",
      headers: await authHeaders(),
      body: JSON.stringify({ message, history, nickname, level, easier, hint, concepts }),
      signal,
    });

    // 서버가 500이어도 JSON 바디를 내려주므로 먼저 파싱을 시도한다.
    let data;
    try {
      data = await res.json();
    } catch {
      throw new Error(`서버 응답을 읽을 수 없어요 (HTTP ${res.status})`);
    }

    // 에너지가 모자라서 하쿠를 부르지 않았다. (backend/energy.py)
    if (data.no_energy) return { ok: false, error: data.error, no_energy: true };
    if (!res.ok || !data.ok) {
      throw new Error(data.error || `요청이 실패했어요 (HTTP ${res.status})`);
    }

    return data;
  } catch (err) {
    // 멈추기 버튼으로 취소한 경우. (응답을 읽는 도중에 취소돼도 여기로 온다)
    if (signal?.aborted) return { ok: false, error: "취소됐어요.", aborted: true };
    // fetch 자체가 실패하는 경우(서버가 꺼져 있음, CORS, 네트워크 등)도 여기로 온다.
    return { ok: false, error: networkErrorMessage(err) };
  }
}

// ─────────────────────────────────────────────
// (추가) 정오 판별 / 시험지 생성
// askHaku 와 같은 방식: 실패해도 throw 하지 않고 {ok:false, error} 로 돌려준다.
// ─────────────────────────────────────────────

/**
 * 요청이 실패했을 때 사용자에게 보여 줄 말.
 *   인터넷이 끊겼으면      OFFLINE_MESSAGE ("인터넷 연결이 끊겼어요…")
 *   서버에 닿지 못했으면    "서버에 연결하지 못했어요…" (서버가 꺼져 있음, CORS 등. 브라우저는 "Failed to fetch" 라고만 준다)
 *   그 밖에는             서버가 보낸 오류 문구 그대로
 */
function networkErrorMessage(err) {
  if (!navigator.onLine) return OFFLINE_MESSAGE;
  if (err instanceof TypeError) return SERVER_UNREACHABLE_MESSAGE;
  return err instanceof Error ? err.message : String(err);
}

async function postJson(path, body) {
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: await authHeaders(),
      body: JSON.stringify(body),
    });

    let data;
    try {
      data = await res.json();
    } catch {
      throw new Error(`서버 응답을 읽을 수 없어요 (HTTP ${res.status})`);
    }

    if (!res.ok || !data.ok) {
      throw new Error(data.error || `요청이 실패했어요 (HTTP ${res.status})`);
    }

    return data;
  } catch (err) {
    return { ok: false, error: networkErrorMessage(err) };
  }
}

/**
 * 방금 한 설명이 맞는지 판별만 받아온다.
 * (채팅에서는 /ask-haku 가 알아서 먼저 판별하므로 따로 부를 필요는 없다)
 *
 * @returns {Promise<{ok: true, is_correct: boolean, feedback: string} | {ok: false, error: string}>}
 */
export function checkSystem(message, history = []) {
  return postJson("/check-system", { message, history });
}

/**
 * 지금까지의 대화로 시험지 문제를 하나 만든다.
 * 문제 유형은 정해서 보내지 않는다. 백엔드의 Gemini 가 대화 내용을 보고
 * "blank"(빈칸 주관식, 직접 입력) / "choice"(객관식, 보기 4개) 중 더 맞는 쪽을 골라서 만든다.
 *
 * @param {{role: "user"|"sensei"|"system", text: string}[]} history - 대화 전체.
 * @param {string[]} previous - 이미 낸 문제의 지문들. 보내면 이것과 겹치지 않는 새 문제를 만든다.
 * @param {number|null} level - 사용자 수준 1~5 (users.level_current). 높을수록 더 어려운 문제를 낸다. 없으면 수준 없이 평소처럼.
 * @param {string|null} focus - 이 개념을 묻는 문제로 만들어 달라는 개념 이름. (프로필의 "다시 볼 개념" 에서 들어왔을 때) 없으면 대화 전체에서.
 * @returns {Promise<{ok: true, items: {type: "blank"|"choice", question: string, answers: string[], choices?: string[]}[], notice?: string} | {ok: false, error: string}>}
 *   items 는 보통 1개이고, 대화에 문제로 낼 내용이 없으면 빈 목록이다.
 *   notice 는 백엔드가 마지막 수단 모델로 만들었을 때 화면에 띄울 안내 문구다.
 */
export function generateQuiz(history = [], previous = [], level = null, focus = null) {
  return postJson("/generate-quiz", { history, previous, level, focus });
}

/**
 * 방금 한 설명이 어느 학교급 학생이 할 만한 설명인지 판단받는다.
 * 채팅은 이제 askHaku 의 응답(is_explanation, level)으로 받으므로 이 함수를 쓰지 않는다. 따로 시험해 볼 때만 쓴다.
 * 레벨: 1 초등 저학년 / 2 초등 고학년 / 3 중학생 / 4 고등학생 / 5 대학생 이상
 *
 * @param {string} message - 사용자가 방금 한 말.
 * @param {string} question - 그 바로 전에 하쿠가 한 말. 무엇에 대한 대답인지 알려준다. 없으면 빈 문자열.
 * @returns {Promise<{ok: true, is_explanation: boolean, level: number, reason: string} | {ok: false, error: string}>}
 *   is_explanation 이 false(질문, "모르겠어", "무슨 색이야?" 에 "초록색" 같은 한 단어 답)면 level 은 쓰지 않는다.
 */
export function judgeLevel(message, question = "") {
  return postJson("/judge-level", { message, question });
}

/**
 * 빈칸 주관식 답을 채점한다. 표기만 다른 답("S" 와 "황")도 정답으로 본다.
 * (객관식과, 글자가 정답과 똑같은 답은 quiz.js 가 직접 채점하므로 보내지 않아도 된다)
 *
 * @param {{question: string, answers: string[], user_answer: string}[]} items
 * @returns {Promise<{ok: true, results: boolean[]} | {ok: false, error: string}>}  results 는 items 와 같은 순서.
 */
export function gradeQuiz(items) {
  return postJson("/grade-quiz", { items });
}
