// 綠色藤蔓封面：沒有封面的曲譜卡用程式即時畫一張（不產生圖片檔）。
// 同一個 key（藝人｜曲名）永遠畫出同一張。在 Worker 裡執行，也能在主執行緒備援執行。

const COLORS = [
  [1, 26, 20],
  [4, 67, 40],
  [6, 115, 55],
  [7, 166, 63],
  [49, 197, 34],
  [126, 227, 54]
];
const BASE_BG = [20, 20, 18];
const GLOW_BG = [35, 34, 31];

// 字串 → 32 位元種子（FNV-1a），再用 sfc32 產生可重現的亂數
function hashKey(key) {
  let h1 = 0x811c9dc5, h2 = 0x9e3779b9, h3 = 0x85ebca6b, h4 = 0xc2b2ae35;
  for (const char of String(key)) {
    const code = char.codePointAt(0);
    h1 = Math.imul(h1 ^ code, 16777619);
    h2 = Math.imul(h2 ^ code, 2246822507);
    h3 = Math.imul(h3 ^ code, 3266489909);
    h4 = Math.imul(h4 ^ code, 668265263);
  }
  return [h1 >>> 0, h2 >>> 0, h3 >>> 0, h4 >>> 0];
}

function createRng(key) {
  let [a, b, c, d] = hashKey(key);
  const next = () => {
    a >>>= 0; b >>>= 0; c >>>= 0; d >>>= 0;
    const t = (a + b | 0) + d | 0;
    d = d + 1 | 0;
    a = b ^ b >>> 9;
    b = c + (c << 3) | 0;
    c = c << 21 | c >>> 11;
    c = c + t | 0;
    return (t >>> 0) / 4294967296;
  };
  for (let i = 0; i < 12; i++) next();
  let spare = null;
  return {
    random: next,
    uniform: (low, high) => low + (high - low) * next(),
    choice: values => values[Math.floor(next() * values.length)],
    normal() {
      if (spare !== null) { const value = spare; spare = null; return value; }
      const u = Math.max(next(), 1e-12), v = next();
      const radius = Math.sqrt(-2 * Math.log(u));
      spare = radius * Math.sin(2 * Math.PI * v);
      return radius * Math.cos(2 * Math.PI * v);
    }
  };
}

const hill = (x, center, radius) => Math.exp(-(((x - center) / radius) ** 2));

function smoothUnion(a, b, radius) {
  const blend = Math.max(radius - Math.abs(a - b), 0) / radius;
  return Math.min(a, b) - 0.25 * radius * blend * blend;
}

// 兩端斜率為零、中間拱起或下凹的水平主曲線（回傳距離場函式）
function horizontalCurve(level, center, amount) {
  const ratio = (1 - center) / center;
  return (x, y) => {
    const progress = x * ratio / (1 + (ratio - 1) * x);
    const s = Math.sin(Math.PI * progress);
    return y - level - amount * s * s;
  };
}

