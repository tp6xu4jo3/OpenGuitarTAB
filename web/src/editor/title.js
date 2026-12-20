export function setEditorTitle(song, fallback = '吉他 TAB 譜製作器') {
  const title = document.getElementById('editorTitle');
  const name = String(song?.name || '');
  const author = String(song?.author || song?._opentab?.displayName || song?.uploadedBy || song?._opentab?.uploadedBy || song?.owner || '');
  const artist = String(song?.artist || '');
  if (title) title.textContent = song?.arrangementName || name || fallback;
  for (const [id, value] of [['editorSongName', name], ['editorArtist', artist], ['editorAuthor', author]]) {
    const node = document.getElementById(id);
    if (node) { node.textContent = value; node.hidden = !value; node.title = value; }
  }
}
