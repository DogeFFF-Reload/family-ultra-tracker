/**
 * Pure calculation functions (no SpreadsheetApp etc.), so they can be unit-tested in Node.
 * All times are epoch milliseconds; percentages are 0-100 of the shared weekly pool.
 */

var FUT_DEFAULT_GROUP_RULES = [
  { group: 'Claude/GPT', pattern: 'claude|gpt' },
  { group: 'Gemini', pattern: 'gemini' }
];
var FUT_GROUPS = ['Claude/GPT', 'Gemini'];

function FUT_groupForModel(model, rules) {
  rules = rules && rules.length ? rules : FUT_DEFAULT_GROUP_RULES;
  var m = String(model || '').toLowerCase();
  for (var i = 0; i < rules.length; i++) {
    if (new RegExp(rules[i].pattern, 'i').test(m)) return rules[i].group;
  }
  return null;
}

/** Official group names ("Claude and GPT Models", "Gemini Models") -> our group names. */
function FUT_officialGroup(name) {
  var n = String(name || '');
  if (/claude|gpt/i.test(n)) return 'Claude/GPT';
  if (/gemini/i.test(n)) return 'Gemini';
  return n;
}

/** Weighted token units for one usage row (before the fitted per-model weight). */
function FUT_units(row, factors) {
  factors = factors || {};
  var cf = factors.cache == null ? 0.1 : factors.cache;
  var of = factors.output == null ? 5 : factors.output;
  var inf = factors.input == null ? 1 : factors.input;
  return (row.input || 0) * inf + (row.cache || 0) * cf + (row.output || 0) * of;
}

// ------------------------------------------------------------------ NNLS (Lawson-Hanson)

function FUT_solveLinear_(M, v) {
  var n = v.length, A = [], i, j, k;
  for (i = 0; i < n; i++) A.push(M[i].slice().concat([v[i]]));
  for (i = 0; i < n; i++) {
    var p = i;
    for (k = i + 1; k < n; k++) if (Math.abs(A[k][i]) > Math.abs(A[p][i])) p = k;
    var t = A[i]; A[i] = A[p]; A[p] = t;
    if (Math.abs(A[i][i]) < 1e-12) return null;
    for (k = i + 1; k < n; k++) {
      var f = A[k][i] / A[i][i];
      for (j = i; j <= n; j++) A[k][j] -= f * A[i][j];
    }
  }
  var x = new Array(n);
  for (i = n - 1; i >= 0; i--) {
    var s = A[i][n];
    for (j = i + 1; j < n; j++) s -= A[i][j] * x[j];
    x[i] = s / A[i][i];
  }
  return x;
}

function FUT_lsOnSet_(A, b, P) {
  var idx = [], i, j, r;
  for (i = 0; i < P.length; i++) if (P[i]) idx.push(i);
  var k = idx.length, M = [], v = [];
  for (i = 0; i < k; i++) {
    M.push(new Array(k).fill(0));
    v.push(0);
  }
  for (r = 0; r < A.length; r++) {
    for (i = 0; i < k; i++) {
      v[i] += A[r][idx[i]] * b[r];
      for (j = 0; j < k; j++) M[i][j] += A[r][idx[i]] * A[r][idx[j]];
    }
  }
  var trace = 0;
  for (i = 0; i < k; i++) trace += M[i][i];
  for (i = 0; i < k; i++) M[i][i] += 1e-10 * (trace || 1);
  var sol = FUT_solveLinear_(M, v) || new Array(k).fill(0);
  var z = new Array(P.length).fill(0);
  for (i = 0; i < k; i++) z[idx[i]] = sol[i];
  return z;
}

