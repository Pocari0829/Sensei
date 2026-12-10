// 화면 안 시스템 알림 (학습 기록 · 프로필 화면)
//
// 저장 실패 같은 안내를 window.alert 팝업 대신 화면 위쪽 알림 배너로 보여준다.
// 팝업은 화면을 막고 다른 화면의 알림과 모양도 달라서 바꿨다.
// 모양은 채팅 화면의 알림 배너(#alert-banner, chat.js 의 showAlert)와 똑같은 마크업·CSS 를 쓴다. (새 스타일 없음)
//
// 쓰는 법: 페이지에 <div id="alert-banner" class="alert-banner" hidden></div> 를 두고
//          showNotice("닉네임을 저장하지 못했어요.") 를 부른다.

// 알림이 저절로 사라지기까지의 시간(ms). 사용자가 읽을 시간은 주되, 화면에 계속 남지 않게.
const AUTO_HIDE_MS = 6000;

let hideTimer = null;

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** 알림 배너에 text 를 띄운다. 배너가 없는 페이지면 콘솔에만 남긴다. */
export function showNotice(text) {
  const banner = document.getElementById("alert-banner");
  if (!banner) {
    console.warn(text);
    return;
  }
  banner.innerHTML = `
    <div class="system" role="alert">
      <p class="system__title">시스템 알림</p>
      <p class="system__text">${escapeHtml(text)}</p>
    </div>`;
  banner.hidden = false;

  clearTimeout(hideTimer);
  hideTimer = setTimeout(hideNotice, AUTO_HIDE_MS);
}

/** 알림 배너를 닫는다. */
export function hideNotice() {
  const banner = document.getElementById("alert-banner");
  if (!banner) return;
  banner.hidden = true;
  banner.innerHTML = "";
}
