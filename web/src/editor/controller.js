import { EditorClipboard } from './clipboard.js';
import { createChangeSet } from './commands.js';
import { buildSystems } from './layout.js';
import { compareFractions, fractionKey, indexDocument, normalizeFraction } from './model.js';
import { NotationRenderer } from './notation-renderer.js';
import { SparseScoreRenderer } from './renderer.js';
import { EditorRibbon, RIBBON_SECTIONS } from './ribbon.js';
import { EditorStateSync } from './state-sync.js';
import { StoreRegistry } from './store.js';
import { resolveTechniqueTarget } from './technique-rules.js';
import { TOOL_TARGET_KINDS, ToolSession, toolTargetKind } from './tool-session.js';
import { ToolRegistry } from './tools.js';
import { installViewState, isEditingBlocked } from './view-state.js';

const registry = new StoreRegistry();
const stateSync = new EditorStateSync(registry);
const clipboardState = new EditorClipboard();
const toolRegistry = new ToolRegistry();
const toolSession = new ToolSession();
const boundStores = new WeakSet();

let installed = false;
let notationRenderer = null;
let scoreRenderer = null;
let editorRibbon = null;
let selectedTechniqueRef = null;
let techniqueContextMenu = null;
let chordPlacement = null;
let relationPreviewVisible = false;

function toast(message) { window.showToast?.(message); }