/** Non-negative least squares: argmin ||A x - b|| subject to x >= 0. */
function FUT_nnls(A, b) {
  var n = A.length ? A[0].length : 0, x = new Array(n).fill(0), P = new Array(n).fill(false);
  var tol = 1e-10, iter, i, r;
  for (iter = 0; iter < 3 * n + 30; iter++) {
    var resid = b.map(function (bv, ri) {
      var s = bv;
      for (var c = 0; c < n; c++) s -= A[ri][c] * x[c];
      return s;
    });
    var best = -1, bestW = tol;
    for (i = 0; i < n; i++) {
      if (P[i]) continue;
      var w = 0;
      for (r = 0; r < A.length; r++) w += A[r][i] * resid[r];
      if (w > bestW) { bestW = w; best = i; }
    }
    if (best < 0) break;
    P[best] = true;
    for (var inner = 0; inner < 3 * n + 30; inner++) {
      var z = FUT_lsOnSet_(A, b, P);
      var ok = true;
      for (i = 0; i < n; i++) if (P[i] && z[i] <= tol) ok = false;
      if (ok) { x = z; break; }
      var alpha = Infinity;
      for (i = 0; i < n; i++) {
        if (P[i] && z[i] <= tol) {
          var a = x[i] / (x[i] - z[i]);
          if (a < alpha) alpha = a;
        }
      }
      if (!isFinite(alpha)) alpha = 0;
      for (i = 0; i < n; i++) {
        x[i] = x[i] + alpha * (z[i] - x[i]);
        if (P[i] && x[i] <= tol) { P[i] = false; x[i] = 0; }
      }
    }
  }
  return x;
}

// ------------------------------------------------------------------ calibration

/**
 * usage: [{t, model, units}] (t = bucket start ms, units = weighted tokens) for ONE group.
 * Returns a lookup sum(model, t0, t1) over buckets whose midpoint lies in [t0, t1).
 */
function FUT_usageIndex(usage, bucketMs) {
  var byModel = {};
  usage.forEach(function (u) {
    (byModel[u.model] = byModel[u.model] || []).push(u);
  });
  var index = {};
  Object.keys(byModel).forEach(function (m) {
    var rows = byModel[m].sort(function (a, b) { return a.t - b.t; });
    var times = [], prefix = [0];
    rows.forEach(function (r) {
      times.push(r.t + bucketMs / 2);
      prefix.push(prefix[prefix.length - 1] + r.units);
    });
    index[m] = { times: times, prefix: prefix };
  });
  function lower(arr, v) {
    var lo = 0, hi = arr.length;
    while (lo < hi) { var mid = (lo + hi) >> 1; if (arr[mid] < v) lo = mid + 1; else hi = mid; }
    return lo;
  }
  return {
    models: Object.keys(index),
    sum: function (model, t0, t1) {
      var e = index[model];
      if (!e) return 0;
      return e.prefix[lower(e.times, t1)] - e.prefix[lower(e.times, t0)];
    }
  };
}

/**
 * readings: [{t, used, resetAt}] weekly readings of ONE group, any order.
 * Builds samples {t0, t1, dp, x:{model: millions of units}} from consecutive readings.
 */
function FUT_buildSamples(readings, idx, opts) {
  opts = opts || {};
  var now = opts.now || Date.now();
  var settleMs = opts.settleMs == null ? 3600e3 : opts.settleMs;
  var minGap = opts.minGapMs == null ? 9 * 60e3 : opts.minGapMs;
  var maxGap = opts.maxGapMs == null ? 12 * 3600e3 : opts.maxGapMs;
  var rs = readings.slice().sort(function (a, b) { return a.t - b.t; });
  var out = [];
  // Readings may come from several family devices minutes apart: walk them as a chain and
  // only close an interval once it is at least minGap long.
  var a = rs[0];
  for (var i = 1; i < rs.length; i++) {
    var b = rs[i];
    var gap = b.t - a.t;
    if (gap < minGap) continue;
    var start = a;
    a = b;
    if (gap > maxGap) continue;
    if (b.t > now - settleMs) continue;
    if (Math.abs((start.resetAt || 0) - (b.resetAt || 0)) > 5 * 60e3) continue; // crossed a reset
    if (start.used >= 99.5 || b.used >= 99.5) continue; // saturated: % cannot move
    var dp = b.used - start.used;
    if (dp < 0) continue;
    var x = {}, any = false;
    idx.models.forEach(function (m) {
      var v = idx.sum(m, start.t, b.t) / 1e6;
      if (v > 0) { x[m] = v; any = true; }
    });
    if (!any && dp === 0) continue;
    out.push({ t0: start.t, t1: b.t, dp: dp, x: x });
  }
  return out;
}

/**
 * Readings of one group/window from different members that go *down* within the same reset
 * window (by more than `tol` points) mean those members are not looking at the same pool.
 */
