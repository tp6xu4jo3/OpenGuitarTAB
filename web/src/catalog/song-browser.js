import { aggregateCatalogWorks } from './work-model.js';
import { attachVineCover } from './vine-cover.js';

function normalizeText(value) {
  return String(value ?? '').normalize('NFKC').trim().replace(/\s+/g, ' ').toLocaleLowerCase();
}

export function collectArtists(works = []) {
  const scoreCountByArtist = new Map();
  for (const work of works) {
    const artist = String(work?.artist || '').trim();
    if (!artist) continue;
    const scoreCount = Array.isArray(work?.arrangements) ? work.arrangements.length : 0;
    scoreCountByArtist.set(artist, (scoreCountByArtist.get(artist) || 0) + scoreCount);
  }
  return [...scoreCountByArtist.keys()].sort((a, b) =>
    scoreCountByArtist.get(b) - scoreCountByArtist.get(a)
    || a.localeCompare(b, 'zh-Hant')
  );
}

export function arrangementAuthor(arrangement) {
  return String(arrangement?.author || arrangement?.uploadedBy || '未知作者').trim() || '未知作者';
}

function arrangementAuthorKey(arrangement) {
  return String(arrangement?.owner || arrangementAuthor(arrangement));
}

function authorProfiles(works) {
  const profiles = new Map();
  for (const work of works) for (const arrangement of work.arrangements || []) {
    const key = arrangementAuthorKey(arrangement);
    const profile = profiles.get(key) || { key, name: arrangementAuthor(arrangement), avatar: '', count: 0 };
    profile.count++;
    if (arrangement.authorAvatar) profile.avatar = arrangement.authorAvatar;
    profiles.set(key, profile);
  }
  return [...profiles.values()].sort((a,b) => b.count - a.count || a.name.localeCompare(b.name, 'zh-Hant'));
}

export function collectAuthors(works = []) {
  const counts = new Map();
  for (const work of works) for (const arrangement of work.arrangements || []) {
    const name = arrangementAuthor(arrangement);
    counts.set(name, (counts.get(name) || 0) + 1);
  }
  return [...counts.keys()].sort((a,b) => counts.get(b) - counts.get(a) || a.localeCompare(b, 'zh-Hant'));
}

export function filterWorks(works = [], { query = '', artist = '', author = '', authorKey = '', showAuthors = true } = {}) {
  const q = normalizeText(query);
  const selectedArtist = String(artist || '').trim();
  return works.filter(work => {
    if (selectedArtist && String(work?.artist || '').trim() !== selectedArtist) return false;
    if (author && !(work.arrangements || []).some(item => arrangementAuthor(item) === author)) return false;
    if (authorKey && !(work.arrangements || []).some(item => arrangementAuthorKey(item) === authorKey)) return false;
    if (!q) return true;
    const arrangementText = (work?.arrangements || [])
      .map(item => [item.arrangementName, item.source, showAuthors ? arrangementAuthor(item) : '', item.playStyle].filter(Boolean).join(' '))
      .join(' ');
    return normalizeText([work?.name, work?.artist, work?.album, arrangementText].filter(Boolean).join(' ')).includes(q);
  });
}

export function worksFromSongs(songs = []) {
  const metadata = songs.map(song => ({
    ...song,
    owner: String(song?._opentab?.owner || song?.owner || ''),
    uploadedBy: String(song?._opentab?.uploadedBy || song?.uploadedBy || song?._opentab?.owner || ''),
    public: song?._opentab?.public === true,
    _driveFileId: String(song?._driveFileId || ''),
    _driveFileName: String(song?._driveFileName || ''),
    _driveModifiedTime: String(song?._driveModifiedTime || song?.updatedAt || '')
  }));
  return aggregateCatalogWorks(metadata);
}

function playStyleLabel(value) {
  if (value === 'fingerstyle') return '指彈';
  if (value === 'chord') return '和弦';
  return '未設定';
}

function difficultyLabel(value) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 1 && number <= 10 ? `☆${Math.round(number)}` : '☆-';
}

function createElement(tag, className, text = '') {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text) element.textContent = text;
  return element;
}

function artistInitial(artist) {
  const clean = String(artist || '').trim();
  return clean ? [...clean][0].toUpperCase() : '？';
}

