import {
  CHORD_CATEGORIES,
  CHORD_LIBRARY,
  CHORD_ROOTS,
  chordsForRoot,
  chordFromSymbol,
  chordRootFromText,
  getChordById,
  getChordVoicing,
  slashVoicing,
  voicingText
} from './chord-library.js';

export const RIBBON_SECTIONS = Object.freeze({
  TECHNIQUE: 'technique',
  CHORD: 'chord'
});

const VALID_SECTIONS = new Set(Object.values(RIBBON_SECTIONS));

export function nextRibbonSection(activeSection, requestedSection) {
  const requested = VALID_SECTIONS.has(requestedSection) ? requestedSection : null;
  if (!requested) return null;
  return activeSection === requested ? null : requested;
}

function button(className, label) {
  const node = document.createElement('button');
  node.type = 'button';
  node.className = className;
  node.textContent = label;
  return node;
}

export class EditorRibbon {
  constructor({
    toolDefinitions = [],
    chordLibrary = CHORD_LIBRARY,
    onToolSelect = null,
    onChordSelect = null,
    onContinuousChange = null,
    onSectionChange = null,
    onSlashError = null
  } = {}) {
    this.toolDefinitions = [...toolDefinitions];
    this.chordLibrary = [...chordLibrary];
    this.onToolSelect = onToolSelect;
    this.onChordSelect = onChordSelect;
    this.onContinuousChange = onContinuousChange;
    this.onSectionChange = onSectionChange;
    this.onSlashError = onSlashError;
    this.activeSection = null;
    this.activeToolId = null;
    this.activeChordId = null;
    this.activeVoicingId = null;
    this.activeBassRoot = null;
    this.slashBase = null;
    this.slashBass = null;
    this.slashSlot = null;
    this.slashEditor = null;
    this.continuous = { technique: false, chord: false };
    this.selectedChordRoot = CHORD_ROOTS[0]?.id || 'C';
    this.root = null;
    this.panel = null;
    this.chordChoices = null;
    this.tabButtons = new Map();
    this.sections = new Map();
    this.chordRootButtons = new Map();
    this.continuousButtons = new Map();
    this.handleClick = this.handleClick.bind(this);
  }

  mountBefore(referenceNode) {
    if (this.root?.isConnected) return this.root;
    if (!referenceNode?.parentNode) return null;
    const root = document.createElement('section');
    root.className = 'editor-ribbon';
    root.id = 'editorRibbon';
    root.setAttribute('aria-label', '編輯器工具列');
    const tabs = document.createElement('div');
    tabs.className = 'editor-ribbon-tabs';
    tabs.setAttribute('role', 'tablist');
    tabs.setAttribute('aria-label', '編輯工具分類');
    tabs.append(this.createTab(RIBBON_SECTIONS.TECHNIQUE, '技巧'), this.createTab(RIBBON_SECTIONS.CHORD, '和弦'));
    const panel = document.createElement('div');
    panel.className = 'editor-ribbon-panel';
    panel.id = 'editorRibbonPanel';
    panel.hidden = true;
    panel.append(this.createTechniqueSection(), this.createChordSection());
    const controls = document.createElement("div");
    controls.className = "editor-ribbon-controls";
    controls.append(tabs);
    root.append(controls, panel);
    root.addEventListener('click', this.handleClick);
    root.addEventListener('chord-slot-drop', event => this.addSlashPart(event.detail));
    referenceNode.before(root);
    this.root = root;
    this.panel = panel;
    this.sync();
    return root;
  }

  destroy() {
    this.root?.removeEventListener('click', this.handleClick);
    this.slashEditor?.remove();
    this.slashEditor = null;
    this.root?.remove();
    this.root = null;
    this.panel = null;
    this.chordChoices = null;
    this.slashSlot = null;
    this.tabButtons.clear();
    this.sections.clear();
    this.chordRootButtons.clear();
    this.continuousButtons.clear();
  }

  createTab(section, label) {
    const node = button('editor-ribbon-tab', label);
    node.dataset.ribbonSection = section;
    node.setAttribute('role', 'tab');
    node.setAttribute('aria-controls', `editorRibbon-${section}`);
    node.setAttribute('aria-selected', 'false');
    node.setAttribute('aria-expanded', 'false');
    this.tabButtons.set(section, node);
    return node;
  }