function FUT_readingConflicts(readings, tol) {
  tol = tol == null ? 3 : tol;
  var rs = readings.slice().sort(function (a, b) { return a.t - b.t; });
  var out = [], seen = {};
  for (var i = 1; i < rs.length; i++) {
    var a = rs[i - 1], b = rs[i];
    if (!a.member || !b.member || a.member === b.member) continue;
    if (Math.abs((a.resetAt || 0) - (b.resetAt || 0)) > 5 * 60e3) continue;
    if (a.used - b.used <= tol) continue;
    var k = a.member + '>' + b.member;
    if (seen[k]) continue;
    seen[k] = 1;
    out.push({ higher: a.member, highUsed: a.used, lower: b.member, lowUsed: b.used, t: b.t });
  }
  return out;
}

/** Per-person Google quotas outside the shared Antigravity pool; shown as links only. */
var FUT_OTHER_QUOTA_LINKS = [
  { label: 'Gemini / Deep Research', url: 'https://gemini.google.com' },
  { label: 'NotebookLM', url: 'https://notebooklm.google.com' },
  { label: 'Colab', url: 'https://colab.research.google.com' },
  { label: 'AI credits / 套餐', url: 'https://one.google.com' }
];

/**
 * Compact family view stored after each panel render and served to the plugin
 * (status line, "全家用了多少"). Numbers only, rounded; no keys, devices or details.
 */
function FUT_summarizePanel(p) {
  function r1(v) { return v == null || !isFinite(v) ? null : Math.round(v * 10) / 10; }
  var groups = {};
  Object.keys(p.groups).forEach(function (g) {
    var info = p.groups[g];
    groups[g] = {
      used: r1(info.official), five: r1(info.five), resetAt: info.resetAt || 0, readingAt: info.readingAt || 0,
      calibrated: !!(info.fit && info.fit.status === '已校准'),
      reference: !!(info.split && info.split.mode === 'calibrated' && !(info.fit && info.fit.weights)), unattributed: r1(info.split ? info.split.unattributed : null)
    };
  });
  return {
    at: p.now, fair: r1(p.fair), groups: groups,
    members: (p.members || []).slice(0, 30).map(function (m) {
      var pct = {};
      Object.keys(p.groups).forEach(function (g) {
        var rec = p.groups[g].split && p.groups[g].split.rows[m.name];
        pct[g] = rec ? r1(rec.pct) : null;
      });
      return { name: m.name, owner: !!m.owner, pct: pct, lastSync: m.lastSync || 0 };
    })
  };
}

/** Fit per-model weights (% of weekly pool per million units). */
function FUT_fitGroup(samples, opts) {
  opts = opts || {};
  var minSamples = opts.minSamples || 8;
  var minPresence = opts.minPresence || 3;
  var presence = {}, volume = {};
  samples.forEach(function (s) {
    Object.keys(s.x).forEach(function (m) {
      presence[m] = (presence[m] || 0) + 1;
      volume[m] = (volume[m] || 0) + s.x[m];
    });
  });
  var models = Object.keys(presence).filter(function (m) { return presence[m] >= minPresence; });
  models.sort(function (a, b) { return volume[b] - volume[a]; });
  var need = Math.max(minSamples, 2 * models.length + 2);
  var base = { n: samples.length, need: need, models: models, weights: null, status: '校准中' };
  if (!models.length || samples.length < need) return base;
  var A = samples.map(function (s) { return models.map(function (m) { return s.x[m] || 0; }); });
  var b = samples.map(function (s) { return s.dp; });
  var w = FUT_nnls(A, b);
  if (!w.some(function (v) { return v > 0; })) return base;
  var weights = {}, wsum = 0, vsum = 0;
  models.forEach(function (m, i) {
    weights[m] = w[i];
    wsum += w[i] * volume[m];
    vsum += volume[m];
  });
  // residual share of the official rise the fitted models cannot explain
  var fitted = 0, actual = 0;
  samples.forEach(function (s, r) {
    actual += s.dp;
    models.forEach(function (m, i) { fitted += A[r][i] * w[i]; });
  });
  return {
    n: samples.length, need: need, models: models, weights: weights,
    defaultWeight: vsum > 0 ? wsum / vsum : 0,
    explained: actual > 0 ? fitted / actual : null,
    status: '已校准'
  };
}

