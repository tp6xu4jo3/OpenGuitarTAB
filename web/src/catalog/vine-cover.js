// 沒有封面的曲譜卡：用程式畫的藤蔓圖（不產生圖片檔、不經過伺服器）。
// 封面在背景 Worker 裡畫，結果以 blob: 網址快取在記憶體；同一首歌共用同一張。
const SIZE = 320;
const cache = new Map();      // key -> Promise<string>
const pending = new Map();    // id -> { resolve, reject }
const POOL_SIZE = Math.max(1, Math.min(4, Math.floor((globalThis.navigator?.hardwareConcurrency || 4) / 2)));
const workers = [];
let workerFailed = false;
let nextId = 0;
let turn = 0;

export function vineCoverKey(work) {
  return `${String(work?.artist || '').trim()}|${String(work?.name || '').trim()}`;
}

// 幾個背景執行緒輪流畫，多張封面可以同時進行
function pickWorker() {
  if (workerFailed) return null;
  if (workers.length < POOL_SIZE) {
    const created = startWorker();
    if (created) workers.push(created);
  }
  if (!workers.length) return null;
  turn = (turn + 1) % workers.length;
  return workers[turn];
}

function startWorker() {
  let worker = null;
  try {
    if (typeof Worker === 'undefined' || typeof OffscreenCanvas === 'undefined') throw new Error('unsupported');
    worker = new Worker(new URL('./vine-cover-worker.js', import.meta.url), { type: 'module' });
    worker.onmessage = event => {
      const { id, blob, error } = event.data;
      const request = pending.get(id);
      pending.delete(id);
      if (!request) return;
      if (blob) request.resolve(URL.createObjectURL(blob));
      else request.reject(new Error(error || 'cover failed'));
    };
    worker.onerror = () => {
      workerFailed = true;
      workers.length = 0;
      for (const request of pending.values()) request.reject(new Error('worker failed'));
      pending.clear();
    };
  } catch {
    workerFailed = true;
    worker = null;
  }
  return worker;
}

async function renderOnMainThread(key) {
  const { renderVineCover } = await import('./vine-cover-render.js');
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = SIZE;
  canvas.getContext('2d').putImageData(new ImageData(renderVineCover(key, SIZE), SIZE, SIZE), 0, 0);
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  return URL.createObjectURL(blob);
}

export function vineCoverUrl(key) {
  if (!cache.has(key)) {
    const worker = pickWorker();
    const job = worker
      ? new Promise((resolve, reject) => {
        const id = ++nextId;
        pending.set(id, { resolve, reject });
        worker.postMessage({ id, key, size: SIZE });
      }).catch(() => renderOnMainThread(key))
      : renderOnMainThread(key);
    cache.set(key, job);
  }
  return cache.get(key);
}

// 卡片進入畫面時才開始畫，先看到的先畫
let observer = null;
const targets = new WeakMap();

function observe(element, start) {
  if (typeof IntersectionObserver === 'undefined') { start(); return; }
  if (!observer) {
    observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        targets.get(entry.target)?.();
        targets.delete(entry.target);
      }
    }, { rootMargin: '200px' });
  }
  targets.set(element, start);
  observer.observe(element);
}

export function attachVineCover(art, work, createImage) {
  const key = vineCoverKey(work);
  observe(art, () => {
    vineCoverUrl(key).then(url => {
      const image = createImage(url);
      image.classList.add('is-generated-cover');
      art.appendChild(image);
    }).catch(error => console.warn('藤蔓封面產生失敗', error));
  });
}
