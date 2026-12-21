let publishInProgress = false;
let installed = false;

function currentSongSafe() { return typeof window.currentSong === 'function' ? window.currentSong() : null; }
function currentUser() { return window.authState?.user || null; }
function refreshLibraryViews() { window.renderSongList?.(); window.renderLibraryGrid?.(); }
function prepareCurrentSong() {
  const song = currentSongSafe();
  if (!song) return null;
  const store = window.editorV3?.getStore?.({ reconcile: false });
  if (store) return window.editorV3.sync.prepareForPersistence(store) || song;
  if (typeof window.getTempo === 'function') song.tempo = window.getTempo();
  if (typeof window.getCapo === 'function') song.capo = window.getCapo();
  song.updatedAt = Date.now();
  return song;
}

function setBusy(button, busy, label) {
  if (!button) return;
  if (busy) {
    if (!button.dataset.idleLabel) button.dataset.idleLabel = button.textContent || '';
    button.disabled = true;
    button.classList.add('is-busy');
    button.replaceChildren();
    const spinner = document.createElement('span');
    spinner.className = 'button-spinner';
    spinner.setAttribute('aria-hidden', 'true');
    const text = document.createElement('span');
    text.textContent = label;
    button.append(spinner, text);
    button.setAttribute('aria-busy', 'true');
    return;
  }
  button.disabled = false;
  button.classList.remove('is-busy');
  button.removeAttribute('aria-busy');
  button.textContent = button.dataset.idleLabel || '';
  delete button.dataset.idleLabel;
}

export function saveCurrentSong() {
  openPublishModal();
}

export function closePublishModal() {
  if (publishInProgress) return;
  const modal = document.getElementById('publishModal');
  const error = document.getElementById('publishError');
  modal?.classList.remove('open');
  modal?.setAttribute('aria-hidden', 'true');
  if (error) error.textContent = '';
}

// 本機版「上傳」：透過桌面程式的線上區視窗（已登入的網站）存到線上「我的樂譜庫」。
// 本機程式不保存任何網站金鑰，請求由網站自己的頁面送出。
const LOCAL_ONLY_FIELDS = ['_driveFileId', '_driveFileName', '_driveModifiedTime', '_opentab', '_projects',
  '_previousDriveFileId', 'id', 'arrangementId', 'workId', 'onlineFileId', 'cover', 'artistImage'];

export async function uploadCurrentSongOnline() {
  const bridge = window.pywebview?.api;
  if (!bridge?.upload_online) { window.showToast?.('請在 OpenGuitarTAB 程式中使用上傳'); return; }
  const prepared = prepareCurrentSong();
  if (!prepared) return;
  const button = document.getElementById('downloadSongButton');
  setBusy(button, true, '檢查登入');
  try {
    const check = await bridge.upload_online('');
    if (check?.error === 'LOGIN') {
      if (window.confirm('需要先登入線上區才能上傳到「我的樂譜庫」。\n\n要現在前往線上區登入嗎？')) bridge.switch_to('online', '#/library');
      return;
    }
    if (check?.error) throw new Error(check.error);
    const author = check.user?.displayName || check.user?.username || '';
    const title = prepared.arrangementName || prepared.name || '這份曲譜';
    if (!window.confirm(`上傳「${title}」到線上「我的樂譜庫」？\n\n作者會顯示為：${author}`)) return;
    setBusy(button, true, '上傳中');
    const payload = typeof window.compactSong === 'function' ? window.compactSong(prepared) : { ...prepared };
    for (const key of LOCAL_ONLY_FIELDS) delete payload[key];
    if (prepared.onlineFileId) payload._driveFileId = prepared.onlineFileId;  // 再次上傳：更新同一份
    const result = await bridge.upload_online(JSON.stringify(payload));
    if (result?.error === 'LOGIN') { window.showToast?.('線上區已登出，請重新登入'); return; }
    if (result?.error) throw new Error(result.error);
    // 記下線上檔案與作者，下次上傳會更新同一份
    const saved = await window.persistSong({ ...prepared, author: result.author || author, onlineFileId: result.fileId || prepared.onlineFileId });
    const editorTitle = document.getElementById('editorTitle');
    if (editorTitle && saved) window.setEditorTitle(saved);
    refreshLibraryViews();
    window.showToast?.(`已上傳到線上「我的樂譜庫」（作者：${result.author || author}）`);
  } catch (error) {
    console.error(error);
    window.showToast?.(`上傳失敗：${error?.message || '請稍後再試'}`);
  } finally {
    setBusy(button, false, '');
  }
}

