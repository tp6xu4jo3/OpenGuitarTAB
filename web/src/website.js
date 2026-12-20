import { startApplication } from './bootstrap.js';
import { dataSource } from './data/data-source.js';

const parentOrigin = new URLSearchParams(location.search).get('desktop');
if (window.parent !== window && /^http:\/\/127\.0\.0\.1:\d+$/.test(parentOrigin)) {
  const nav = document.querySelector('.primary-nav');
  for (const [page, label] of [['local', '本地樂譜庫'], ['studio', 'AI編譜']]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'nav-button';
    button.textContent = label;
    button.onclick = () => window.parent.postMessage('ogt:' + page, parentOrigin);
    nav.append(button);
  }
  window.parent.postMessage('ogt:ready', parentOrigin);
}
await startApplication(dataSource);