export function renderVineCover(key, size = 320) {
  const rng = createRng(key);
  const n = size * 2;
  const count = n * n;
  const red = new Float32Array(count), green = new Float32Array(count), blue = new Float32Array(count);
  const X = new Float32Array(n), Y = new Float32Array(n);
  for (let i = 0; i < n; i++) X[i] = Y[i] = i / (n - 1);

  // 1. 炭灰色微光背景
  const glowX = rng.random(), glowY = rng.random();
  for (let row = 0; row < n; row++) {
    const gy = hill(Y[row], glowY, 0.86);
    for (let col = 0; col < n; col++) {
      const glow = hill(X[col], glowX, 0.76) * gy, i = row * n + col;
      red[i] = BASE_BG[0] + glow * GLOW_BG[0];
      green[i] = BASE_BG[1] + glow * GLOW_BG[1];
      blue[i] = BASE_BG[2] + glow * GLOW_BG[2];
    }
  }

  // 2. 隨機翻轉方向
  if (rng.random() < 0.5) Y.reverse();
  if (rng.random() < 0.5) X.reverse();

  // 3. 斜向主藤（只隨列變化）與兩條水平弧線
  const rise = rng.uniform(0.28, 0.44), pivot = rng.uniform(0.34, 0.65), side = rng.uniform(0.38, 0.68);
  const steep = rng.uniform(0.17, 0.28), phase = rng.uniform(0, 6.28);
  const trunk = new Float32Array(n);
  for (let row = 0; row < n; row++) trunk[row] = side - rise * Math.tanh((Y[row] - pivot) / steep) + 0.075 * Math.sin(7 * Y[row] + phase);
  const slope = new Float32Array(n);
  for (let row = 0; row < n; row++) {
    const g = row === 0 ? trunk[1] - trunk[0] : row === n - 1 ? trunk[n - 1] - trunk[n - 2] : (trunk[row + 1] - trunk[row - 1]) / 2;
    slope[row] = 1 / Math.sqrt(1 + 0.45 * g * g * n * n);
  }

  const crest = rng.uniform(0.31, 0.69);
  const other = crest < 0.5 ? rng.uniform(0.54, 0.72) : rng.uniform(0.28, 0.46);
  const upperFn = horizontalCurve(rng.uniform(0.17, 0.34), crest, rng.uniform(0.12, 0.23));
  const lowerFn = horizontalCurve(rng.uniform(0.64, 0.83), other, rng.uniform(-0.22, 0.12));
  const bend = rng.uniform(-0.12, 0.12);

  const dx = new Float32Array(count), upper = new Float32Array(count), lower = new Float32Array(count);
  for (let row = 0; row < n; row++) {
    const y = Y[row];
    for (let col = 0; col < n; col++) {
      const x = X[col], i = row * n + col, s = Math.sin(Math.PI * x);
      dx[i] = (x - trunk[row]) * slope[row];
      upper[i] = upperFn(x, y);
      lower[i] = lowerFn(x, y) + bend * Math.sin(2 * Math.PI * x) * s * s;
    }
  }

  // 單層上色：外側壓暗成投影，再以次像素抗鋸齒覆蓋
  function paint(distance, tone, shadow) {
    for (let row = 0; row < n; row++) {
      const y = Y[row];
      for (let col = 0; col < n; col++) {
        const i = row * n + col, x = X[col];
        const d = distance(i, x, y);
        const mask = 1 - shadow * Math.exp(-Math.max(d, 0) / 0.032);
        let r = red[i] * mask, g = green[i] * mask, b = blue[i] * mask;
        const coverage = 0.5 - d * n;
        if (coverage > 0) {
          const amount = coverage > 1 ? 1 : coverage;
          const light = Math.min(Math.max(tone(i, x, y), 0), COLORS.length - 1.001);
          const index = light | 0, f = light - index, lo = COLORS[index], hi = COLORS[index + 1];
          r += amount * (lo[0] + (hi[0] - lo[0]) * f - r);
          g += amount * (lo[1] + (hi[1] - lo[1]) * f - g);
          b += amount * (lo[2] + (hi[2] - lo[2]) * f - b);
        }
        red[i] = r; green[i] = g; blue[i] = b;
      }
    }
  }

  // 4. 底藤：三條主線平滑聯集，依留白比例外擴
  const back = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    back[i] = smoothUnion(smoothUnion(Math.abs(dx[i]) - 0.31, Math.abs(upper[i] - 0.15) - 0.21, 0.18), Math.abs(lower[i] - 0.05) - 0.19, 0.15);
  }
  const target = rng.uniform(0.055, 0.085);
  const sample = [];
  for (let row = 0; row < n; row += 6) for (let col = 0; col < n; col += 6) sample.push(back[row * n + col]);
  sample.sort((a, b) => a - b);
  const position = (1 - target) * (sample.length - 1), low = Math.floor(position);
  const limit = sample[low] + (sample[Math.min(low + 1, sample.length - 1)] - sample[low]) * (position - low);
  const grow = Math.max(0, limit);
  paint((i) => back[i] - grow, (i, x, y) => 0.36 + 0.86 * hill(y, 0.39, 0.48) + 0.55 * hill(x, 0.72, 0.38), 0.20);

  // 5. 深層背景弧藤
  const rearFn = horizontalCurve(rng.uniform(0.39, 0.51), rng.uniform(0.32, 0.67), rng.uniform(-0.15, 0.17));
  paint((i, x, y) => Math.abs(rearFn(x, y)) - 0.135, (i, x, y) => 0.64 + 1.78 * hill(x, 0.40, 0.41) - 3 * rearFn(x, y), 0.46);

  // 6. 上下主藤兩組（側藤先畫、主藤再蓋上去）
  const branches = rng.random() < 0.5 ? [upper, lower] : [lower, upper];
  branches.forEach((branch, index) => {
    const main = rng.uniform(0.21, 0.79);
    const offset = index === 0 ? rng.uniform(-0.16, -0.04) : rng.uniform(0.08, 0.21);
    const shiftCenter = rng.uniform(0.25, 0.78), crossCenter = rng.uniform(0.25, 0.77);
    const arm = (i, y) => dx[i] - offset - 0.083 * hill(y, shiftCenter, 0.29);
    const cross = y => hill(y, crossCenter, 0.34);
    paint((i, x, y) => Math.abs(arm(i, y)) - 0.145, (i, x, y) => 0.78 + 1.88 * cross(y) - 3.5 * arm(i, y), 0.42);

    const wobble = rng.random();
    const stem = (i, y) => arm(i, y) + 0.023 + 0.047 * Math.cos(5 * y + wobble);
    paint((i, x, y) => Math.abs(stem(i, y)) - 0.084, (i, x, y) => 1.17 + 2.01 * cross(y) - 4.6 * stem(i, y), 0.22);

    const turnCenter = rng.uniform(0.28, 0.74);
    const turn = y => Math.tanh((y - turnCenter) / 0.28);
    const accent = (i, y) => arm(i, y) - 0.024 - 0.060 * turn(y);
    paint((i, x, y) => Math.abs(accent(i, y)) - 0.056 * turn(y) ** 2 + 0.0012, (i, x, y) => 2.02 + 2.14 * cross(y) - 4.3 * accent(i, y), 0.13);

    const glowCenter = rng.uniform(0.04, 0.52);
    const glow = x => hill(x, glowCenter, 0.40);
    const baseWidth = rng.uniform(0.097, 0.124);
    paint((i, x) => Math.abs(branch[i]) - (baseWidth + 0.036 * hill(x, main, 0.32)),
      (i, x, y) => 0.47 + 1.36 * glow(x) + 0.94 * cross(y) - 3.8 * branch[i], 0.47);

    const split = rng.uniform(0.26, 0.74);
    const direction = rng.choice([-1, 1]);
    const fan = x => direction * Math.tanh((x - split) / 0.26);
    const shoulder = (i, x) => branch[i] + 0.037 - 0.039 * fan(x);
    paint((i, x) => Math.abs(shoulder(i, x)) - 0.071, (i, x, y) => 1.02 + 1.82 * glow(x) + 0.93 * cross(y) - 5.6 * shoulder(i, x), 0.18);

    const pinch = rng.uniform(0.34, 0.73);
    const lightCenter = rng.uniform(0.01, 0.27);
    const face = (i, x) => branch[i] + 0.013 + 0.051 * fan(x);
    paint((i, x) => Math.abs(face(i, x)) - 0.058 * Math.tanh((x - pinch) / 0.29) ** 2 + 0.0012,
      (i, x, y) => 1.57 + 3.06 * hill(x, lightCenter, 0.35) + 2.01 * hill(y, 0.53, 0.27) * hill(x, 0.74, 0.32) - 5.1 * face(i, x), 0.12);
  });

  // 7. 細微雜訊，2×2 平均縮回目標尺寸
  const pixels = new Uint8ClampedArray(size * size * 4);
  for (let row = 0; row < n; row++) {
    for (let col = 0; col < n; col++) {
      const noise = 0.85 * rng.normal(), i = row * n + col;
      red[i] += noise; green[i] += noise; blue[i] += noise;
    }
  }
  for (let row = 0; row < size; row++) {
    for (let col = 0; col < size; col++) {
      const a = 2 * row * n + 2 * col, b = a + n, o = (row * size + col) * 4;
      pixels[o] = (red[a] + red[a + 1] + red[b] + red[b + 1]) / 4 + 0.5;
      pixels[o + 1] = (green[a] + green[a + 1] + green[b] + green[b + 1]) / 4 + 0.5;
      pixels[o + 2] = (blue[a] + blue[a + 1] + blue[b] + blue[b + 1]) / 4 + 0.5;
      pixels[o + 3] = 255;
    }
  }
  return pixels;
}
