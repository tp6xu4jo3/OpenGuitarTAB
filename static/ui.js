// Local SVGs keep the studio available without a network connection.
const studioIcons={
 folder:'<path d="M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
 volume:'<path d="M3 9h4l5-4v14l-5-4H3Zm12-1a6 6 0 0 1 0 8m3-11a10 10 0 0 1 0 14"/>',
 music:'<path d="M9 18V5l12-2v13M9 9l12-2"/><ellipse cx="6" cy="18" rx="3" ry="2.5"/><ellipse cx="18" cy="16" rx="3" ry="2.5"/>',
 upload:'<path d="M12 16V3m-5 5 5-5 5 5M4 15v5a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-5"/>',
 download:'<path d="M12 3v13m-5-5 5 5 5-5M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>',
 monitor:'<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8m-4-4v4"/>',
 piano:'<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 12v8m5-8v8m5-8v8M6 4v8h3V4m6 0v8h3V4"/>',
 play:'<path d="m9 5 11 7-11 7Z"/>',pause:'<path d="M9 5v14M15 5v14"/>',stop:'<rect x="6" y="6" width="12" height="12" rx="1"/>',
 wave:'<path d="M3 10v4m4-8v12m5-15v18m5-15v12m4-8v4"/>',
 eye:'<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
 headphones:'<path d="M4 14v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="12" width="4" height="8" rx="2"/><rect x="17" y="12" width="4" height="8" rx="2"/>',
 plus:'<path d="M12 5v14M5 12h14"/>',minus:'<path d="M5 12h14"/>',x:'<path d="m6 6 12 12M6 18 18 6"/>',
 expand:'<path d="M12 3v7m-4-3 4-4 4 4M12 21v-7m-4 3 4 4 4-4"/>',
 collapse:'<path d="M12 3v7m-4-4 4 4 4-4M12 21v-7m-4 4 4-4 4 4"/>',
 fit:'<path d="M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5M8 12h8"/>',
 refresh:'<path d="M20 7v5h-5M4 17v-5h5m-5 0a8 8 0 0 1 14-6l2 2m0 4a8 8 0 0 1-14 6l-2-2"/>',
 reset:'<path d="M3 4v6h6m-6 0a9 9 0 1 1 1 7"/>',undo:'<path d="m8 4-5 5 5 5m-5-5h10a7 7 0 0 1 0 14"/>',
 sliders:'<path d="M5 3v4m0 4v10m7-18v10m0 4v4m7-18v4m0 4v10"/><path d="M2 7h6m1 10h6m1-10h6"/>',
 select:'<path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5"/><rect x="7" y="7" width="10" height="10" rx="1"/>',
 'select-forward':'<path d="M4 4v16m4-8h12m-4-4 4 4-4 4M14 3h7v3m0 12v3h-7"/>',
 deselect:'<path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5M6 6l12 12M6 18l12-12"/>',
 save:'<path d="M5 3h12l4 4v14H3V3Z"/><path d="M7 3v6h10V3M7 21v-8h10v8"/>',
 check:'<path d="m5 12 4 4L19 6"/>',trash:'<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>',
 left:'<path d="m13 5-7 7 7 7m-7-7h14"/>',right:'<path d="m11 5 7 7-7 7m7-7H4"/>',
 flag:'<path d="M5 21V3m0 1h14l-3 4 3 4H5"/>',bookmark:'<path d="M6 3h12v18l-6-4-6 4Z"/>',
 align:'<path d="M3 3v18m4-15h13m-13 6h8m-8 6h13"/>',bass:'<path d="M5 4h14M5 10h14M5 16h8"/><circle cx="17" cy="18" r="3"/>',
 chord:'<path d="M4 4h16M4 10h16M4 16h16M8 4v16m8-16v16"/><circle cx="8" cy="10" r="2"/><circle cx="16" cy="16" r="2"/>',
 loader:'<path d="M21 12a9 9 0 1 1-9-9"/>'
};
function studioIcon(name){const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 24 24');svg.setAttribute('aria-hidden','true');svg.classList.add('icon');if(name==='loader')svg.classList.add('spinning');svg.innerHTML=studioIcons[name]||studioIcons.music;return svg;}
function setControl(element,label,name=element.dataset.icon){const span=document.createElement('span');span.textContent=label;if(element.classList.contains('icon-button'))span.className='sr-only';element.replaceChildren(studioIcon(name),span);element.setAttribute('aria-label',element.dataset.label||label);if(label)element.title=element.dataset.label||label;}
document.querySelectorAll('[data-icon]').forEach(element=>setControl(element,element.textContent.trim()));
function showSidebarPanel(id){
 const changing=document.getElementById(id).hidden;
 for(const tab of document.querySelectorAll('[data-sidebar-panel]')){
  const active=tab.dataset.sidebarPanel===id;
  tab.setAttribute('aria-selected',String(active));tab.tabIndex=active?0:-1;
  document.getElementById(tab.dataset.sidebarPanel).hidden=!active;
 }
 if(changing)document.getElementById('sidebarScroll').scrollTop=0;
}
const sidebarTabs=[...document.querySelectorAll('[data-sidebar-panel]')];
for(const tab of sidebarTabs){
 tab.addEventListener('click',()=>showSidebarPanel(tab.dataset.sidebarPanel));
 tab.addEventListener('keydown',e=>{
  if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
  e.preventDefault();const index=sidebarTabs.indexOf(tab);
  const next=e.key==='Home'?0:e.key==='End'?sidebarTabs.length-1:(index+(e.key==='ArrowRight'?1:-1)+sidebarTabs.length)%sidebarTabs.length;
  sidebarTabs[next].focus();showSidebarPanel(sidebarTabs[next].dataset.sidebarPanel);
 });
}
const sidebarMedia=window.matchMedia('(max-width: 900px)');
const exportTabs=[...document.querySelectorAll('[data-export-panel]')];
function showExportPanel(id){
 for(const tab of exportTabs){
  const active=tab.dataset.exportPanel===id;
  tab.setAttribute('aria-selected',String(active));tab.tabIndex=active?0:-1;
  document.getElementById(tab.dataset.exportPanel).hidden=!active;
 }
}
for(const tab of exportTabs){
 tab.addEventListener('click',()=>showExportPanel(tab.dataset.exportPanel));
 tab.addEventListener('keydown',e=>{
  if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
  e.preventDefault();const index=exportTabs.indexOf(tab);
  const next=e.key==='Home'?0:e.key==='End'?exportTabs.length-1:(index+(e.key==='ArrowRight'?1:-1)+exportTabs.length)%exportTabs.length;
  exportTabs[next].focus();showExportPanel(exportTabs[next].dataset.exportPanel);
 });
}
function toggleSidebar(open){
 const sidebar=document.getElementById('studioSidebar'),main=document.getElementById('studioMain');
 open=Boolean(open&&sidebarMedia.matches);
 document.body.classList.toggle('tools-open',open);
 document.getElementById('openTools').setAttribute('aria-expanded',String(open));
 document.getElementById('sidebarBackdrop').hidden=!open;
 sidebar.inert=sidebarMedia.matches&&!open;main.inert=open;
 if(open){sidebar.setAttribute('role','dialog');sidebar.setAttribute('aria-modal','true');document.getElementById('closeTools').focus();}
 else{sidebar.removeAttribute('role');sidebar.removeAttribute('aria-modal');}
}
document.getElementById('openTools').onclick=()=>toggleSidebar(true);
function closeSidebar(){toggleSidebar(false);document.getElementById('openTools').focus();}
document.getElementById('closeTools').onclick=closeSidebar;
document.getElementById('sidebarBackdrop').onclick=closeSidebar;
sidebarMedia.addEventListener('change',()=>toggleSidebar(false));toggleSidebar(false);
window.addEventListener('keydown',e=>{
 if(!document.body.classList.contains('tools-open')||document.querySelector('dialog[open]'))return;
 if(e.key==='Escape'){e.preventDefault();closeSidebar();return;}
 if(e.key!=='Tab')return;
 const available=[...document.getElementById('studioSidebar').querySelectorAll('button,a[href],input,select,summary,[tabindex="0"]')].filter(el=>!el.disabled&&!el.closest('[hidden]')&&el.getClientRects().length);
 const first=available[0],last=available.at(-1);
 if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}
 else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}
});