  createContinuousButton(section) {
    const node = button('editor-continuous-button', '連續');
    node.dataset.continuousSection = section;
    node.setAttribute('aria-pressed', 'false');
    node.title = '開啟後，套用一次後仍保持目前工具，可連續點選其他位置';
    this.continuousButtons.set(section, node);
    return node;
  }

  createTechniqueSection() {
    const section = document.createElement('div');
    section.className = 'editor-ribbon-section editor-ribbon-techniques';
    section.id = `editorRibbon-${RIBBON_SECTIONS.TECHNIQUE}`;
    section.dataset.ribbonPanel = RIBBON_SECTIONS.TECHNIQUE;
    section.setAttribute('role', 'tabpanel');
    section.hidden = true;
    section.appendChild(this.createContinuousButton(RIBBON_SECTIONS.TECHNIQUE));
    this.toolDefinitions.forEach(definition => {
      const tool = button('editor-tool-button', '');
      tool.dataset.editorTool = definition.id;
      tool.title = definition.hint || definition.label || definition.id;
      tool.setAttribute('aria-pressed', 'false');
      const glyph = document.createElement('span');
      glyph.className = 'editor-tool-glyph';
      glyph.textContent = definition.glyph || definition.label || definition.id;
      glyph.setAttribute('aria-hidden', 'true');
      const name = document.createElement('span');
      name.className = 'editor-tool-name';
      name.textContent = definition.label || definition.id;
      tool.append(glyph, name);
      section.appendChild(tool);
    });
    this.sections.set(RIBBON_SECTIONS.TECHNIQUE, section);
    return section;
  }

  createChordSection() {
    const section = document.createElement('div');
    section.className = 'editor-ribbon-section editor-ribbon-chords';
    section.id = `editorRibbon-${RIBBON_SECTIONS.CHORD}`;
    section.dataset.ribbonPanel = RIBBON_SECTIONS.CHORD;
    section.setAttribute('role', 'tabpanel');
    section.hidden = true;
    const toolbar = document.createElement('div');
    toolbar.className = 'editor-chord-toolbar';
    toolbar.appendChild(this.createContinuousButton(RIBBON_SECTIONS.CHORD));
    const slashSlot = button('editor-chord-slash-slot', 'X/Y');
    slashSlot.dataset.slashSlot = 'true';
    slashSlot.title = '先拖入和弦 X，再拖入根音 Y；也可點擊輸入 X/Y';
    slashSlot.setAttribute('aria-label', '斜線和弦組合方塊，點擊可輸入 X/Y');
    toolbar.appendChild(slashSlot);
    this.slashSlot = slashSlot;
    const roots = document.createElement('div');
    roots.className = 'editor-chord-roots';
    roots.setAttribute('aria-label', '和弦根音');
    CHORD_ROOTS.forEach(root => {
      const rootButton = button('editor-chord-root', root.label);
      rootButton.dataset.chordRoot = root.id;
      rootButton.setAttribute('aria-pressed', String(root.id === this.selectedChordRoot));
      this.chordRootButtons.set(root.id, rootButton);
      roots.appendChild(rootButton);
    });
    toolbar.appendChild(roots);
    const choices = document.createElement('div');
    choices.className = 'editor-chord-choices';
    choices.setAttribute('aria-label', '和弦庫');
    this.chordChoices = choices;
    section.append(toolbar, choices);
    this.sections.set(RIBBON_SECTIONS.CHORD, section);
    this.renderChordChoices();
    return section;
  }

  renderChordChoices() {
    if (!this.chordChoices) return;
    const chords = this.chordLibrary === CHORD_LIBRARY
      ? chordsForRoot(this.selectedChordRoot)
      : this.chordLibrary.filter(chord => chord.root === this.selectedChordRoot);
    const fragment = document.createDocumentFragment();
    CHORD_CATEGORIES.forEach(category => {
      const categoryChords = chords.filter(chord => chord.category === category.id);
      if (!categoryChords.length) return;
      const group = document.createElement('div');
      group.className = 'editor-chord-category';
      group.dataset.chordCategory = category.id;
      const label = document.createElement('span');
      label.className = 'editor-chord-category-label';
      label.textContent = category.label;
      group.appendChild(label);
      const items = document.createElement('div');
      items.className = 'editor-chord-items';
      categoryChords.forEach(chord => {
        const voicing = chord.voicings[0];
        if (!voicing) return;
        const chordButton = button('editor-chord-button', chord.symbol);
        chordButton.dataset.chordId = chord.id;
        chordButton.dataset.voicingId = voicing.id;
        chordButton.title = `${chord.symbol} · ${voicingText(voicing.frets)}`;
        chordButton.setAttribute('aria-label', `${chord.symbol}，指型 ${voicingText(voicing.frets)}，可點選後放到譜面或拖曳到時間位置`);
        items.appendChild(chordButton);
      });
      group.appendChild(items);
      fragment.appendChild(group);
    });
    this.chordChoices.replaceChildren(fragment);
    this.syncChordRoots();
    this.syncActiveChord();
  }

