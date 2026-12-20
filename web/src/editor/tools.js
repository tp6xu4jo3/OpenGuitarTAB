export const TOOL_DEFINITIONS = Object.freeze({
  harmonic: {
    id: 'harmonic',
    label: '泛音',
    glyph: '◇',
    target: 'note',
    hint: '泛音：自然泛音位置或12品以上可套用，標記顯示在六弦下方',
    command(target) {
      return {
        type: 'note/technique/add',
        noteId: target.noteId,
        technique: { type: 'harmonic' }
      };
    }
  },
  strumUp: {
    id: 'strumUp',
    label: '上刷',
    glyph: '↑',
    target: 'event',
    hint: '上刷：從第1弦刷到第6弦，點選同一時間位置的和弦',
    command(target) {
      return { type: 'event/mark/add', eventId: target.eventId, mark: { type: 'strum', direction: 'up', strength: 'normal', velocity: 84 } };
    }
  },
  strumDown: {
    id: 'strumDown',
    label: '下刷',
    glyph: '↓',
    target: 'event',
    hint: '下刷：從第6弦刷到第1弦，點選同一時間位置的和弦',
    command(target) {
      return { type: 'event/mark/add', eventId: target.eventId, mark: { type: 'strum', direction: 'down', strength: 'normal', velocity: 84 } };
    }
  },
  arpeggioUp: {
    id: 'arpeggioUp',
    label: '向上琶音',
    glyph: '≋↑',
    target: 'event',
    hint: '點選同一時間位置的和弦，加入向上琶音',
    command(target) {
      return { type: 'event/mark/add', eventId: target.eventId, mark: { type: 'arpeggio', direction: 'up' } };
    }
  },
  arpeggioDown: {
    id: 'arpeggioDown',
    label: '向下琶音',
    glyph: '≋↓',
    target: 'event',
    hint: '點選同一時間位置的和弦，加入向下琶音',
    command(target) {
      return { type: 'event/mark/add', eventId: target.eventId, mark: { type: 'arpeggio', direction: 'down' } };
    }
  },
  arc: {
    id: 'arc',
    label: '上弧線',
    glyph: '⌒',
    target: 'RangeTarget',
    hint: '先選有音符的起點，再選終點時間位置；終點可以是空格',
    command(target) {
      return {
        type: 'relation/add',
        relation: {
          type: 'arc',
          direction: 'up',
          fromNoteId: target.fromNoteId,
          fromPosition: { measureId: target.measureId, at: [...target.startAt] },
          toPosition: { measureId: target.measureId, at: [...target.endAt] }
        }
      };
    }
  },
  arcDown: {
    id: 'arcDown',
    label: '下弧線',
    glyph: '⌣',
    target: 'RangeTarget',
    hint: '先選有音符的起點，再選終點時間位置；終點可以是空格',
    command(target) {
      return {
        type: 'relation/add',
        relation: {
          type: 'arc',
          direction: 'down',
          fromNoteId: target.fromNoteId,
          fromPosition: { measureId: target.measureId, at: [...target.startAt] },
          toPosition: { measureId: target.measureId, at: [...target.endAt] }
        }
      };
    }
  },
  slide: {
    id: 'slide',
    label: '滑音',
    glyph: '/',
    target: 'notePair',
    hint: '依序點選同一條弦、不同品位的兩個音符',
    command(target) {
      return {
        type: 'relation/add',
        relation: { type: 'slide', fromNoteId: target.fromNoteId, toNoteId: target.toNoteId }
      };
    }
  },
  triplet: {
    id: 'triplet',
    label: '八分三連音',
    glyph: '3',
    target: 'ColumnTarget',
    hint: '點一下起點，向右把一拍切成3個等分的八分三連音位置',
    command(target) {
      return {
        type: 'rhythm/triplet/apply',
        measureId: target.measureId,
        startAt: [...target.at],
        subdivision: 'eighth'
      };
    }
  },
  triplet16: {
    id: 'triplet16',
    label: '十六分三連音',
    glyph: '≡3',
    target: 'ColumnTarget',
    hint: '點一下起點，向右把半拍切成3個等分的十六分三連音位置',
    command(target) {
      return {
        type: 'rhythm/triplet/apply',
        measureId: target.measureId,
        startAt: [...target.at],
        subdivision: 'sixteenth'
      };
    }
  },
  duration32: {
    id: 'duration32',
    label: '32分音',
    glyph: '32',
    target: 'ColumnTarget',
    hint: '點一下16分位置，向右切成2個32分位置',
    command(target) {
      return {
        type: 'rhythm/32nd/apply',
        measureId: target.measureId,
        startAt: [...target.at]
      };
    }
  }
});

export function eventRangeFromEvent(documentModel, eventId, count = 3) {
  const size = Math.max(1, Math.trunc(Number(count) || 1));
  const id = String(eventId || '');
  if (!id) return null;

  for (const measure of documentModel?.measures || []) {
    const eventIndex = (measure.events || []).findIndex(event => String(event.id) === id);
    if (eventIndex < 0) continue;
    const events = measure.events.slice(eventIndex, eventIndex + size);
    if (events.length !== size) return null;
    return {
      measureId: measure.id,
      eventIds: events.map(event => event.id)
    };
  }
  return null;
}

export class ToolRegistry {
  constructor(definitions = TOOL_DEFINITIONS) {
    this.definitions = new Map(Object.values(definitions).map(definition => [definition.id, definition]));
  }

  register(definition) {
    if (!definition?.id || !definition?.target || typeof definition.command !== 'function') {
      throw new Error('INVALID_EDITOR_TOOL');
    }
    this.definitions.set(String(definition.id), definition);
    return definition;
  }

  get(toolId) {
    return this.definitions.get(String(toolId || '')) || null;
  }

  list() {
    return [...this.definitions.values()];
  }

  createCommand(toolId, target, options = {}) {
    const definition = this.get(toolId);
    if (!definition) throw new Error(`UNKNOWN_EDITOR_TOOL:${toolId}`);
    return definition.command(target || {}, options);
  }
}