export function openPublishModal() {
  const song = prepareCurrentSong();
  if (!song || !currentUser()) { window.openLoginModal?.('#/library'); return; }
  const modal = document.getElementById('publishModal');
  const uploader = document.getElementById('publishUploader');
  const publicButton = document.getElementById('publishPublic');
  if (publicButton) publicButton.hidden = !window.dataSource?.capabilities?.publish;
  const error = document.getElementById('publishError');
  window.publishMetadataUi?.fill?.(song);
  if (uploader) uploader.textContent = currentUser()?.displayName || currentUser()?.username || '';
  if (error) error.textContent = '';
  modal?.classList.add('open');
  modal?.setAttribute('aria-hidden', 'false');
  requestAnimationFrame(() => {
    const nameInput = document.getElementById('publishNameInput');
    nameInput?.focus();
    nameInput?.select();
  });
}

function downloadSongFile(song) {
  const payload = typeof window.compactSong === 'function' ? window.compactSong(song) : { ...song };
  // A portable score contains musical content and metadata, not Drive ownership or file pointers.
  for (const key of LOCAL_ONLY_FIELDS) {
    if (!['id', 'arrangementId', 'workId'].includes(key)) delete payload[key];
  }
  delete payload._catalogFileId;
  delete payload.owner;
  delete payload.public;
  delete payload.authorAvatar;
  const filename = [song.artist, song.name, song.arrangementName].filter(Boolean).join('_')
    .replace(/[<>:"/\\|?*\x00-\x1f]/g, '_').slice(0, 160) || 'OpenGuitarTAB';
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename + '.json';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function confirmPublishSong(action = 'save') {
  if (publishInProgress) return;
  const song = currentSongSafe();
  const error = document.getElementById('publishError');
  const modal = document.getElementById('publishModal');
  const confirm = document.getElementById('publishConfirm');
  const publicButton = document.getElementById('publishPublic');
  const download = document.getElementById('publishDownload');
  const cancel = document.getElementById('publishCancel');
  const metadata = window.publishMetadataUi?.read?.() || {};
  if (!song || !currentUser()) { closePublishModal(); window.openLoginModal?.('#/library'); return; }
  if (action === 'publish' && !window.dataSource?.capabilities?.publish) return;
  for (const [key, label] of [['name', '曲名'], ['arrangementName', '譜名'], ...(action === 'publish' ? [['artist', '藝人']] : [])]) {
    if (!metadata[key]) {
      if (error) error.textContent = '請輸入' + label + '。';
      window.publishMetadataUi?.focus?.(key);
      return;
    }
  }
  const prepared = { ...prepareCurrentSong(), ...metadata };
  if (action === 'download') {
    try {
      downloadSongFile(prepared);
      window.showToast?.('已下載曲譜JSON');
    } catch (errorValue) {
      console.error(errorValue);
      if (error) error.textContent = '下載失敗，請稍後再試。';
    }
    return;
  }
  const button = action === 'publish' ? publicButton : confirm;
  const buttons = [confirm, publicButton, download, cancel].filter(Boolean);
  publishInProgress = true;
  buttons.forEach(item => { item.disabled = true; });
  setBusy(button, true, action === 'publish' ? '上傳中…' : '儲存中…');
  if (error) error.textContent = '';
  try {
    let saved;
    if (action === 'publish') {
      // The existing publish endpoint saves the personal version and its public copy together.
      const payload = typeof window.compactSong === 'function' ? window.compactSong(prepared) : prepared;
      const result = await window.dataSource.publishSong(payload);
      saved = result.privateSong || result.song;
      if (saved) saved = window.replaceSongRecord?.(saved) || saved;
    } else {
      saved = await window.persistSong(prepared);
    }
    window.editorPlayback?.refreshSoundControls?.();
    if (saved) window.setEditorTitle?.(saved);
    refreshLibraryViews();
    modal?.classList.remove('open');
    modal?.setAttribute('aria-hidden', 'true');
    window.showToast?.(action === 'publish' ? '已儲存並上傳公共樂譜' : '已儲存曲譜');
    // Refresh failure must not turn a completed write into a misleading failure or duplicate retry.
    if (action === 'publish' || saved?._opentab?.public === true || window.dataSource?.isLocalLibrary) {
      try { await window.loadCatalog?.(); } catch (refreshError) { console.warn(refreshError); }
    }
  } catch (errorValue) {
    console.error(errorValue);
    if (error) error.textContent = action === 'publish' ? '上傳公共樂譜失敗，請稍後再試。' : '儲存失敗，請稍後再試。';
  } finally {
    publishInProgress = false;
    setBusy(button, false, '');
    buttons.forEach(item => { item.disabled = false; });
  }
}

export function installEditorSongActions() {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  Object.assign(window, { saveCurrentSong, openPublishModal, closePublishModal, confirmPublishSong, uploadCurrentSongOnline });
}