function escapeSelector(value) {
  const text = String(value ?? '');
  return globalThis.CSS?.escape ? CSS.escape(text) : text.replace(/["\\]/g, '\\$&');
}

function bindStore(store) {
  if (!store || boundStores.has(store)) return store;
  boundStores.add(store);
  store.subscribe((documentModel, changeSet) => {
    if (changeSet?.document || changeSet?.playback?.length) {
      window.editorPlayback?.invalidate?.({
        timeline: Boolean(changeSet?.document || changeSet?.layoutKind === 'grid' || changeSet?.layoutKind === 'structure')
      });
    }
    scoreRenderer?.render(documentModel, changeSet);
    notationRenderer?.schedule(documentModel, changeSet);
  });
  return store;
}

function ensureStore() { return bindStore(stateSync.ensureStore()); }

function dispatchCommand(command) {
  const store = ensureStore();
  if (!store) return { document: null, changeSet: createChangeSet() };
  const result = store.dispatch(command);
  stateSync.markCurrent(store);
  return result;
}

function systemMeasures(store, rowIndex) { return buildSystems(store.getDocument())?.[rowIndex] || []; }

function copyModule(target) {
  if (!target || isEditingBlocked()) return false;
  const store = ensureStore();
  if (!store) return false;
  if (target.type === 'measure') {
    const measure = systemMeasures(store, target.rowIndex)?.[target.measureIndex];
    if (!measure) return false;
    clipboardState.copyMeasure(store.getDocument(), measure.id);
    toast(`已複製第 ${target.rowIndex + 1} 列第 ${target.measureIndex + 1} 小節`);
    return true;
  }
  if (target.type === 'row') {
    const measures = systemMeasures(store, target.rowIndex);
    if (!measures.length) return false;
    clipboardState.copySystem(store.getDocument(), measures.map(measure => measure.id));
    toast(`已複製第 ${target.rowIndex + 1} 列`);
    return true;
  }
  return false;
}

function pasteModule(target) {
  if (!target || isEditingBlocked()) return false;
  const store = ensureStore();
  if (!store) return false;
  if (target.type === 'measure') {
    if (!clipboardState.has('measure')) { toast('目前沒有可貼上的小節'); return true; }
    const measure = systemMeasures(store, target.rowIndex)?.[target.measureIndex];
    if (!measure) return false;
    const result = clipboardState.pasteMeasure(store.getDocument(), measure.id);
    if (!result) return false;
    store.commit(result.document, result.changeSet);
    toast(`已貼到第 ${target.rowIndex + 1} 列第 ${target.measureIndex + 1} 小節`);
    return true;
  }
  if (target.type === 'row') {
    if (!clipboardState.has('system')) { toast('目前沒有可貼上的列'); return true; }
    const measures = systemMeasures(store, target.rowIndex);
    if (!measures.length) return false;
    const result = clipboardState.pasteSystem(store.getDocument(), measures.map(measure => measure.id));
    if (!result) return false;
    store.commit(result.document, result.changeSet);
    toast(`已貼到第 ${target.rowIndex + 1} 列`);
    return true;
  }
  return false;
}

function fractionFromDataset(value) {
  const [numerator, denominator] = String(value || '').split('/').map(Number);
  if (!Number.isFinite(numerator) || !Number.isFinite(denominator) || denominator === 0) return null;
  return normalizeFraction([numerator, denominator]);
}

function atFromNode(node) {
  const target = node?.closest?.('.v3-column-target[data-measure-id][data-at],.v3-note[data-measure-id][data-at],.v3-note-editor[data-measure-id][data-at]');
  const at = fractionFromDataset(target?.dataset?.at);
  if (!target || !at) return null;
  return {
    measureId: String(target.dataset.measureId || ''),
    at,
    duration: fractionFromDataset(target.dataset.duration) || [1, 4]
  };
}

function toolTargetFromNode(definition, node) {
  if (!definition || !node) return null;
  const kind = toolTargetKind(definition);
  if (kind === TOOL_TARGET_KINDS.NOTE || kind === TOOL_TARGET_KINDS.NOTE_PAIR) {
    const noteId = node.closest?.('.v3-note[data-note-id]')?.dataset.noteId;
    return noteId ? { noteId: String(noteId) } : null;
  }
  if (kind === TOOL_TARGET_KINDS.COLUMN || kind === TOOL_TARGET_KINDS.RANGE) return atFromNode(node);
  return null;
}

function eventAtColumn(documentModel, target) {
  const measure = (documentModel?.measures || []).find(item => String(item.id) === String(target?.measureId || ''));
  if (!measure || !Array.isArray(target?.at)) return null;
  const key = fractionKey(target.at);
  return (measure.events || []).find(event => fractionKey(event.at) === key) || null;
}

function eventsInRange(documentModel, target) {
  const measure = (documentModel?.measures || []).find(item => String(item.id) === String(target?.measureId || ''));
  if (!measure || !Array.isArray(target?.startAt) || !Array.isArray(target?.endAt)) return [];
  return (measure.events || []).filter(event => compareFractions(event.at, target.startAt) >= 0 && compareFractions(event.at, target.endAt) <= 0);
}

function commandTarget(definition, target, documentModel) {
  if (definition.target === 'note' || definition.target === 'notePair') return target;
  if (definition.target === 'event') {
    const event = eventAtColumn(documentModel, target);
    return event ? { eventId: event.id, measureId: target.measureId, at: target.at, duration: target.duration } : null;
  }
  if (definition.target === 'eventRange') {
    const events = eventsInRange(documentModel, target);
    return { measureId: target.measureId, startAt: target.startAt, endAt: target.endAt, eventIds: events.map(event => event.id) };
  }
  return target;
}

function clearToolSource() {
  document.querySelectorAll('.v3-note.tool-link-source,.v3-column-target.tool-range-source').forEach(node => node.classList.remove('tool-link-source', 'tool-range-source'));
}

function markToolSource(kind, target) {
  clearToolSource();
  if (kind === TOOL_TARGET_KINDS.NOTE_PAIR && target?.noteId) {
    document.querySelectorAll(`.v3-note[data-note-id="${escapeSelector(target.noteId)}"]`).forEach(node => node.classList.add('tool-link-source'));
    return;
  }
  if (kind === TOOL_TARGET_KINDS.RANGE && target?.measureId && Array.isArray(target.at)) {
    const measureId = escapeSelector(target.measureId);
    const at = escapeSelector(fractionKey(target.at));
    document.querySelectorAll(`.v3-column-target[data-measure-id="${measureId}"][data-at="${at}"]`).forEach(node => node.classList.add('tool-range-source'));
  }
}

function changed(result) {
  const set = result?.changeSet;
  return Boolean(set?.document || set?.measures?.length || set?.relations?.length || set?.layoutFrom);
}

function dispatchTool(toolId, target, options = {}) {
  const definition = toolRegistry.get(toolId);
  if (!definition || isEditingBlocked()) return false;
  const store = ensureStore();
  if (!store) return false;
  const resolved = commandTarget(definition, target, store.getDocument());
  if (!resolved) { toast('這個時間位置沒有可套用技巧的目標'); return false; }
  const validation = resolveTechniqueTarget(toolId, resolved, store.getDocument());
  if (!validation.ok) { toast(validation.message || '這個目標無法套用此技巧'); return false; }
  return changed(dispatchCommand(toolRegistry.createCommand(toolId, validation.target, options)));
}

function clearTechniqueSelection() {
  document.querySelectorAll('.technique-marker.is-selected').forEach(marker => marker.classList.remove('is-selected'));
  selectedTechniqueRef = null;
}

function hideTechniqueContextMenu() { if (techniqueContextMenu) techniqueContextMenu.hidden = true; }

function ensureTechniqueContextMenu() {
  if (techniqueContextMenu?.isConnected) return techniqueContextMenu;
  const menu = document.createElement('div');
  menu.className = 'technique-context-menu';
  menu.hidden = true;
  menu.setAttribute('role', 'menu');
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.dataset.deleteTechnique = 'true';
  remove.setAttribute('role', 'menuitem');
  remove.textContent = '刪除技巧';
  for (const [strength, label] of [['strong', '強刷'], ['normal', '一般'], ['weak', '輕刷']]) {
    const choice = document.createElement('button');
    choice.type = 'button';
    choice.dataset.strumStrength = strength;
    choice.setAttribute('role', 'menuitemradio');
    choice.textContent = label;
    choice.hidden = true;
    menu.appendChild(choice);
  }
  menu.appendChild(remove);
  document.body.appendChild(menu);
  techniqueContextMenu = menu;
  return menu;
}

function selectTechniqueMarker(marker) {
  if (!marker) return null;
  clearTechniqueSelection();
  marker.classList.add('is-selected');
  marker.focus({ preventScroll: true });
  selectedTechniqueRef = { kind: String(marker.dataset.techniqueKind || ''), id: String(marker.dataset.techniqueId || '') };
  return selectedTechniqueRef;
}

function deleteSelectedTechnique() {
  const reference = selectedTechniqueRef;
  if (!reference?.id) return false;
  const commandByKind = {
    technique: { type: 'technique/delete', techniqueId: reference.id },
    mark: { type: 'mark/delete', markId: reference.id },
    group: { type: 'group/delete', groupId: reference.id },
    relation: { type: 'relation/delete', relationId: reference.id }
  };
  const command = commandByKind[reference.kind];
  if (!command) return false;
  dispatchCommand(command);
  clearTechniqueSelection();
  hideTechniqueContextMenu();
  toast('已刪除技巧');
  return true;
}

function showTechniqueContextMenu(marker, event) {
  selectTechniqueMarker(marker);
  const selected = indexDocument(ensureStore()?.getDocument()).markById.get(selectedTechniqueRef?.id)?.mark;
  const strum = selected?.type === 'strum' ? selected : null;
  const menu = ensureTechniqueContextMenu();
  menu.querySelectorAll('[data-strum-strength]').forEach(button => {
    button.hidden = !strum;
    button.setAttribute('aria-checked', String(strum?.strength === button.dataset.strumStrength));
  });
  menu.hidden = false;
  menu.style.left = `${Math.max(8, Math.min(event.clientX, window.innerWidth - menu.offsetWidth - 8))}px`;
  menu.style.top = `${Math.max(8, Math.min(event.clientY, window.innerHeight - menu.offsetHeight - 8))}px`;
}

function clearRelationPreview() {
  if (!relationPreviewVisible) return;
  notationRenderer?.clearPreview();
  relationPreviewVisible = false;
}

function syncToolButtons() { editorRibbon?.setActiveTool(toolSession.snapshot().toolId); }

function cancelActiveTool() {
  if (!toolSession.active) return false;
  toolSession.cancel();
  clearRelationPreview();
  clearToolSource();
  syncToolButtons();
  return true;
}

function cancelChordPlacement() {
  if (!chordPlacement) return false;
  chordPlacement = null;
  editorRibbon?.setActiveChord(null, null);
  return true;
}

function setActiveTool(toolId) {
  const definition = toolRegistry.get(toolId);
  cancelChordPlacement();
  if (!definition) { cancelActiveTool(); return null; }
  editorRibbon?.open(RIBBON_SECTIONS.TECHNIQUE);
  toolSession.activate(definition.id, toolTargetKind(definition));
  clearRelationPreview();
  clearToolSource();
  clearTechniqueSelection();
  hideTechniqueContextMenu();
  syncToolButtons();
  return toolSession.snapshot().toolId;
}

function setActiveChord(selection) {
  cancelActiveTool();
  if (!selection?.chordId || !selection?.voicingId) {
    cancelChordPlacement();
    return null;
  }
  chordPlacement = {
    chordId: String(selection.chordId),
    voicingId: String(selection.voicingId),
    ...(selection.bassRoot ? { bassRoot: String(selection.bassRoot) } : {})
  };
  editorRibbon?.open(RIBBON_SECTIONS.CHORD);
  editorRibbon?.setActiveChord(chordPlacement.chordId, chordPlacement.voicingId, chordPlacement.bassRoot);
  clearTechniqueSelection();
  hideTechniqueContextMenu();
  return chordPlacement;
}

function ensureEditorRibbon() {
  if (editorRibbon?.root?.isConnected) return editorRibbon;
  const tabArea = document.getElementById('tabArea');
  if (!tabArea) return null;
  editorRibbon = new EditorRibbon({
    toolDefinitions: toolRegistry.list(),
    onToolSelect: toolId => setActiveTool(toolId),
    onChordSelect: selection => setActiveChord(selection),
    onSlashError: message => toast(message),
    onSectionChange: section => {
      if (section !== RIBBON_SECTIONS.TECHNIQUE) cancelActiveTool();
      if (section !== RIBBON_SECTIONS.CHORD) cancelChordPlacement();
    }
  });
  editorRibbon.mountBefore(document.querySelector('.editor-command-bar .play-panel'));
  syncToolButtons();
  return editorRibbon;
}

const shifts = new WeakMap();
function installShiftControls() {
  const bar = document.createElement('div');
  bar.id = 'scoreShiftControls';
  bar.hidden = true;
  for (const [direction, label] of [[-1, '−1/16'], [1, '+1/16'], [0, '復原']]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.className = 'editor-ribbon-tab score-shift-button';
    button.title = direction < 0 ? '全譜提前一個十六分音符' : direction > 0 ? '全譜延後一個十六分音符' : '復原上次移位';
    button.onclick = () => {
      if (isEditingBlocked()) return;
      const store = ensureStore();
      if (!store) return;
      const before = store.getDocument();
      const history = shifts.get(store) || [];
      try {
        window.editorPlayback?.stop?.();
        if (direction) {
          const result = dispatchCommand({ type: 'score/shift', direction });
          if (result.document === before) return;
          if (history.at(-1)?.after !== before) history.length = 0;
          history.push({ before, after: result.document });
          if (history.length > 10) history.shift();
          shifts.set(store, history);
        } else {
          if (history.at(-1)?.after !== before) return toast('沒有可直接復原的移位');
          store.commit(history.pop().before, createChangeSet({ document: true }));
        }
      } catch (error) { toast(error.message); }
    };
    bar.append(button);
  }
  editorRibbon?.root?.querySelector('.editor-ribbon-tabs')?.after(bar);
}

function syncEditorRibbon() {
  const shiftControls = document.getElementById('scoreShiftControls');
  if (shiftControls) shiftControls.hidden = isEditingBlocked();
  const ribbon = ensureEditorRibbon();
  if (!ribbon) return;
  const hidden = isEditingBlocked();
  ribbon.setHidden(hidden);
  if (hidden) {
    cancelActiveTool();
    cancelChordPlacement();
  }
}

function invalidSelectionMessage(reason) {
  if (reason === 'same-note') return '第二個音符需與第一個不同';
  if (reason === 'same-measure-required') return '範圍起點與終點需在同一小節';
  if (reason === 'different-position-required') return '範圍終點需與起點不同';
  return '請點選有效的譜面目標';
}

function handleToolSelection(target) {
  const snapshot = toolSession.snapshot();
  if (!snapshot.toolId) return false;
  const result = toolSession.select(target);
  if (result.status === 'invalid') { toast(invalidSelectionMessage(result.reason)); return true; }
  if (result.status === 'pending') {
    markToolSource(snapshot.targetKind, result.source);
    toast(snapshot.targetKind === TOOL_TARGET_KINDS.NOTE_PAIR ? '已選擇第一個音符，請選擇第二個音符' : '已選擇範圍起點，請選擇終點');
    return true;
  }
  if (result.status === 'complete') {
    const committed = dispatchTool(snapshot.toolId, result.target);
    if (committed) {
      const keepActive = editorRibbon?.isContinuous(RIBBON_SECTIONS.TECHNIQUE);
      toolSession.commitSuccess({ keepActive });
      clearRelationPreview();
      clearToolSource();
      syncToolButtons();
    }
    return true;
  }
  return false;
}

function handleChordPlacement(node) {
  if (!chordPlacement || isEditingBlocked()) return false;
  const target = atFromNode(node);
  if (!target) return false;
  const result = dispatchCommand({ type: 'chord/apply', ...target, ...chordPlacement });
  if (!changed(result)) return false;
  if (!editorRibbon?.isContinuous(RIBBON_SECTIONS.CHORD)) cancelChordPlacement();
  return true;
}

function installToolInteractions() {
  document.addEventListener('click', event => {
    const strengthChoice = event.target?.closest?.('[data-strum-strength]');
    if (strengthChoice && selectedTechniqueRef?.kind === 'mark' && !isEditingBlocked()) {
      event.preventDefault();
      const result = dispatchCommand({
        type: 'mark/strength/set',
        markId: selectedTechniqueRef.id,
        strength: strengthChoice.dataset.strumStrength
      });
      clearTechniqueSelection();
      hideTechniqueContextMenu();
      if (changed(result)) toast('已更新刷奏力度');
      return;
    }
    const deleteAction = event.target?.closest?.('[data-delete-technique]');
    if (deleteAction) { event.preventDefault(); deleteSelectedTechnique(); return; }
    const techniqueMarker = event.target?.closest?.('.technique-marker');
    if (techniqueMarker) {
      event.preventDefault();
      cancelActiveTool();
      cancelChordPlacement();
      selectTechniqueMarker(techniqueMarker);
      hideTechniqueContextMenu();
      return;
    }
    if (!event.target?.closest?.('.technique-context-menu')) {
      clearTechniqueSelection();
      hideTechniqueContextMenu();
    }
    if (isEditingBlocked()) return;
    const snapshot = toolSession.snapshot();
    if (snapshot.toolId) {
      const definition = toolRegistry.get(snapshot.toolId);
      if (!definition) return;
      const target = toolTargetFromNode(definition, event.target);
      const inScore = Boolean(event.target?.closest?.('#tabArea'));
      if (!target) { if (inScore) toast('請點選有效的譜面目標'); return; }
      event.preventDefault();
      handleToolSelection(target);
      return;
    }
    if (chordPlacement && event.target?.closest?.('#tabArea')) {
      const target = atFromNode(event.target);
      if (!target) { toast('請點選有效的譜面時間位置'); return; }
      event.preventDefault();
      handleChordPlacement(event.target);
    }
  });

  document.addEventListener('contextmenu', event => {
    const marker = event.target?.closest?.('.technique-marker');
    if (!marker) return;
    event.preventDefault();
    cancelActiveTool();
    cancelChordPlacement();
    showTechniqueContextMenu(marker, event);
  });

  document.addEventListener('pointermove', event => {
    const snapshot = toolSession.snapshot();
    if (snapshot.targetKind !== TOOL_TARGET_KINDS.NOTE_PAIR || !snapshot.firstTarget?.noteId) {
      clearRelationPreview();
      return;
    }
    notationRenderer?.previewRelation({
      fromNoteId: snapshot.firstTarget.noteId,
      type: snapshot.toolId === 'slide' ? 'slide' : 'slur',
      clientX: event.clientX,
      clientY: event.clientY
    });
    relationPreviewVisible = true;
  }, { passive: true });

  document.addEventListener('keydown', event => {
    const editable = event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement || event.target?.isContentEditable;
    if ((event.key === 'Delete' || event.key === 'Backspace') && selectedTechniqueRef && !editable) {
      event.preventDefault();
      deleteSelectedTechnique();
      return;
    }
    if (event.key !== 'Escape') return;
    if (!toolSession.active && !chordPlacement && !selectedTechniqueRef && techniqueContextMenu?.hidden !== false) return;
    event.preventDefault();
    cancelActiveTool();
    cancelChordPlacement();
    clearTechniqueSelection();
    hideTechniqueContextMenu();
  });
}

function installRenderers() {
  const tabArea = document.getElementById('tabArea');
  if (!tabArea) return;
  notationRenderer = new NotationRenderer(tabArea);
  scoreRenderer = new SparseScoreRenderer(tabArea, {
    onCommitNote: payload => dispatchCommand({ type: 'note/set', ...payload }),
    onRendered: detail => {
      if (!detail?.full) return;
      const store = ensureStore();
      if (store) notationRenderer?.schedule(store.getDocument(), { document: true });
    }
  });
  const editorView = document.getElementById('editorView');
  const previewBadge = document.getElementById('previewBadge');
  const modeObserver = new MutationObserver(() => syncEditorRibbon());
  if (editorView) modeObserver.observe(editorView, { attributes: true, attributeFilter: ['class', 'hidden'] });
  if (previewBadge) modeObserver.observe(previewBadge, { attributes: true, attributeFilter: ['hidden'] });
}

function renderCurrentSong() {
  const store = ensureStore();
  if (!store) return false;
  scoreRenderer?.render(store.getDocument(), { document: true });
  notationRenderer?.schedule(store.getDocument(), { document: true });
  return true;
}

export function installEditorV3() {
  if (typeof window === 'undefined') return null;
  if (installed) return window.editorV3 || null;
  installed = true;
  installViewState();
  ensureEditorRibbon();
  installRenderers();
  installToolInteractions();
  installShiftControls();

  const chordPlacementApi = {
    get active() { return Boolean(chordPlacement); },
    get selection() { return chordPlacement ? { ...chordPlacement } : null; },
    select: selection => setActiveChord(selection),
    clear: () => cancelChordPlacement()
  };

  const api = {
    version: 3,
    stores: registry,
    tools: toolRegistry,
    toolSession,
    chordPlacement: chordPlacementApi,
    getStore: () => ensureStore(),
    getRenderer: () => scoreRenderer,
    renderCurrentSong,
    reconcileCurrentSong: () => stateSync.reconcileCurrentSong(),
    sync: {
      markCurrent: store => stateSync.markCurrent(store),
      prepareForPersistence: store => stateSync.prepareForPersistence(store)
    },
    clipboard: {
      copyModule,
      pasteModule,
      clear: () => clipboardState.clear(),
      state: clipboardState
    },
    ribbon: {
      getState: () => editorRibbon?.state() || { activeRibbon: null, activeToolId: null },
      open: section => editorRibbon?.open(section) || null,
      toggle: section => editorRibbon?.toggle(section) || null,
      close: () => editorRibbon?.close() || null
    },
    dispatch: dispatchCommand,
    dispatchTool,
    setActiveTool,
    refreshNotation(changeSet = { document: true }) {
      const store = ensureStore();
      if (store) notationRenderer?.schedule(store.getDocument(), changeSet);
    },
    createSparseRenderer(root, options = {}) {
      return new SparseScoreRenderer(root, { ...options, onCommitNote: payload => dispatchCommand({ type: 'note/set', ...payload }) });
    }
  };

  window.editorV3 = api;
  ensureStore();
  renderCurrentSong();
  syncEditorRibbon();
  window.addEventListener('hashchange', () => queueMicrotask(() => { ensureStore(); syncEditorRibbon(); }));
  return api;
}
