'use strict';
(() => {
  const data = window.OGT_LICENSES;
  const $ = id => document.getElementById(id);
  const el = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children);
    return node;
  };

  // Both distributions render the same introduction, layout and privacy policy.
  $('aboutIntro').append(
    el('h2', { textContent: '關於 OpenGuitarTAB' }),
    el('p', { textContent: 'OpenGuitarTAB 是吉他 TAB 譜的編輯器與曲庫，提供網站與 Windows 電腦程式；OpenGuitarTAB AI 是電腦程式的 AI 編譜功能，把鋼琴錄音轉成吉他 TAB，只支援鋼琴獨奏音源。' }),
    el('p', { textContent: '本專案以學術研究為目的，探索 AI 音樂轉譜與吉他編配。可免費使用，限個人非商業使用與學術研究。' })
  );

  // 分頁
  const tabs = [$('tabLicense'), $('tabPrivacy')];
  function select(tab) {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute('aria-selected', String(on));
      t.tabIndex = on ? 0 : -1;
      $(t.getAttribute('aria-controls')).hidden = !on;
    }
    history.replaceState(null, '', tab === tabs[1] ? '#privacy' : '#license');
  }
  tabs.forEach((tab, i) => {
    tab.onclick = () => select(tab);
    tab.onkeydown = e => {
      if (['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) {
        e.preventDefault();
        const next = e.key === 'Home' ? tabs[0] : e.key === 'End' ? tabs[1] : tabs[(i + 1) % 2];
        select(next); next.focus();
      }
    };
  });
  if (location.hash === '#privacy') select(tabs[1]);
  window.addEventListener('hashchange', () => select(location.hash === '#privacy' ? tabs[1] : tabs[0]));

  // 隱私權：與網站 /privacy.html 共用同一份內容
  (async () => {
    const panel = $('panelPrivacy');
    try {
      const response = await fetch('/privacy.html', { cache: 'no-store' });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const html = await response.text();
      const main = new DOMParser().parseFromString(html, 'text/html').getElementById('privacy');
      if (!main) throw new Error('找不到隱私權政策內容');
      main.querySelector('.back')?.remove();
      main.querySelector('h1')?.replaceWith(el('h2', { textContent: main.querySelector('h1').textContent }));
      if (panel.dataset.library) for (const code of main.querySelectorAll('[data-ogt-library]')) code.textContent = panel.dataset.library;
      for (const link of main.querySelectorAll('a[href^="http"]')) { link.target = '_blank'; link.rel = 'noopener'; }
      panel.replaceChildren(...main.childNodes);
    } catch (error) {
      panel.replaceChildren(el('p', { textContent: '無法載入隱私權政策。' }), el('a', { href: '/privacy.html', textContent: '直接查看隱私權政策' }));
    }
  })();

  // 授權全文檢視
  async function show(name) {
    $('viewerTitle').textContent = name;
    $('viewerText').textContent = '載入中…';
    $('viewerText').scrollTop = 0;
    $('viewer').showModal();
    try {
      if (data?.texts?.[name]) $('viewerText').textContent = data.texts[name];
      else if (name === 'LICENSE') {
        const response = await fetch('./assets/LICENSE.txt');
        if (!response.ok) throw new Error('LICENSE_NOT_AVAILABLE');
        $('viewerText').textContent = await response.text();
      } else $('viewerText').textContent = '找不到授權全文';
    } catch { $('viewerText').textContent = '無法載入授權全文，請稍後再試。'; }
  }
  $('viewerClose').onclick = () => $('viewer').close();

  $('ownLicense').append('條款見 ', el('a', { href: data ? '#' : './assets/LICENSE.txt', textContent: 'LICENSE', onclick: e => { e.preventDefault(); show('LICENSE'); } }), '。 ');
  if (!data) {
    $('licenseIntro').textContent = '網站前端使用原生 HTML、CSS、JavaScript 與瀏覽器 API，未引入第三方 JavaScript 函式庫；伺服器端亦未宣告第三方 npm 套件。';
    return;
  }
  $('licenseIntro').textContent = data.intro.split('\n\n')[1] || '';

  for (const section of data.sections) {
    const rows = section.items.map(item => {
      const files = el('div', { className: 'files' },
        ...item.files.map(f => el('button', { type: 'button', textContent: f.split('/').pop(), onclick: () => show(f) })),
        ...item.links.map(l => el('a', { href: l.url, target: '_blank', rel: 'noopener', textContent: l.label + ' ↗' })));
      return el('tr', {}, el('td', { textContent: item.name }), el('td', { textContent: item.version }),
        el('td', { textContent: item.way }), el('td', { textContent: item.licence }), el('td', {}, files));
    });
    const head = el('tr', {}, ...['元件', '版本', '方式', '授權', '全文'].map(t => el('th', { textContent: t })));
    $('licenseSections').append(el('h3', { textContent: section.title }),
      el('div', { className: 'table-wrap' }, el('table', {}, el('thead', {}, head), el('tbody', {}, ...rows))));
  }

  // 其餘段落（GPL 原始碼、服務、說明）：簡易 Markdown
  const inline = text => {
    const span = document.createElement('span');
    const pattern = /\*\*([^*]+)\*\*|\[([^\]]+)\]\(([^)]+)\)|`([^`]+)`/g;
    let last = 0, m;
    while ((m = pattern.exec(text))) {
      span.append(text.slice(last, m.index));
      if (m[1]) span.append(el('strong', { textContent: m[1] }));
      else if (m[2]) {
        const url = m[3];
        if (url.startsWith('licenses/')) span.append(el('a', { href: '#', textContent: m[2], onclick: e => { e.preventDefault(); show(url.slice(9)); } }));
        else span.append(el('a', { href: url, target: '_blank', rel: 'noopener', textContent: m[2] }));
      } else span.append(el('code', { textContent: m[4] }));
      last = pattern.lastIndex;
    }
    span.append(text.slice(last));
    return span;
  };
  let list = null;
  for (const line of data.notes.split('\n')) {
    if (line.startsWith('- ')) {
      if (!list) { list = el('ul'); $('licenseNotes').append(list); }
      list.append(el('li', {}, inline(line.slice(2))));
      continue;
    }
    list = null;
    if (line.startsWith('## ')) $('licenseNotes').append(el('h2', { textContent: line.slice(3) }));
    else if (line.trim()) $('licenseNotes').append(el('p', {}, inline(line)));
  }
})();
