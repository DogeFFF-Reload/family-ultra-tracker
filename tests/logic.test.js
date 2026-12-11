// Run: node --test tests/logic.test.js tests/gas.test.js
const test = require('node:test');
const assert = require('node:assert');
const L = require('../apps-script/Logic.gs'); // unknown extensions load as CommonJS

test('model and official group mapping', () => {
  assert.strictEqual(L.FUT_groupForModel('claude-opus-4-6'), 'Claude/GPT');
  assert.strictEqual(L.FUT_groupForModel('gpt-oss-120b'), 'Claude/GPT');
  assert.strictEqual(L.FUT_groupForModel('gemini-3-flash'), 'Gemini');
  assert.strictEqual(L.FUT_groupForModel('mystery'), null);
  assert.strictEqual(L.FUT_officialGroup('Claude and GPT Models'), 'Claude/GPT');
  assert.strictEqual(L.FUT_officialGroup('Gemini Models'), 'Gemini');
});

test('nnls recovers non-negative weights', () => {
  const A = [], b = [];
  let seed = 7;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let i = 0; i < 40; i++) {
    const row = [rnd() * 3, rnd() * 3, rnd() * 3];
    A.push(row);
    b.push(2 * row[0] + 0.5 * row[1] + 0 * row[2] + (rnd() - 0.5) * 0.05);
  }
  const x = L.FUT_nnls(A, b);
  assert.ok(Math.abs(x[0] - 2) < 0.05, x);
  assert.ok(Math.abs(x[1] - 0.5) < 0.05, x);
  assert.ok(x[2] >= 0 && x[2] < 0.05, x);
});

test('calibration from simulated readings, with unattributed noise and exclusions', () => {
  const H = 3600e3, now = Date.UTC(2026, 11, 10), bucket = 10 * 60e3;
  const trueW = { 'claude-opus': 4.8, 'claude-sonnet': 1.0 }; // % per million units
  const usage = [], readings = [];
  let used = 5, seed = 11;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const resetAt = now + 2 * 864e5;
  for (let k = 0; k < 30; k++) {
    const t0 = now - 5 * 864e5 + k * 2 * H;
    readings.push({ t: t0, used, resetAt });
    let dp = 0;
    for (let s = 0; s < 6; s++) {             // 6 buckets of 10 min in the 1h window after t0
      const t = t0 + s * bucket;
      const o = rnd() * 0.3, so = rnd() * 0.6; // millions of units
      usage.push({ t, model: 'claude-opus', units: o * 1e6 }, { t, model: 'claude-sonnet', units: so * 1e6 });
      dp += o * trueW['claude-opus'] + so * trueW['claude-sonnet'];
    }
    dp += rnd() * 0.05; // a little unattributed usage
    used += dp;
    readings.push({ t: t0 + H, used, resetAt });
  }
  // saturated reading pair and a reset-crossing pair must be skipped
  readings.push({ t: now - 3 * H, used: 99.9, resetAt }, { t: now - 2.5 * H, used: 99.95, resetAt });
  const idx = L.FUT_usageIndex(usage, bucket);
  const samples = L.FUT_buildSamples(readings, idx, { now });
  assert.ok(samples.every((s) => s.dp >= 0));
  assert.ok(!samples.some((s) => s.t0 === now - 3 * H), 'saturated interval excluded');
  const fit = L.FUT_fitGroup(samples);
  assert.strictEqual(fit.status, '已校准');
  assert.ok(Math.abs(fit.weights['claude-opus'] - 4.8) < 0.4, JSON.stringify(fit.weights));
  assert.ok(Math.abs(fit.weights['claude-sonnet'] - 1.0) < 0.2, JSON.stringify(fit.weights));
  assert.match(L.FUT_ratioLabel(fit), /claude-opus ≈ 4\.\d× claude-sonnet/);
});

test('readings from several devices minutes apart still form samples', () => {
  const H = 3600e3, now = Date.UTC(2026, 11, 10), m = 60e3;
  const resetAt = now + 864e5;
  const t0 = now - 10 * H;
  // three devices report 2 minutes apart, then again an hour later
  const readings = [
    { t: t0, used: 10, resetAt }, { t: t0 + 2 * m, used: 10, resetAt }, { t: t0 + 4 * m, used: 10.1, resetAt },
    { t: t0 + H, used: 12, resetAt }, { t: t0 + H + 2 * m, used: 12, resetAt }, { t: t0 + 2 * H, used: 13, resetAt }
  ];
  const idx = L.FUT_usageIndex([{ t: t0 + 10 * m, model: 'a', units: 2e6 }, { t: t0 + H + 10 * m, model: 'a', units: 1e6 }], 10 * m);
  const s = L.FUT_buildSamples(readings, idx, { now });
  assert.deepStrictEqual(s.map((x) => [x.t1 - x.t0, Math.round(x.dp * 10) / 10]), [[H, 2], [H, 1]]);
  assert.strictEqual(s[0].x.a, 2);
});

test('reading conflicts between members', () => {
  const r = (t, used, member, resetAt = 5) => ({ t, used, member, resetAt });
  assert.deepStrictEqual(L.FUT_readingConflicts([r(1, 40, 'A'), r(2, 41, 'B'), r(3, 40.5, 'A')]), []);
  const c = L.FUT_readingConflicts([r(1, 40, 'A'), r(2, 20, 'B'), r(3, 41, 'A'), r(4, 21, 'B')]);
  assert.deepStrictEqual(c.map((x) => [x.higher, x.lower]), [['A', 'B']]);
  assert.deepStrictEqual(L.FUT_readingConflicts([r(1, 90, 'A', 5), r(2, 1, 'B', 9e9)]), [], 'reset in between is fine');
});