function artistImageFromWorks(works, artist) {
  const target = String(artist || '').trim();
  return String(works.find(work => String(work?.artist || '').trim() === target && work?.artistImage)?.artistImage || '');
}

function createRailButton(direction, label, rail) {
  const button = createElement('button', `song-browser-nav song-browser-nav-${direction}`);
  button.type = 'button';
  button.setAttribute('aria-label', label);
  button.innerHTML = direction === 'next'
    ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5.5 6.5 6.5L9 18.5"/></svg>'
    : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m15 5.5-6.5 6.5 6.5 6.5"/></svg>';
  button.addEventListener('click', event => {
    event.stopPropagation();
    const distance = Math.max(260, rail.clientWidth * 0.82);
    rail.scrollBy({ left: direction === 'next' ? distance : -distance, behavior: 'smooth' });
  });
  return button;
}

export function installRailDragScroll(rail) {
  const dragThreshold = 6;
  let gesture = null;
  let suppressClick = false;
  let frame = null;
  const clock = rail.ownerDocument.defaultView;
  const flushDrag = () => {
    frame = null;
    if (gesture?.dragging) rail.scrollLeft = gesture.targetScrollLeft;
  };

  rail.addEventListener('pointerdown', event => {
    if (event.pointerType !== 'mouse' || event.button !== 0 || !event.isPrimary
      || rail.classList.contains('is-expanded') || rail.scrollWidth <= rail.clientWidth + 2) return;
    // Preserve the score card's action buttons and independently scrollable back face.
    // Author filters are themselves buttons, so they remain eligible for dragging.
    const interactive = event.target.closest('button,a,input,select,textarea,[role="menu"],.work-card-arrangements');
    if (interactive && !interactive.matches('.artist-filter-button')) return;
    suppressClick = false;
    gesture = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      lastX: event.clientX,
      targetScrollLeft: rail.scrollLeft,
      maxScrollLeft: rail.scrollWidth - rail.clientWidth,
      dragging: false
    };
  });

  rail.addEventListener('pointermove', event => {
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    const deltaX = event.clientX - gesture.startX;
    const deltaY = event.clientY - gesture.startY;
    if (!gesture.dragging) {
      if (Math.abs(deltaX) < dragThreshold && Math.abs(deltaY) < dragThreshold) return;
      if (Math.abs(deltaX) < dragThreshold || Math.abs(deltaX) <= Math.abs(deltaY)) {
        gesture = null;
        return;
      }
      gesture.dragging = true;
      rail.classList.add('is-dragging');
      rail.setPointerCapture(event.pointerId);
    }
    event.preventDefault();
    const movement = event.clientX - gesture.lastX;
    gesture.lastX = event.clientX;
    gesture.targetScrollLeft = Math.min(gesture.maxScrollLeft, Math.max(0, gesture.targetScrollLeft - movement));
    if (frame === null) frame = clock.requestAnimationFrame(flushDrag);
  });

  const finish = event => {
    if (!gesture || event.pointerId !== gesture.pointerId) return;
    if (gesture.dragging) {
      if (frame !== null) {
        clock.cancelAnimationFrame(frame);
        flushDrag();
      }
      suppressClick = true;
      rail.classList.remove('is-dragging');
      // Clear before releasing capture: lostpointercapture can run immediately.
      gesture = null;
      if (rail.hasPointerCapture(event.pointerId)) rail.releasePointerCapture(event.pointerId);
    }
    gesture = null;
  };
  rail.addEventListener('pointerup', finish);
  rail.addEventListener('pointercancel', finish);
  rail.addEventListener('lostpointercapture', finish);
  rail.addEventListener('click', event => {
    if (!suppressClick) return;
    suppressClick = false;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);
  rail.addEventListener('dragstart', event => event.preventDefault());
}

