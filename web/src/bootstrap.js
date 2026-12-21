import { setEditorTitle } from './editor/title.js';
import { SongBrowser, worksFromSongs } from './catalog/song-browser.js';
import { formatArrangementDisplayName, normalizeDifficulty } from './catalog/work-model.js';
import { compactSong, deserializeSong } from './core/song-codec.js';
import {
  songOwner,
  songWasPublished,
  songIsPublic,
  canEditSong,
  canUnlistSong,
  canDeleteSong
} from './core/song-permissions.js';
import { APP_CONFIG } from './config/app-config.js';
import { installDriveLoadingScreen } from './app-loading.js';
import { installAudioEngine } from './editor/audio-engine.js';
import { installChordDragController } from './editor/chord-drag-controller.js';
import { installEditorV3 } from './editor/controller.js';
import { ensureSongDocumentV3 } from './editor/migrate-v2.js';
import { createBlankDocumentV3 } from './editor/model.js';
import { installPlaybackController } from './editor/playback-controller.js';
import { installEditorSongActions } from './editor/song-actions.js';
import { installStructureController } from './editor/structure-controller.js';
import { installViewState } from './editor/view-state.js';
import { installSongImport } from './library/song-import.js';

export async function startApplication(dataSource, { extraScripts = [], renderWorkExtras = null } = {}) {
  Object.assign(window, {
    setEditorTitle,
    compactSong,
    deserializeSong,
    songOwner,
    songWasPublished,
    songIsPublic,
    canEditSong,
    canUnlistSong,
    canDeleteSong,
    dataSource,
    SongBrowser,
    renderWorkExtras,
    worksFromSongs,
    formatArrangementDisplayName,
    normalizeDifficulty,
    APP_CONFIG,
    createBlankDocumentV3,
    ensureSongDocumentV3
  });

  const RUNTIME_SCRIPTS = ['app-runtime.js', 'app-auth.js'];
  const APP_SCRIPTS = ['app-library.js', 'app-catalog.js', 'app-source-ui.js', ...extraScripts];

  function loadClassicScriptsInOrder(sources) {
    const loads = sources.map(src => new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = new URL(src, import.meta.url).href;
      script.async = false;
      script.onload = resolve;
      script.onerror = () => reject(new Error(`無法載入 ${src}`));
      document.body.appendChild(script);
    }));
    return Promise.all(loads);
  }

  installDriveLoadingScreen(dataSource);
  if (!dataSource.isLocalLibrary) void dataSource.catalog().catch(() => null);
  await loadClassicScriptsInOrder(RUNTIME_SCRIPTS);
  installViewState();
  installAudioEngine();
  installPlaybackController();
  installEditorSongActions();
  installSongImport();
  installEditorV3();
  installChordDragController();
  installStructureController();
  await loadClassicScriptsInOrder(APP_SCRIPTS);
}
