// ─────────────────────────────────────────────
// 인터넷이 끊겼을 때 안내 (팀 논의 D13)
//
// 하쿠(백엔드)와 기록(Supabase)이 모두 인터넷 너머에 있어서, 인터넷이 끊기면 화면만 뜨고
// 로그인·대화·퀴즈는 동작하지 않는다. 그때 이유를 모른 채 실패하지 않게 화면 위쪽에 안내를 띄운다.
//   끊기면      "인터넷 연결이 끊겼어요" 안내를 띄운다. (다시 연결될 때까지 남아 있다)
//   다시 연결되면 안내를 지운다.
// 모든 페이지가 불러오는 pwa.js 가 이 파일을 불러온다. (페이지마다 따로 넣지 않아도 된다)
// 모양은 시스템 알림(.system)과 같고, 자리만 화면 맨 위에 고정한다. (.offline-banner)
// 요청이 실패했을 때 오류 문구도 api.js 가 같은 말로 바꿔 준다. (OFFLINE_MESSAGE)
// ─────────────────────────────────────────────

export const OFFLINE_MESSAGE = "인터넷 연결이 끊겼어요. 연결된 뒤 다시 시도해 주세요.";

let banner = null;

function showOfflineBanner() {
  if (banner) return;
  banner = document.createElement("div");
  banner.className = "offline-banner";
  banner.setAttribute("role", "status");
  banner.innerHTML = `
    <div class="system">
      <p class="system__title">시스템 알림</p>
      <p class="system__text">${OFFLINE_MESSAGE}</p>
    </div>`;
  document.body.append(banner);
}

function hideOfflineBanner() {
  banner?.remove();
  banner = null;
}

function update() {
  if (navigator.onLine) hideOfflineBanner();
  else showOfflineBanner();
}

window.addEventListener("offline", update);
window.addEventListener("online", update);
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", update);
else update();