export class SongBrowser {
  constructor({ container, searchInput = null, countElement = null, emptyText = '找不到符合條件的曲譜。', renderWorkExtras = null, renderArrangementActions = null, showAuthors = true } = {}) {
    if (!container) throw new Error('SONG_BROWSER_CONTAINER_REQUIRED');
    this.container = container;
    this.searchInput = searchInput;
    this.countElement = countElement;
    this.emptyText = emptyText;
    this.renderWorkExtras = renderWorkExtras;
    this.renderArrangementActions = renderArrangementActions;
    this.showAuthors = showAuthors;
    this.works = [];
    this.errorText = '';
    this.activeArtist = '';
    this.activeAuthor = '';
    this.expandedWorkId = null;
    this.songsExpanded = false;
    this.artistsExpanded = false;
    this.workCards = new Map();
    this.artistButtons = new Map();
    this.railControlFrame = null;
    this.emptyState = createElement('p', 'empty-state');

    this.container.classList.remove('song-card-grid');
    this.container.classList.add('song-browser-rail');

    this.songHeading = createElement('div', 'song-browser-section-heading');
    this.songHeading.appendChild(createElement('h3', '', '曲譜'));
    const headingActions = createElement('div', 'song-browser-heading-actions');
    this.showAllButton = createElement('button', 'song-browser-show-all', '顯示所有曲譜');
    this.showAllButton.type = 'button';
    this.showAllButton.addEventListener('click', () => {
      this.songsExpanded = !this.songsExpanded;
      this.render();
    });
    if (this.countElement) headingActions.appendChild(this.countElement);
    headingActions.appendChild(this.showAllButton);
    this.songHeading.appendChild(headingActions);

    this.songShell = createElement('div', 'song-browser-rail-shell song-browser-song-shell');
    this.container.before(this.songHeading, this.songShell);
    this.songShell.appendChild(this.container);
    this.songPrev = createRailButton('prev', '向左瀏覽曲譜', this.container);
    this.songNext = createRailButton('next', '向右瀏覽更多曲譜', this.container);
    this.songShell.append(this.songPrev, this.songNext);

    this.artistHeading = createElement('div', 'song-browser-section-heading song-browser-artist-heading');
    this.artistHeading.appendChild(createElement('h3', '', '藝人'));
    const artistHeadingActions = createElement('div', 'song-browser-heading-actions');
    this.showAllArtistsButton = createElement('button', 'song-browser-show-all', '顯示所有藝人');
    this.showAllArtistsButton.type = 'button';
    this.showAllArtistsButton.addEventListener('click', () => {
      this.artistsExpanded = !this.artistsExpanded;
      this.render();
    });
    artistHeadingActions.appendChild(this.showAllArtistsButton);
    this.artistHeading.appendChild(artistHeadingActions);

    this.artistRail = createElement('div', 'song-browser-artist-rail');
    this.artistRail.setAttribute('aria-label', '藝人篩選');
    this.artistShell = createElement('div', 'song-browser-rail-shell song-browser-artist-shell');
    this.allArtistsButton = this.createAllArtistsButton();
    this.artistShell.append(this.allArtistsButton, this.artistRail);
    this.artistPrev = createRailButton('prev', '向左瀏覽藝人', this.artistRail);
    this.artistNext = createRailButton('next', '向右瀏覽更多藝人', this.artistRail);
    this.artistShell.append(this.artistPrev, this.artistNext);
    this.songShell.after(this.artistHeading, this.artistShell);
    if (this.showAuthors) this.installAuthorRail();

    this.container.addEventListener('scroll', () => this.syncRailControls(), { passive: true });
    this.artistRail.addEventListener('scroll', () => this.syncRailControls(), { passive: true });
    installRailDragScroll(this.container);
    installRailDragScroll(this.artistRail);
    this.searchInput?.addEventListener('input', () => this.render());
    if (typeof ResizeObserver === 'function') {
      this.railResizeObserver = new ResizeObserver(() => this.syncRailControls());
      this.railResizeObserver.observe(this.container);
      this.railResizeObserver.observe(this.artistRail);
      if (this.showAuthors) this.railResizeObserver.observe(this.authorRail);
    }
  }

  setWorks(works = []) {
    this.works = Array.isArray(works) ? works : [];
    this.errorText = '';
    if (this.activeArtist && !collectArtists(this.works).includes(this.activeArtist)) this.activeArtist = '';
    if (this.activeAuthor && !authorProfiles(this.works).some(profile => profile.key === this.activeAuthor)) this.activeAuthor = '';
    if (this.expandedWorkId && !this.works.some(work => work.workId === this.expandedWorkId)) this.expandedWorkId = null;
    this.rebuildDataNodes();
    this.render();
  }

