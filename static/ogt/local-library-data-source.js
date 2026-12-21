// 本機樂譜庫資料來源：取代原 repo 的 Google Drive／Vercel 後端。
// 曲譜實際存在本機伺服器的「Library」資料夾（/api/library），不連網、不登入。
import { aggregateCatalogWorks } from './src/catalog/work-model.js';

const LOCAL_USER = Object.freeze({ username: 'local', displayName: '本地使用者', role: 'admin', localTest: true });

async function request(url, options = {}) {
  const response = await fetch(url, {
    cache: 'no-store',
    ...options,
    headers: options.body ? { 'Content-Type': 'application/json' } : undefined
  });
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    const error = new Error(typeof detail.detail === 'string' ? detail.detail : `LIBRARY_${response.status}`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

export class LocalLibraryDataSource {
  constructor() {
    this.kind = 'local-library';
    this.isLocalTest = false;
    this.isLocalLibrary = true;
    this.capabilities = Object.freeze({ publish: true, visibility: false, reset: false });
  }

  setDriveActivityListener() {}

  session() { return Promise.resolve({ user: { ...LOCAL_USER } }); }
  login() { return this.session(); }
  logout() { return this.session(); }

  // Share only concurrent reads. A later refresh must see filesystem changes.
  readSongs() {
    if (!this.pendingList) {
      const pending = request('/api/library').finally(() => {
        if (this.pendingList === pending) this.pendingList = null;
      });
      this.pendingList = pending;
    }
    return this.pendingList;
  }

  async library() {
    return { songs: (await this.readSongs()).songs };
  }

  async catalog() {
    const { songs } = await this.readSongs();
    const metadata = songs.map(song => ({ ...song, owner: 'local', uploadedBy: LOCAL_USER.displayName, public: true }));
    const works = aggregateCatalogWorks(metadata);
    // 同資料夾的 AI 編譜專案（.ogtab），顯示在歌曲卡曲名與歌手右側。
    const projectsByFile = new Map(songs.map(song => [String(song._driveFileId), song._projects || []]));
    for (const work of works) {
      const projects = new Map();
      for (const arrangement of work.arrangements || []) {
        for (const project of projectsByFile.get(String(arrangement._driveFileId)) || []) projects.set(project.id, project);
      }
      work.projects = [...projects.values()];
    }
    return { works, songs: metadata };
  }

  loadSong(fileId) {
    return request(`/api/library/${encodeURIComponent(fileId)}`);
  }

  saveSong(song) {
    const fileId = String(song?._driveFileId || '');
    return fileId
      ? request(`/api/library/${encodeURIComponent(fileId)}`, { method: 'PUT', body: JSON.stringify(song) })
      : request('/api/library', { method: 'POST', body: JSON.stringify({ song }) });
  }

  // 原 repo 的「上傳」在本機版改為「曲目資訊」：直接把曲名／歌手等寫回檔案。
  async publishSong(song) {
    const result = await this.saveSong(song);
    return { song: result.song, privateSong: result.song };
  }

  async renameSong(fileId, arrangementName) {
    const { song } = await this.loadSong(fileId);
    return this.saveSong({ ...song, arrangementName });
  }

  deleteSong(fileId) {
    return request(`/api/library/${encodeURIComponent(fileId)}`, { method: 'DELETE' });
  }

  async clonePublicSong(fileId) {
    const { song } = await this.loadSong(fileId);
    const copy = { ...song, arrangementName: `${song.arrangementName || song.name} 副本` };
    delete copy._driveFileId;
    return this.saveSong(copy);
  }

  async setPublic() { throw new Error('LOCAL_LIBRARY_VISIBILITY_UNSUPPORTED'); }
  async reset() { return { ok: true }; }
}
