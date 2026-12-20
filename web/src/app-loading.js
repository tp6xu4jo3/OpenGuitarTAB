const SHOW_DELAY_MS = 180;
const HIDE_GRACE_MS = 120;

export function installDriveLoadingScreen(dataSource) {
  const screen = document.getElementById('driveLoadingScreen');
  const label = document.getElementById('driveLoadingLabel');
  if (!screen || !label || typeof dataSource?.setDriveActivityListener !== 'function') return;
  let showTimer = null, hideTimer = null;
  let active = false;
  const hide = () => {
    hideTimer = null;
    screen.hidden = true;
    screen.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('drive-loading-active');
  };
  dataSource.setDriveActivityListener(state => {
    active = Boolean(state?.active);
    if (active) {
      if (hideTimer) { clearTimeout(hideTimer); hideTimer = null; }
      label.textContent = state.label || '正在同步Google Drive…';
      if (!screen.hidden || showTimer) return;
      showTimer = setTimeout(() => {
        showTimer = null;
        if (!active) return;
        screen.hidden = false;
        screen.setAttribute('aria-hidden', 'false');
        document.body.classList.add('drive-loading-active');
      }, SHOW_DELAY_MS);
      return;
    }
    if (showTimer) { clearTimeout(showTimer); showTimer = null; }
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(hide, HIDE_GRACE_MS);
  });
}