  setError(message) {
    this.works = [];
    this.errorText = String(message || '曲譜載入失敗。');
    this.activeArtist = '';
    this.activeAuthor = '';
    this.expandedWorkId = null;
    this.workCards.clear();
    this.artistButtons.clear();
    this.container.innerHTML = '';
    this.artistRail.innerHTML = '';
    if (this.showAuthors) this.authorRail.innerHTML = '';
    this.render();
  }

  selectedWorks() {
    return filterWorks(this.works, { query: this.searchInput?.value || '', artist: this.activeArtist, authorKey: this.activeAuthor, showAuthors: this.showAuthors });
  }

  setCardExpanded(card, expanded) {
    if (!card) return;
    card.classList.toggle('is-expanded', expanded);
    card.setAttribute('aria-expanded', String(expanded));
  }

  toggleWork(workId) {
    const id = String(workId || '');
    const nextExpanded = this.expandedWorkId === id ? null : id;
    if (this.expandedWorkId) {
      this.setCardExpanded(this.container.querySelector(`.work-card[data-work-id="${CSS.escape(this.expandedWorkId)}"]`), false);
    }
    this.expandedWorkId = nextExpanded;
    if (nextExpanded) {
      this.setCardExpanded(this.container.querySelector(`.work-card[data-work-id="${CSS.escape(nextExpanded)}"]`), true);
    }
  }

  createAllArtistsButton() {
    const button = createElement('button', 'artist-filter-button artist-filter-all');
    button.type = 'button';
    const avatar = createElement('span', 'artist-filter-avatar');
    avatar.appendChild(createElement('span', 'artist-filter-fallback', '全'));
    button.append(avatar, createElement('span', 'artist-filter-label', '全部藝人'));
    button.addEventListener('click', () => {
      this.activeArtist = '';
      this.render();
    });
    return button;
  }


  installAuthorRail() {
    this.authorsExpanded = false;
    this.authorButtons = new Map();
    this.authorHeading = createElement('div', 'song-browser-section-heading song-browser-artist-heading');
    this.authorHeading.append(createElement('h3', '', '作者'));
    const actions = createElement('div', 'song-browser-heading-actions');
    this.showAllAuthorsButton = createElement('button', 'song-browser-show-all', '顯示所有作者');
    this.showAllAuthorsButton.type = 'button';
    this.showAllAuthorsButton.onclick = () => { this.authorsExpanded = !this.authorsExpanded; this.render(); };
    actions.append(this.showAllAuthorsButton);
    this.authorHeading.append(actions);
    this.authorShell = createElement('div', 'song-browser-rail-shell song-browser-artist-shell');
    this.authorRail = createElement('div', 'song-browser-artist-rail');
    this.authorRail.setAttribute('aria-label', '作者篩選');
    this.allAuthorsButton = this.createAuthorButton('', '全部作者');
    this.authorPrev = createRailButton('prev', '向左瀏覽作者', this.authorRail);
    this.authorNext = createRailButton('next', '向右瀏覽更多作者', this.authorRail);
    this.authorShell.append(this.allAuthorsButton, this.authorRail, this.authorPrev, this.authorNext);
    this.artistShell.after(this.authorHeading, this.authorShell);
    installRailDragScroll(this.authorRail);
    this.authorRail.addEventListener('scroll', () => this.syncRailControls(), { passive:true });
  }

  createAuthorButton(name, label = name, imageUrl = '') {
    const button = createElement('button', 'artist-filter-button' + (name ? '' : ' artist-filter-all'));
    button.type = 'button';
    const avatar = createElement('span', 'artist-filter-avatar');
    avatar.append(createElement('span', 'artist-filter-fallback', name ? artistInitial(label) : '全'));
    if (imageUrl) {
      const image = createElement('img', 'artist-filter-image');
      image.src = imageUrl;
      image.alt = '';
      image.loading = 'lazy';
      image.addEventListener('load', () => avatar.classList.add('has-image'));
      image.addEventListener('error', () => image.remove());
      avatar.append(image);
    }
    button.append(avatar, createElement('span', 'artist-filter-label', label));
    button.onclick = () => { this.activeAuthor = this.activeAuthor === name ? '' : name; this.render(); };
    return button;
  }