test('fit stays in 校准中 with too few samples', () => {
  const fit = L.FUT_fitGroup([{ dp: 1, x: { a: 1 } }, { dp: 2, x: { a: 2 } }]);
  assert.strictEqual(fit.status, '校准中');
  assert.strictEqual(fit.weights, null);
});

test('split: calibrated leaves an unattributed remainder, never inflates people', () => {
  const fit = { weights: { opus: 5, sonnet: 1 }, defaultWeight: 2, models: ['opus', 'sonnet'] };
  const usage = [
    { member: 'A', model: 'opus', units: 2e6 },   // 10%
    { member: 'B', model: 'sonnet', units: 5e6 }, // 5%
    { member: 'B', model: 'unknown-new', units: 1e6 } // default weight 2 -> 2%
  ];
  const s = L.FUT_splitGroup(['A', 'B', 'C'], usage, 30, fit);
  assert.strictEqual(s.mode, 'calibrated');
  assert.ok(Math.abs(s.rows.A.pct - 10) < 1e-9);
  assert.ok(Math.abs(s.rows.B.pct - 7) < 1e-9);
  assert.strictEqual(s.rows.C.pct, 0);
  assert.ok(Math.abs(s.unattributed - 13) < 1e-9);
  const over = L.FUT_splitGroup(['A', 'B'], usage, 10, fit); // predicted 17 > official 10: scale down
  assert.ok(Math.abs(over.rows.A.pct + over.rows.B.pct - 10) < 1e-9);
  assert.strictEqual(over.unattributed, 0);
});

test('split: raw mode and no official reading', () => {
  const usage = [{ member: 'A', model: 'x', units: 3 }, { member: 'B', model: 'x', units: 1 }];
  const raw = L.FUT_splitGroup(['A', 'B'], usage, 40, { weights: null });
  assert.strictEqual(raw.rows.A.pct, 30);
  assert.strictEqual(raw.rows.B.pct, 10);
  const none = L.FUT_splitGroup(['A', 'B'], usage, null, null);
  assert.strictEqual(none.rows.A.pct, null);
  assert.strictEqual(none.unattributed, null);
});

test('cycle start, manual override only moves it later', () => {
  const now = Date.UTC(2026, 11, 10), reset = now + 2 * 864e5;
  assert.strictEqual(L.FUT_cycleStart(reset, 7, null, now), reset - 7 * 864e5);
  assert.strictEqual(L.FUT_cycleStart(reset, 7, now - 864e5, now), now - 864e5);
  assert.strictEqual(L.FUT_cycleStart(reset, 7, now - 30 * 864e5, now), reset - 7 * 864e5);
});

test('alerts: over fair share, pool high, stale, and dedup', () => {
  const now = Date.UTC(2026, 11, 10, 12);
  const panel = {
    cycleKey: { 'Claude/GPT': 'c1', Gemini: 'g1' },
    groups: {
      'Claude/GPT': { official: 85, split: { rows: { A: { pct: 30 }, B: { pct: 10 } } } },
      Gemini: { official: 20, split: { rows: { A: { pct: 5 }, B: { pct: 15 } } } }
    },
    members: [{ name: 'A', lastSync: now - 60e3 }, { name: 'B', lastSync: now - 30 * 3600e3 }]
  };
  const due = L.FUT_dueAlerts(panel, {}, { fairShare: 16.7, poolWarnPct: 80, staleHours: 24, now });
  const ids = due.map((a) => a.id).sort();
  assert.deepStrictEqual(ids, ['over:Claude/GPT:c1:A', 'pool:Claude/GPT:c1', 'stale:B:2026-12-10']);
  const sent = Object.fromEntries(ids.map((i) => [i, 1]));
  assert.strictEqual(L.FUT_dueAlerts(panel, sent, { fairShare: 16.7, now }).length, 0);
});

test('formatting helpers', () => {
  const now = Date.UTC(2026, 11, 10);
  assert.strictEqual(L.FUT_formatAgo(now - 5 * 60e3, now), '5 分钟前');
  assert.strictEqual(L.FUT_formatAgo(0, now), '从未同步');
  assert.strictEqual(L.FUT_formatIn(now + (3 * 24 + 2) * 3600e3, now), '3天2小时后重置');
  assert.strictEqual(L.FUT_formatTokens(3620000), '3.62M');
});

test('reference weights stand in while Claude/GPT is still calibrating', () => {
  const uncal = { n: 3, need: 8, models: [], weights: null, status: '校准中' };
  const ref = L.FUT_splitFit(uncal, 'Claude/GPT');
  assert.strictEqual(ref.reference, true);
  assert.ok(ref.weights['claude-opus-5-5-high'] > 3 * ref.weights['claude-sonnet-5-5-high']);
  const usage = [
    { member: 'A', model: 'claude-opus-5-5-high', units: 1e6 },
    { member: 'B', model: 'claude-sonnet-5-5-high', units: 1e6 }
  ];
  const s = L.FUT_splitGroup(['A', 'B'], usage, 50, ref);
  assert.strictEqual(s.mode, 'calibrated');
  assert.ok(s.rows.A.pct > 3 * s.rows.B.pct, 'same tokens on opus count ~3x sonnet');
  assert.ok(Math.abs(s.rows.A.pct + s.rows.B.pct + s.unattributed - 50) < 1e-9);
  // Gemini has no reference: stays raw; a sheet's own fit always wins
  assert.strictEqual(L.FUT_splitFit(uncal, 'Gemini'), uncal);
  const own = { weights: { x: 1 }, defaultWeight: 1, models: ['x'], status: '已校准' };
  assert.strictEqual(L.FUT_splitFit(own, 'Claude/GPT'), own);
});