/**
 * Reference weights from the first real calibration: a 6-member Google AI Ultra (20x) family
 * pool, 2026-12-11, 21 samples, 94% of the official rise explained. Units: % of the weekly
 * pool per million weighted units (input + 5 x output + 0.1 x cache read). Used only while a
 * group is still 校准中, instead of splitting by raw tokens; a sheet's own fit always wins.
 * Gemini is left out: its first fit was noisy (69% explained, zero and outlier weights).
 */
var FUT_REFERENCE_WEIGHTS = {
  'Claude/GPT': {
    source: '2026-12-11, Ultra 20x family pool, 21 samples, explained 0.94',
    weights: { 'claude-opus-5-5-high': 7.687, 'claude-opus-5-5-medium': 3.629, 'claude-sonnet-5-5-high': 2.475 }
  }
};

/** The fit to split a group with: its own once calibrated, else the reference weights if any. */
function FUT_splitFit(fit, group) {
  if (fit && fit.weights) return fit;
  var ref = FUT_REFERENCE_WEIGHTS[group];
  if (!ref) return fit;
  var vals = Object.keys(ref.weights).map(function (m) { return ref.weights[m]; }).sort(function (a, b) { return a - b; });
  return {
    n: fit ? fit.n : 0, need: fit ? fit.need : 0, models: Object.keys(ref.weights), weights: ref.weights,
    defaultWeight: vals[Math.floor(vals.length / 2)], status: '参考权重', reference: true
  };
}

/** "Opus ≈ 4.8× Sonnet" between the two highest-volume fitted models. */
function FUT_ratioLabel(fit) {
  if (!fit || !fit.weights || fit.models.length < 2) return '';
  var a = fit.models[0], b = fit.models[1];
  var wa = fit.weights[a], wb = fit.weights[b];
  if (!(wa > 0) || !(wb > 0)) return '';
  var hi = wa >= wb ? a : b, lo = wa >= wb ? b : a;
  var r = Math.max(wa, wb) / Math.min(wa, wb);
  return FUT_shortModel(hi) + ' ≈ ' + r.toFixed(1) + '× ' + FUT_shortModel(lo);
}