  syncSlashSlot() {
    if (!this.slashSlot) return;
    const chord = getChordById(this.slashBase?.chordId);
    const bass = chordRootFromText(this.slashBass);
    this.slashSlot.textContent = `${chord?.symbol || 'X'}/${bass?.label || 'Y'}`;
    this.slashSlot.classList.toggle('is-ready', Boolean(chord && bass));
    if (chord && bass) {
      this.slashSlot.dataset.chordId = chord.id;
      this.slashSlot.dataset.voicingId = this.slashBase.voicingId;
      this.slashSlot.dataset.bassRoot = bass.id;
    } else {
      delete this.slashSlot.dataset.chordId;
      delete this.slashSlot.dataset.voicingId;
      delete this.slashSlot.dataset.bassRoot;
    }
    this.syncActiveChord();
  }

  setSlashChord(chordId, voicingId, bassRoot) {
    const chord = getChordById(chordId);
    const voicing = chord ? getChordVoicing(chord.id, voicingId) : null;
    const bass = chordRootFromText(bassRoot);
    if (!chord || !voicing || !bass || !slashVoicing(chord.id, voicing.id, bass.id)) {
      this.onSlashError?.('此和弦指型無法保留組成音並產生指定最低音，請改選和弦或根音');
      return false;
    }
    this.slashBase = { chordId: chord.id, voicingId: voicing.id };
    this.slashBass = bass.id;
    this.syncSlashSlot();
    return true;
  }

  addSlashPart(detail) {
    const chord = detail?.chordId ? getChordById(detail.chordId) : null;
    const voicing = chord ? getChordVoicing(chord.id, detail.voicingId) : null;
    const root = detail?.rootId ? chordRootFromText(detail.rootId) : null;
    if (!this.slashBase || (this.slashBass && chord)) {
      if (!voicing) {
        this.onSlashError?.('請先拖入一個和弦作為 X');
        return false;
      }
      this.slashBase = { chordId: chord.id, voicingId: voicing.id };
      this.slashBass = null;
    } else {
      const bassRoot = root || (chord ? chordRootFromText(chord.root) : null);
      if (!bassRoot) return false;
      if (!this.setSlashChord(this.slashBase.chordId, this.slashBase.voicingId, bassRoot.id)) return false;
      this.onChordSelect?.({ ...this.slashBase, bassRoot: bassRoot.id });
    }
    this.syncSlashSlot();
    return true;
  }

