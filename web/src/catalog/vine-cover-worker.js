// 背景執行緒：畫藤蔓封面，回傳 PNG Blob（只存在記憶體）。
import { renderVineCover } from './vine-cover-render.js';

self.onmessage = async event => {
  const { id, key, size } = event.data;
  try {
    const pixels = renderVineCover(key, size);
    const canvas = new OffscreenCanvas(size, size);
    canvas.getContext('2d').putImageData(new ImageData(pixels, size, size), 0, 0);
    const blob = await canvas.convertToBlob({ type: 'image/png' });
    self.postMessage({ id, blob });
  } catch (error) {
    self.postMessage({ id, error: String(error?.message || error) });
  }
};
