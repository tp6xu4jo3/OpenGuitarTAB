export const SAMPLE_DURATION_SECONDS = 3;
export const SAMPLE_ATTACK_PREROLL_SECONDS = 0.02;
export const SAMPLE_FRETS_BY_STRING = Object.freeze([
  Object.freeze([0, 1, 3, 5, 7, 8, 10]),
  Object.freeze([0, 3, 5, 6, 8, 10]),
  Object.freeze([0, 1, 2, 4, 5, 7, 9, 10]),
  Object.freeze([0, 2, 3, 5, 7, 9, 10]),
  Object.freeze([0, 2, 3, 5, 7, 8, 10]),
  Object.freeze([0, 1, 3, 5, 7, 8, 10])
]);
const SAMPLE_START_INDEX = SAMPLE_FRETS_BY_STRING.map((_, index) =>
  SAMPLE_FRETS_BY_STRING.slice(0, index).reduce((sum, frets) => sum + frets.length, 0)
);
export const SAMPLE_COUNT = SAMPLE_FRETS_BY_STRING.reduce((sum, frets) => sum + frets.length, 0);
export const SAMPLE_BANK_URL = new URL('../../assets/audio/guitar-samples.m4a?rev=20260929b', import.meta.url).href;
const MIN_BANK_DURATION = SAMPLE_COUNT * SAMPLE_DURATION_SECONDS - 0.05;

function clamp(value, min, max) { return Math.min(max, Math.max(min, value)); }

export function samplePlanForTab(stringIndex, fret, { capo = 0 } = {}) {
  const string = clamp(Math.round(Number(stringIndex) || 0), 0, SAMPLE_FRETS_BY_STRING.length - 1);
  const cleanFret = clamp(Number(fret) || 0, 0, 36);
  const soundingFret = cleanFret + clamp(Number(capo) || 0, 0, 12);
  const anchors = SAMPLE_FRETS_BY_STRING[string];
  let anchorIndex = 0;
  let distance = Math.abs(soundingFret - anchors[0]);
  for (let index = 1; index < anchors.length; index++) {
    const nextDistance = Math.abs(soundingFret - anchors[index]);
    if (nextDistance < distance) {
      anchorIndex = index;
      distance = nextDistance;
    }
  }
  const anchorFret = anchors[anchorIndex];
  const sampleIndex = SAMPLE_START_INDEX[string] + anchorIndex;
  const semitoneShift = soundingFret - anchorFret;
  return {
    stringIndex: string,
    fret: cleanFret,
    soundingFret,
    anchorFret,
    sampleIndex,
    offsetSeconds: sampleIndex * SAMPLE_DURATION_SECONDS,
    semitoneShift,
    playbackRate: Math.pow(2, semitoneShift / 12)
  };
}

export class RecordedGuitarSampleBank {
  constructor() {
    this.buffer = null;
    this.bytes = null;
    this.fetchPromise = null;
    this.decodePromise = null;
    this.bodyLevels = new Map();
    this.referenceBuffer = null;
    this.referenceRms = 0;
  }

  sampleRms(offsetSeconds, playbackRate = 1) {
    let square = 0, count = 0;
    const start = Math.round(offsetSeconds * this.buffer.sampleRate);
    const end = Math.min(this.buffer.length, start + Math.round(0.08 * playbackRate * this.buffer.sampleRate));
    for (let channel = 0; channel < this.buffer.numberOfChannels; channel++) {
      const samples = this.buffer.getChannelData(channel);
      for (let index = start; index < end; index++) {
        square += samples[index] * samples[index];
        count++;
      }
    }
    return Math.sqrt(square / Math.max(1, count));
  }