  openSlashEditor() {
    if (!this.slashSlot) return;
    this.slashEditor?.remove();
    const form = document.createElement('form');
    form.className = 'editor-chord-slash-editor';
    form.setAttribute('role', 'dialog');
    form.setAttribute('aria-label', '編輯 X/Y 斜線和弦');
    const title = document.createElement('strong');
    title.textContent = '編輯 X/Y';
    const chordLabel = document.createElement('label');
    chordLabel.dataset.slashInputSlot = 'chord';
    chordLabel.textContent = 'X 和弦（可拖曳放入）';
    const chordInput = document.createElement('input');
    chordInput.type = 'text';
    chordInput.placeholder = 'A、C#m…';
    chordInput.required = true;
    chordInput.value = getChordById(this.slashBase?.chordId)?.symbol || '';
    chordLabel.append(chordInput);
    const bassLabel = document.createElement('label');
    bassLabel.dataset.slashInputSlot = 'bass';
    bassLabel.textContent = 'Y 最低音（可拖曳放入）';
    const bassInput = document.createElement('input');
    bassInput.type = 'text';
    bassInput.placeholder = 'B、F#…';
    bassInput.required = true;
    bassInput.value = chordRootFromText(this.slashBass)?.label || '';
    bassLabel.append(bassInput);
    let droppedChord = null;
    chordLabel.addEventListener('chord-slot-drop', event => {
      const chord = getChordById(event.detail?.chordId);
      if (!chord) {
        this.onSlashError?.('X 需要一個和弦，請拖入和弦庫中的項目');
        return;
      }
      chordInput.value = chord.symbol;
      droppedChord = { chordId: chord.id, voicingId: event.detail.voicingId };
      chordInput.focus();
    });
    bassLabel.addEventListener('chord-slot-drop', event => {
      const chord = getChordById(event.detail?.chordId);
      const bass = chordRootFromText(event.detail?.rootId || chord?.root);
      if (!bass) {
        this.onSlashError?.('Y 需要一個根音，可從根音列或和弦庫拖入');
        return;
      }
      bassInput.value = bass.label;
      bassInput.focus();
    });
    const actions = document.createElement('div');
    actions.className = 'editor-chord-slash-actions';
    const cancel = button('', '取消');
    const save = button('', '套用');
    save.type = 'submit';
    actions.append(cancel, save);
    form.append(title, chordLabel, bassLabel, actions);
    const dismiss = () => {
      form.remove();
      if (this.slashEditor === form) this.slashEditor = null;
    };
    cancel.addEventListener('click', dismiss);
    form.addEventListener('keydown', event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        dismiss();
        this.slashSlot.focus();
      }
    });
    form.addEventListener('submit', event => {
      event.preventDefault();
      const chord = chordFromSymbol(chordInput.value);
      const bass = chordRootFromText(bassInput.value);
      if (!chord || !bass) {
        this.onSlashError?.('請輸入現有和弦庫支援的 X 和弦，以及 Y 根音');
        return;
      }
      const requestedVoicing = droppedChord?.chordId === chord.id
        ? droppedChord.voicingId
        : this.slashBase?.chordId === chord.id ? this.slashBase.voicingId : '';
      const voicing = getChordVoicing(chord.id, requestedVoicing);
      if (!this.setSlashChord(chord.id, voicing?.id, bass.id)) return;
      this.onChordSelect?.({ ...this.slashBase, bassRoot: bass.id });
      dismiss();
    });
    document.body.append(form);
    const rect = this.slashSlot.getBoundingClientRect();
    form.style.left = `${Math.round(Math.max(8, Math.min(rect.left, window.innerWidth - form.offsetWidth - 8)))}px`;
    const below = rect.bottom + 8;
    form.style.top = `${Math.round(below + form.offsetHeight < window.innerHeight - 8
      ? below : Math.max(8, rect.top - form.offsetHeight - 8))}px`;
    this.slashEditor = form;
    chordInput.focus();
  }

  syncChordRoots() {
    this.chordRootButtons.forEach((rootButton, rootId) => {
      const active = rootId === this.selectedChordRoot;
      rootButton.classList.toggle('is-active', active);
      rootButton.setAttribute('aria-pressed', String(active));
    });
  }

  syncContinuous() {
    this.continuousButtons.forEach((node, section) => {
      node.setAttribute('aria-pressed', String(Boolean(this.continuous[section])));
    });
  }

  syncActiveChord() {
    this.root?.querySelectorAll('[data-chord-id][data-voicing-id]').forEach(node => {
      const active = node.dataset.chordId === this.activeChordId
        && node.dataset.voicingId === this.activeVoicingId
        && (node.dataset.bassRoot || null) === this.activeBassRoot;
      node.classList.toggle('is-active', active);
      node.setAttribute('aria-pressed', String(active));
    });
  }

  setChordRoot(rootId) {
    const requested = CHORD_ROOTS.some(root => root.id === rootId) ? rootId : this.selectedChordRoot;
    if (requested === this.selectedChordRoot) return this.selectedChordRoot;
    this.selectedChordRoot = requested;
    this.renderChordChoices();
    return this.selectedChordRoot;
  }

  setContinuous(section, enabled) {
    if (!VALID_SECTIONS.has(section)) return false;
    this.continuous[section] = Boolean(enabled);
    this.syncContinuous();
    this.onContinuousChange?.(section, this.continuous[section]);
    return this.continuous[section];
  }

  isContinuous(section) {
    return Boolean(this.continuous[section]);
  }

  setActiveChord(chordId, voicingId, bassRoot = null) {
    this.activeChordId = chordId ? String(chordId) : null;
    this.activeVoicingId = voicingId ? String(voicingId) : null;
    this.activeBassRoot = bassRoot ? String(bassRoot) : null;
    this.syncActiveChord();
  }

  handleClick(event) {
    const tab = event.target.closest?.('[data-ribbon-section]');
    if (tab && this.root?.contains(tab)) {
      event.preventDefault();
      this.toggle(tab.dataset.ribbonSection);
      return;
    }
    const continuous = event.target.closest?.('[data-continuous-section]');
    if (continuous && this.root?.contains(continuous)) {
      event.preventDefault();
      const section = continuous.dataset.continuousSection;
      this.setContinuous(section, !this.isContinuous(section));
      return;
    }
    const root = event.target.closest?.('[data-chord-root]');
    if (root && this.root?.contains(root)) {
      event.preventDefault();
      this.setChordRoot(root.dataset.chordRoot);
      return;
    }
    const slashSlot = event.target.closest?.('[data-slash-slot]');
    if (slashSlot && this.root?.contains(slashSlot)) {
      event.preventDefault();
      if (this.slashBase && this.slashBass) {
        this.onChordSelect?.({ ...this.slashBase, bassRoot: this.slashBass });
        this.setActiveChord(this.slashBase.chordId, this.slashBase.voicingId, this.slashBass);
      }
      this.openSlashEditor();
      return;
    }
    const chord = event.target.closest?.('[data-chord-id][data-voicing-id]');
    if (chord && this.root?.contains(chord)) {
      event.preventDefault();
      this.setActiveChord(chord.dataset.chordId, chord.dataset.voicingId);
      this.onChordSelect?.({ chordId: chord.dataset.chordId, voicingId: chord.dataset.voicingId });
      return;
    }
    const tool = event.target.closest?.('[data-editor-tool]');
    if (tool && this.root?.contains(tool)) {
      event.preventDefault();
      this.onToolSelect?.(tool.dataset.editorTool);
    }
  }

  toggle(section) { return this.setSection(nextRibbonSection(this.activeSection, section)); }
  open(section) { return VALID_SECTIONS.has(section) ? this.setSection(section) : this.activeSection; }
  close() { return this.setSection(null); }

  setSection(section) {
    const next = VALID_SECTIONS.has(section) ? section : null;
    if (this.activeSection === next) return this.activeSection;
    const previous = this.activeSection;
    this.activeSection = next;
    if (next !== RIBBON_SECTIONS.CHORD) {
      this.slashEditor?.remove();
      this.slashEditor = null;
    }
    this.sync();
    this.onSectionChange?.(next, previous);
    return this.activeSection;
  }

  setActiveTool(toolId) {
    this.activeToolId = toolId ? String(toolId) : null;
    this.root?.querySelectorAll('[data-editor-tool]').forEach(tool => {
      const active = tool.dataset.editorTool === this.activeToolId;
      tool.classList.toggle('is-active', active);
      tool.setAttribute('aria-pressed', String(active));
    });
  }

  setHidden(hidden) {
    if (this.root) this.root.hidden = Boolean(hidden);
    if (hidden) {
      this.slashEditor?.remove();
      this.slashEditor = null;
    }
  }

  state() {
    return {
      activeRibbon: this.activeSection,
      activeToolId: this.activeToolId,
      activeChordId: this.activeChordId,
      activeVoicingId: this.activeVoicingId,
      activeBassRoot: this.activeBassRoot,
      slashBase: this.slashBase ? { ...this.slashBase } : null,
      slashBass: this.slashBass,
      chordRoot: this.selectedChordRoot,
      continuous: { ...this.continuous }
    };
  }

  sync() {
    if (!this.root || !this.panel) return;
    const expanded = Boolean(this.activeSection);
    this.panel.hidden = !expanded;
    this.root.classList.toggle('is-expanded', expanded);
    this.root.dataset.activeRibbon = this.activeSection || '';
    this.tabButtons.forEach((tab, section) => {
      const active = section === this.activeSection;
      tab.classList.toggle('is-active', active);
      tab.setAttribute('aria-selected', String(active));
      tab.setAttribute('aria-expanded', String(active));
    });
    this.sections.forEach((panel, section) => { panel.hidden = section !== this.activeSection; });
    this.syncChordRoots();
    this.syncContinuous();
    this.setActiveTool(this.activeToolId);
    this.syncActiveChord();
    this.syncSlashSlot();
  }
}