  rebuildAuthorNodes() {
    this.authorRail.innerHTML = '';
    this.authorButtons.clear();
    for (const profile of authorProfiles(this.works)) {
      const button = this.createAuthorButton(profile.key, profile.name, profile.avatar);
      this.authorButtons.set(profile.key, button);
      this.authorRail.append(button);
    }
  }

  updateAuthorSelection() {
    this.authorRail.classList.toggle('is-expanded', this.authorsExpanded);
    this.authorShell.classList.toggle('is-expanded', this.authorsExpanded);
    this.showAllAuthorsButton.textContent = this.authorsExpanded ? '顯示部分作者' : '顯示所有作者';
    this.showAllAuthorsButton.setAttribute('aria-expanded', String(this.authorsExpanded));
    for (const [name, button] of [['', this.allAuthorsButton], ...this.authorButtons]) {
      button.classList.toggle('active', this.activeAuthor === name);
      button.setAttribute('aria-pressed', String(this.activeAuthor === name));
    }
  }

  createArtistAvatar(artist) {
    const avatar = createElement('span', 'artist-filter-avatar');
    const fallback = createElement('span', 'artist-filter-fallback', artistInitial(artist));
    avatar.appendChild(fallback);
    const imageUrl = artistImageFromWorks(this.works, artist);
    if (imageUrl) {
      const image = document.createElement('img');
      image.className = 'artist-filter-image';
      image.src = imageUrl;
      image.alt = `${artist} 頭像`;
      image.loading = 'lazy';
      image.decoding = 'async';
      image.referrerPolicy = 'no-referrer';
      image.addEventListener('load', () => avatar.classList.add('has-image'));
      image.addEventListener('error', () => image.remove());
      avatar.appendChild(image);
    }
    return avatar;
  }

  rebuildArtistNodes() {
    this.artistRail.innerHTML = '';
    this.artistButtons.clear();
    for (const artist of collectArtists(this.works)) {
      const button = createElement('button', 'artist-filter-button');
      button.type = 'button';
      button.append(this.createArtistAvatar(artist), createElement('span', 'artist-filter-label', artist));
      button.addEventListener('click', () => {
        this.activeArtist = this.activeArtist === artist ? '' : artist;
        this.render();
      });
      this.artistButtons.set(artist, button);
      this.artistRail.appendChild(button);
    }
  }

  updateArtistSelection() {
    const allActive = !this.activeArtist;
    this.allArtistsButton.classList.toggle('active', allActive);
    this.allArtistsButton.setAttribute('aria-pressed', String(allActive));
    this.allArtistsButton.setAttribute('aria-label', allActive ? '目前顯示全部藝人' : '顯示全部藝人');

    for (const [artist, button] of this.artistButtons) {
      const active = this.activeArtist === artist;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
      button.setAttribute('aria-label', active ? `取消 ${artist} 篩選` : `只看 ${artist}`);
    }
  }

  createCover(work, extraClass = '') {
    const art = createElement('div', `song-card-art${extraClass ? ` ${extraClass}` : ''}`);
    const fallback = createElement('span', 'song-card-art-fallback', (work.name || 'TAB').trim().slice(0, 2).toUpperCase());
    art.appendChild(fallback);
    const createImage = src => {
      const image = document.createElement('img');
      image.className = 'song-card-art-image';
      image.src = src;
      image.alt = work.album ? `${work.album} 封面` : `${work.name || '曲譜'} 封面`;
      image.loading = 'lazy';
      image.decoding = 'async';
      image.referrerPolicy = 'no-referrer';
      image.addEventListener('load', () => art.classList.add('has-image'));
      return image;
    };
    if (work.cover) {
      const image = createImage(work.cover);
      // 封面網址失效時改用程式畫的藤蔓圖
      image.addEventListener('error', () => { image.remove(); attachVineCover(art, work, createImage); });
      art.appendChild(image);
    } else {
      attachVineCover(art, work, createImage);
    }
    return art;
  }

