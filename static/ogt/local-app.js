// 本機版專用：首頁按鈕、拖放匯入 JSON，以及回到頁面時重新讀取樂譜庫。
(() => {
  const newSongButton = document.getElementById('localNewSongButton');
  const dropHint = document.getElementById('localDropHint');
  const onCatalog = () => !location.hash || location.hash.startsWith('#/catalog');

  newSongButton?.addEventListener('click', () => openNewSongModal());

  async function importFiles(files) {
    const list = [...(files || [])].filter(file => /\.json$/i.test(file.name));
    if (!list.length) { showToast('請拖入 OpenGuitarTAB JSON 檔'); return; }
    if (list.length === 1) { await window.importSongFile(list[0]); return; }
    let imported = 0;
    for (const file of list) {
      try {
        const raw = deserializeSong(await file.text());
        delete raw._driveFileId;
        await dataSource.saveSong(raw);
        imported += 1;
      } catch (error) {
        console.error(error);
        showToast(`${file.name} 匯入失敗`);
      }
    }
    await Promise.all([loadCatalog(), loadUserLibrary()]);
    setRoute('#/catalog');
    showToast(`已匯入 ${imported} 份曲譜到樂譜庫`);
  }

  let dragDepth = 0;
  const hasFiles = event => [...(event.dataTransfer?.types || [])].includes('Files');
  window.addEventListener('dragenter', event => {
    if (!hasFiles(event) || !onCatalog()) return;
    event.preventDefault();
    dragDepth += 1;
    dropHint.hidden = false;
  });
  window.addEventListener('dragover', event => { if (hasFiles(event) && onCatalog()) event.preventDefault(); });
  window.addEventListener('dragleave', () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) dropHint.hidden = true;
  });
  window.addEventListener('drop', event => {
    if (!hasFiles(event) || !onCatalog()) return;
    event.preventDefault();
    dragDepth = 0;
    dropHint.hidden = true;
    void importFiles(event.dataTransfer.files);
  });

  // 從 AI 編譜分頁存入新譜、或在檔案總管改了資料夾後，回到首頁時自動更新。
  // 編輯中不重讀，以免覆蓋尚未儲存的譜面。
  window.addEventListener('focus', () => {
    if (!onCatalog()) return;
    void loadCatalog();
    void loadUserLibrary();
  });
})();
