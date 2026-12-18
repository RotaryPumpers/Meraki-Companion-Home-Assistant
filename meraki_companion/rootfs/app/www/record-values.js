/* Shared, deterministic Record values; tested with synthetic readings. */
const RecordValues = {
  continues(before, after) {
    return before === after || before === 'grind' && after === 'ground' || before === 'brew' && after === 'saved';
  },
  seconds(phase, rows, stopped) {
    return phase === 'settling' ? (Number.isFinite(stopped) ? stopped : null) : (rows.at(-1)?.[0] ?? 0);
  },
  firstDrip(rows, stop) {
    if (rows.length < 3 || !Number.isFinite(stop)) return null;
    const tare = rows.slice(0, 3), weights = tare.map(r => r[1]).sort((a,b) => a-b);
    if (rows.some(r => !Number.isFinite(r[0]) || !Number.isFinite(r[1])) || tare.some(r => r[0] < 0 || r[0] > 1.5 || Math.abs(r[1]) > .300001) || weights[2]-weights[0] > .200001) return null;
    let previous = 0, weight = weights[1], candidate = null, sustained = 0;
    for (const [t,w] of rows) {
      if (t > stop) break;
      if (t < previous || t-previous > .85 || w < weight-2 || w-weight > 10) return null;
      if (w-weights[1] >= .3-1e-8) { if (!sustained) candidate=t; if (++sustained >= 2) return candidate > 0 ? candidate : null; }
      else { sustained=0; candidate=null; }
      previous=t; weight=w;
    }
    return null;
  }
};
if (typeof module !== 'undefined') module.exports = RecordValues;