  bodyArticulation(plan, skipSeconds) {
    if (this.referenceBuffer !== this.buffer) {
      // One shared recorded-bank reference, not each fret's own loudness.
      // The median preserves the bank's typical level without letting an
      // unusually loud/quiet recording bias every other string.
      const levels = Array.from({ length: SAMPLE_COUNT }, (_, index) =>
        this.sampleRms(index * SAMPLE_DURATION_SECONDS + SAMPLE_ATTACK_PREROLL_SECONDS + 0.025)
      ).filter(level => level > 0).sort((a, b) => a - b);
      const middle = Math.floor(levels.length / 2);
      this.referenceRms = levels.length ? levels[middle] : 0;
      if (levels.length && levels.length % 2 === 0) this.referenceRms = (levels[middle - 1] + levels[middle]) / 2;
      this.referenceBuffer = this.buffer;
      this.bodyLevels.clear();
    }
    const key = `${plan.sampleIndex}:${skipSeconds}:${plan.playbackRate}`;
    if (this.bodyLevels.has(key)) return this.bodyLevels.get(key);
    // Compare the audible window after the soft attack, not its earlier,
    // louder leading edge (especially important for fast-decaying samples).
    const body = this.sampleRms(plan.offsetSeconds + skipSeconds + 0.025 * plan.playbackRate, plan.playbackRate);
    // Keep the requested late body: never fall back into the pick transient.
    // Bound gain to 30 dB and bound the entire remaining segment's peak, so
    // normalising fast-decaying recordings cannot create an amplified spike.
    let peak = 0;
    const bodyStart = Math.round((plan.offsetSeconds + skipSeconds) * this.buffer.sampleRate);
    const bodyEnd = Math.min(this.buffer.length, Math.floor((plan.offsetSeconds + SAMPLE_DURATION_SECONDS) * this.buffer.sampleRate));
    for (let channel = 0; channel < this.buffer.numberOfChannels; channel++) {
      const samples = this.buffer.getChannelData(channel);
      for (let index = bodyStart; index < bodyEnd; index++) peak = Math.max(peak, Math.abs(samples[index]));
    }
    const compensation = Math.min(this.referenceRms / Math.max(0.0001, body), 32, 0.95 / Math.max(0.0001, peak));
    const articulation = { skipSeconds, compensation };
    this.bodyLevels.set(key, articulation);
    return articulation;
  }

  preload() {
    if (this.buffer || this.bytes) return Promise.resolve(true);
    if (this.fetchPromise) return this.fetchPromise;
    if (typeof fetch !== 'function') return Promise.resolve(false);
    this.fetchPromise = fetch(SAMPLE_BANK_URL, { cache: 'force-cache' })
      .then(response => {
        if (!response.ok) throw new Error(`sample bank request failed: ${response.status}`);
        return response.arrayBuffer();
      })
      .then(bytes => { this.bytes = bytes; return true; })
      .catch(error => {
        this.fetchPromise = null;
        console.error('Recorded guitar sample bank failed to preload.', error);
        return false;
      });
    return this.fetchPromise;
  }

  async decode(context) {
    if (this.buffer) return true;
    if (this.decodePromise) return this.decodePromise;
    if (!await this.preload() || !this.bytes) return false;
    if (this.decodePromise) return this.decodePromise;
    const encoded = this.bytes.slice(0);
    this.decodePromise = context.decodeAudioData(encoded)
      .catch(async error => {
        // Desktop browsers without an AAC decoder can use the same bank as Opus.
        if (!globalThis.document?.querySelector('meta[name="ogt-audio-alternate"]')) throw error;
        const response = await fetch(new URL('../../assets/audio/guitar-samples.ogg', import.meta.url));
        if (!response.ok) throw error;
        return context.decodeAudioData(await response.arrayBuffer());
      })
      .then(buffer => {
        if (buffer.duration < MIN_BANK_DURATION) {
          throw new Error(`sample bank is too short: ${buffer.duration.toFixed(3)}s`);
        }
        this.buffer = buffer;
        this.bytes = null;
        return true;
      })
      .catch(error => {
        this.decodePromise = null;
        this.fetchPromise = null;
        this.bytes = null;
        console.error('Recorded guitar sample bank failed to decode.', error);
        return false;
      });
    return this.decodePromise;
  }
}
