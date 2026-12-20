import { addFractions, compareFractions, normalizeFraction, createId, cloneValue } from './model.js';

function lengthOf({ timeSignature: t }) {
  return normalizeFraction([t.numerator * 4, t.denominator]);
}
const negate = ([n, d]) => [-n, d];

export function shiftScore(source, direction, idFactory = createId) {
  if (![1, -1].includes(direction)) throw new Error('移位方向無效');
  if (!source.measures.some(m => m.events.length || m.groups.length)) return source;
  const next = cloneValue(source);
  const measures = next.measures;
  const indices = new Map(measures.map((m, i) => [m.id, i]));
  const delta = [direction, 4];
  const items = measures.map(m => ({ events: m.events.splice(0), groups: m.groups.splice(0) }));

  function locate(index, at) {
    let time = addFractions(at, delta);
    if (compareFractions(time, [0, 1]) < 0) {
      if (!index) throw new Error('已到樂譜開頭，無法再向前移動');
      time = addFractions(time, lengthOf(measures[--index]));
    } else if (compareFractions(time, lengthOf(measures[index])) >= 0) {
      const previous = measures[index++];
      time = addFractions(time, negate(lengthOf(previous)));
      if (!measures[index]) measures.push({
        id: idFactory('m'), timeSignature: { ...previous.timeSignature }, events: [], groups: []
      });
    }
    return { measure: measures[index], time };
  }

  items.forEach(({ events, groups }, index) => {
    for (const event of events) {
      const { measure, time } = locate(index, event.at);
      event.at = time;
      measure.events.push(event);
    }
    for (const group of groups) {
      const start = group.startAt || group.slots?.[0];
      if (!start) throw new Error('無法安全移動此節奏群組');
      const { measure, time } = locate(index, start);
      const offset = addFractions(time, negate(start));
      const move = at => addFractions(at, offset);
      if (group.startAt) group.startAt = time;
      if (group.endExclusive) group.endExclusive = move(group.endExclusive);
      if (group.slots) group.slots = group.slots.map(move);
      if ((group.endExclusive && compareFractions(group.endExclusive, lengthOf(measure)) > 0)
          || group.slots?.some(at => compareFractions(at, lengthOf(measure)) >= 0)) {
        throw new Error('移位會拆開跨小節的節奏群組，已保留原譜');
      }
      measure.groups.push(group);
    }
  });
  for (const relation of next.relations) {
    for (const pos of [relation.fromPosition, relation.toPosition]) {
      if (!pos?.at || !indices.has(pos.measureId)) continue;
      const { measure, time } = locate(indices.get(pos.measureId), pos.at);
      pos.measureId = measure.id;
      pos.at = time;
    }
  }
  return next;
}
