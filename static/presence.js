// 告訴本機伺服器「這個分頁還開著」；所有分頁關閉後伺服器會自動結束。
(() => {
  const id = (crypto.randomUUID?.() || `${Date.now()}-${Math.random()}`).slice(0, 64);
  const beat = () => fetch('/api/presence', { method: 'POST', body: id, keepalive: true }).catch(() => {});
  beat();
  setInterval(beat, 20000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) beat(); });
  // 重新整理或切換頁面時也會觸發，伺服器會等新頁面報到後才判斷是否關閉。
  window.addEventListener('pagehide', () => navigator.sendBeacon('/api/presence/leave', id));
  // 從瀏覽器的上一頁快取還原時重新報到。
  window.addEventListener('pageshow', event => { if (event.persisted) beat(); });
})();