  createStyleBadges(work) {
    const badges = createElement('div', 'song-card-meta work-card-style-badges');
    const styles = [...new Set((work.arrangements || []).map(item => item.playStyle).filter(value => value === 'fingerstyle' || value === 'chord'))];
    if (!styles.length) styles.push('');
    styles.forEach(style => badges.appendChild(createElement('span', '', playStyleLabel(style))));
    return badges;
  }

  createArrangementRow(work, arrangement) {
    const row = createElement('div', 'work-card-arrangement');
    row.dataset.arrangementId = arrangement.arrangementId || '';
    row.dataset.author = arrangementAuthorKey(arrangement);
    const info = createElement('div', 'work-card-arrangement-info');
    const primary = createElement('div', 'work-card-arrangement-primary');
    const title = createElement('strong', 'work-card-arrangement-title', arrangement.arrangementName || work.name || '未命名曲譜');
    const difficulty = createElement('span', 'work-card-arrangement-difficulty', difficultyLabel(arrangement.difficulty));
    primary.append(title, difficulty);
    const meta = createElement('div', 'work-card-arrangement-meta', playStyleLabel(arrangement.playStyle));
    if (this.showAuthors) {
      if (arrangement.authorAvatar) {
        const image = createElement('img', 'work-card-author-avatar');
        image.src = arrangement.authorAvatar;
        image.alt = '';
        image.loading = 'lazy';
        image.addEventListener('error', () => image.remove());
        meta.append(image);
      }
      meta.append(document.createTextNode(` · ${arrangementAuthor(arrangement)}`));
    }
    info.append(primary, meta);
    const actions = createElement('div', 'work-card-arrangement-actions');
    this.renderArrangementActions?.({ work, arrangement, container: actions });
    row.append(info, actions);
    return row;
  }

  createFrontFace(work) {
    const front = createElement('div', 'work-card-face work-card-front');
    const body = createElement('div', 'song-card-body work-card-copy');
    const footer = createElement('div', 'work-card-front-footer');
    footer.append(createElement('p', 'song-card-artist', work.artist || '未知藝人'), this.createStyleBadges(work));
    body.append(
      createElement('h3', '', work.name || '未命名曲譜'),
      footer,
      createElement('p', 'work-card-flip-hint', `${work.arrangements?.length || 0} 個版本 · 點擊展開`)
    );
    front.append(this.createCover(work), body);
    return front;
  }

  createBackFace(work) {
    const back = createElement('div', 'work-card-face work-card-back');
    const summary = createElement('div', 'work-card-back-summary');
    const copy = createElement('div', 'work-card-back-copy');
    copy.append(
      createElement('h3', '', work.name || '未命名曲譜'),
      createElement('p', 'song-card-artist', work.artist || '未知藝人'),
      ...(this.renderWorkExtras?.(work, createElement) || [])
    );
    summary.append(this.createCover(work, 'work-card-back-art'), copy);

    const list = createElement('div', 'work-card-arrangements');
    (work.arrangements || []).forEach(arrangement => list.appendChild(this.createArrangementRow(work, arrangement)));
    back.append(summary, list);
    return back;
  }

