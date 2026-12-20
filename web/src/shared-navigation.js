export function installSidebarCollapse() {
  const side = document.querySelector('#sidebar, #studioSidebar');
  const brand = side?.querySelector('.desktop-brand, .brand-row');
  if (!side || !brand || brand.querySelector('.sidebar-collapse-toggle')) return;
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'sidebar-collapse-toggle';
  button.innerHTML = '<span></span><span></span><span></span>';
  brand.append(button);
  const media = matchMedia('(max-width: 1100px)');
  const key = 'ogt:sidebar-collapsed';
  let preference = false;
  try { preference = localStorage.getItem(key) === '1'; } catch {}
  function setCollapsed(collapsed) {
    document.documentElement.classList.toggle('ogt-sidebar-collapsed', collapsed);
    button.setAttribute('aria-expanded', String(!collapsed));
    button.setAttribute('aria-label', collapsed ? '展開側邊欄' : '收起側邊欄');
    button.title = button.getAttribute('aria-label');
    side.querySelectorAll('nav a, nav button').forEach(item => {
      if (!item.title) item.title = item.textContent.trim();
    });
  }
  button.addEventListener('click', () => {
    const next = !document.documentElement.classList.contains('ogt-sidebar-collapsed');
    preference = next;
    try { localStorage.setItem(key, next ? '1' : '0'); } catch {}
    setCollapsed(next);
  });
  media.addEventListener('change', () => setCollapsed(media.matches || preference));
  setCollapsed(media.matches || preference);
}
installSidebarCollapse();