function FUT_shortModel(model) {
  return String(model).replace(/^models\//, '').replace(/-\d{6,}.*$/, '');
}

// ------------------------------------------------------------------ cycle / panel

function FUT_cycleStart(resetAtMs, days, manualStartMs, nowMs) {
  var span = (days || 7) * 864e5;
  var auto = resetAtMs ? resetAtMs - span : nowMs - span;
  if (manualStartMs && manualStartMs > auto && manualStartMs <= nowMs) return manualStartMs;
  return auto;
}

/**
 * members: [names]; usage: [{member, model, t, units}] for ONE group, already >= cycle start.
 * officialUsed: official weekly used % (or null). fit: result of FUT_fitGroup.
 * Returns {rows:{member:{pct, units}}, unattributed, mode}.
 */
function FUT_splitGroup(members, usage, officialUsed, fit) {
  var rows = {}, totalUnits = 0;
  members.forEach(function (m) { rows[m] = { pct: null, units: 0, weighted: 0 }; });
  usage.forEach(function (u) {
    var r = rows[u.member] || (rows[u.member] = { pct: null, units: 0, weighted: 0 });
    r.units += u.units;
    totalUnits += u.units;
    if (fit && fit.weights) {
      var w = fit.weights[u.model];
      if (w == null) w = fit.defaultWeight || 0;
      r.weighted += (u.units / 1e6) * w;
    }
  });
  var names = Object.keys(rows);
  if (officialUsed == null) {
    return { rows: rows, unattributed: null, mode: 'no-official' };
  }
  if (fit && fit.weights) {
    var predicted = 0;
    names.forEach(function (m) { predicted += rows[m].weighted; });
    var scale = predicted > officialUsed && predicted > 0 ? officialUsed / predicted : 1;
    names.forEach(function (m) { rows[m].pct = rows[m].weighted * scale; });
    return { rows: rows, unattributed: Math.max(0, officialUsed - predicted * scale), mode: 'calibrated' };
  }
  names.forEach(function (m) {
    rows[m].pct = totalUnits > 0 ? officialUsed * rows[m].units / totalUnits : 0;
  });
  return { rows: rows, unattributed: totalUnits > 0 ? 0 : officialUsed, mode: 'raw' };
}

function FUT_formatAgo(ms, nowMs) {
  if (!ms) return '从未同步';
  var s = Math.max(0, (nowMs - ms) / 1000);
  if (s < 60) return '刚刚';
  if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
  if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
  return Math.floor(s / 86400) + ' 天前';
}

function FUT_formatIn(ms, nowMs) {
  if (!ms) return '重置时间未知';
  var s = Math.max(0, (ms - nowMs) / 1000);
  var d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  if (d > 0) return d + '天' + h + '小时后重置';
  if (h > 0) return h + '小时' + m + '分钟后重置';
  return m + '分钟后重置';
}

function FUT_formatTokens(n) {
  if (n >= 1e9) return (n / 1e9).toFixed(2) + 'B';
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return String(Math.round(n));
}

/**
 * Notifications due now. sent: {id: true} already sent. Returns [{id, text}].
 * panel: {cycleKey:{group}, groups:{group:{official, split}}, members:[{name, lastSync}]}.
 */
function FUT_dueAlerts(panel, sent, opts) {
  var out = [];
  var fair = opts.fairShare, poolWarn = opts.poolWarnPct || 80;
  var staleMs = (opts.staleHours || 24) * 3600e3, now = opts.now;
  FUT_GROUPS.forEach(function (g) {
    var info = panel.groups[g];
    if (!info) return;
    var ck = panel.cycleKey[g] || 'na';
    if (info.official != null && info.official >= poolWarn) {
      out.push({ id: 'pool:' + g + ':' + ck, text: g + ' 组全车周额度已用 ' + info.official.toFixed(1) + '%' });
    }
    Object.keys(info.split.rows).forEach(function (m) {
      var p = info.split.rows[m].pct;
      if (p != null && p > fair) {
        out.push({
          id: 'over:' + g + ':' + ck + ':' + m,
          text: m + ' 在 ' + g + ' 组已用全车周额度 ≈' + p.toFixed(1) + '%，超过公平份额 ' + fair.toFixed(1) + '%'
        });
      }
    });
  });
  var day = new Date(now).toISOString().slice(0, 10);
  panel.members.forEach(function (mem) {
    if (mem.lastSync && now - mem.lastSync > staleMs) {
      out.push({ id: 'stale:' + mem.name + ':' + day, text: mem.name + ' 的插件已 ' + FUT_formatAgo(mem.lastSync, now).replace('前', '') + '没有同步' });
    }
  });
  return out.filter(function (a) { return !sent[a.id]; });
}

// ------------------------------------------------------------------ one-line installer

/** Fill an installer template from Bundle.gs; mirrors render_bootstrap() in tools/build_bundle.py. */
function FUT_renderBootstrap(kind, bundle) {
  var tpl = kind === 'win' ? bundle.bootstrapWin : bundle.bootstrapSh;
  var b64 = kind === 'win' ? bundle.zip : bundle.zip.replace(/(.{76})/g, '$1\n').replace(/\n$/, '');
  return tpl.split('__FUT_VERSION__').join(bundle.version).split('__FUT_BUNDLE_B64__').join(b64);
}

if (typeof module !== 'undefined') {
  module.exports = {
    FUT_groupForModel: FUT_groupForModel, FUT_officialGroup: FUT_officialGroup, FUT_units: FUT_units,
    FUT_nnls: FUT_nnls, FUT_usageIndex: FUT_usageIndex, FUT_buildSamples: FUT_buildSamples,
    FUT_fitGroup: FUT_fitGroup, FUT_ratioLabel: FUT_ratioLabel, FUT_cycleStart: FUT_cycleStart,
    FUT_splitGroup: FUT_splitGroup, FUT_formatAgo: FUT_formatAgo, FUT_formatIn: FUT_formatIn,
    FUT_formatTokens: FUT_formatTokens, FUT_dueAlerts: FUT_dueAlerts, FUT_readingConflicts: FUT_readingConflicts, FUT_summarizePanel: FUT_summarizePanel, FUT_splitFit: FUT_splitFit, FUT_REFERENCE_WEIGHTS: FUT_REFERENCE_WEIGHTS, FUT_OTHER_QUOTA_LINKS: FUT_OTHER_QUOTA_LINKS,
    FUT_renderBootstrap: FUT_renderBootstrap
  };
}