  createWorkCard(work) {
    const expanded = this.expandedWorkId === work.workId;
    const card = createElement('article', 'song-card work-card');
    card.dataset.workId = work.workId || '';
    card.classList.toggle('is-expanded', expanded);
    card.setAttribute('aria-expanded', String(expanded));
    card.setAttribute('role', 'button');
    card.tabIndex = 0;
    const inner = createElement('div', 'work-card-inner');
    inner.append(this.createFrontFace(work), this.createBackFace(work));
    card.appendChild(inner);
    card.addEventListener('click', event => {
      if (event.target.closest('button,a,input,select,textarea,[role="menu"]')) return;
      this.toggleWork(work.workId);
    });
    card.addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      if (event.target.closest('button,a,input,select,textarea,[role="menu"]')) return;
      event.preventDefault();
      this.toggleWork(work.workId);
    });
    return card;
  }

  rebuildDataNodes() {
    this.container.innerHTML = '';
    this.workCards.clear();
    for (const work of this.works) {
      const card = this.createWorkCard(work);
      this.workCards.set(String(work.workId || ''), card);
      this.container.appendChild(card);
    }
    this.emptyState.textContent = this.emptyText;
    this.emptyState.className = 'empty-state';
    this.emptyState.hidden = true;
    this.container.appendChild(this.emptyState);
    this.rebuildArtistNodes();
    if (this.showAuthors) this.rebuildAuthorNodes();
  }

  updateRailButtons(rail, prev, next) {
    const hasOverflow = rail.scrollWidth - rail.clientWidth > 2;
    const items = [...rail.children].filter(item => item instanceof HTMLElement && !item.hidden);
    if (!hasOverflow || !items.length) {
      prev.hidden = true;
      next.hidden = true;
      return;
    }
    const railRect = rail.getBoundingClientRect();
    const firstRect = items[0].getBoundingClientRect();
    const lastRect = items.at(-1).getBoundingClientRect();
    const edgeTolerance = 1;
    prev.hidden = firstRect.left >= railRect.left - edgeTolerance;
    next.hidden = lastRect.right <= railRect.right + edgeTolerance;
  }

  syncRailControls() {
    if (this.railControlFrame !== null) return;
    this.railControlFrame = requestAnimationFrame(() => {
      this.railControlFrame = null;
      if (this.songsExpanded) {
        this.songPrev.hidden = true;
        this.songNext.hidden = true;
      } else {
        this.updateRailButtons(this.container, this.songPrev, this.songNext);
      }
      if (this.artistsExpanded) {
        this.artistPrev.hidden = true;
        this.artistNext.hidden = true;
      } else {
        this.updateRailButtons(this.artistRail, this.artistPrev, this.artistNext);
      }
      if (this.showAuthors) {
        if (this.authorsExpanded) { this.authorPrev.hidden = true; this.authorNext.hidden = true; }
        else this.updateRailButtons(this.authorRail, this.authorPrev, this.authorNext);
      }
    });
  }

  render() {
    this.songHeading.hidden = false;
    this.songShell.hidden = false;
    this.artistHeading.hidden = Boolean(this.errorText);
    this.artistShell.hidden = Boolean(this.errorText);
    if (this.showAuthors) {
      this.authorHeading.hidden = Boolean(this.errorText);
      this.authorShell.hidden = Boolean(this.errorText);
    }
    this.container.classList.toggle('is-expanded', this.songsExpanded);
    this.songShell.classList.toggle('is-expanded', this.songsExpanded);
    this.artistRail.classList.toggle('is-expanded', this.artistsExpanded);
    this.artistShell.classList.toggle('is-expanded', this.artistsExpanded);
    this.showAllButton.textContent = this.songsExpanded ? '顯示部分曲譜' : '顯示所有曲譜';
    this.showAllButton.setAttribute('aria-expanded', String(this.songsExpanded));
    this.showAllArtistsButton.textContent = this.artistsExpanded ? '顯示部分藝人' : '顯示所有藝人';
    this.showAllArtistsButton.setAttribute('aria-expanded', String(this.artistsExpanded));

    if (this.errorText) {
      this.emptyState.textContent = this.errorText;
      this.emptyState.className = 'empty-state song-browser-error';
      this.emptyState.hidden = false;
      if (!this.emptyState.isConnected) this.container.appendChild(this.emptyState);
      if (this.countElement) this.countElement.textContent = '';
      this.syncRailControls();
      return;
    }

    this.updateArtistSelection();
    if (this.showAuthors) this.updateAuthorSelection();
    const visibleIds = new Set(this.selectedWorks().map(work => String(work.workId || '')));
    for (const [workId, card] of this.workCards) {
      card.hidden = !visibleIds.has(workId);
      card.querySelectorAll('.work-card-arrangement').forEach(row => { row.hidden = Boolean(this.activeAuthor && row.dataset.author !== this.activeAuthor); });
    }
    this.emptyState.textContent = this.emptyText;
    this.emptyState.className = 'empty-state';
    this.emptyState.hidden = visibleIds.size > 0;
    if (!this.emptyState.isConnected) this.container.appendChild(this.emptyState);
    if (this.countElement) this.countElement.textContent = `${visibleIds.size} 首`;
    this.syncRailControls();
  }
}
