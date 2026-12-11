// End-to-end run of Code.gs + Logic.gs against an in-memory fake of the Apps Script services.
// Run: node --test tests/logic.test.js tests/gas.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

function colToNum(s) { return s.split('').reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0); }

class FakeRange {
  constructor(sheet, r, c, nr, nc) { Object.assign(this, { sheet, r, c, nr, nc }); }
  getValues() {
    const out = [];
    for (let i = 0; i < this.nr; i++) {
      const row = [];
      for (let j = 0; j < this.nc; j++) {
        const v = (this.sheet.cells[this.r - 1 + i] || [])[this.c - 1 + j];
        row.push(v === undefined ? '' : v);
      }
      out.push(row);
    }
    return out;
  }
  setValues(vals) {
    assert.strictEqual(vals.length, this.nr, 'setValues row count');
    vals.forEach((row, i) => {
      assert.strictEqual(row.length, this.nc, 'setValues column count');
      row.forEach((v, j) => this.sheet.set(this.r + i, this.c + j, v));
    });
    return this;
  }
  setValue(v) { this.sheet.set(this.r, this.c, v); return this; }
  clearContent() {
    for (let i = 0; i < this.nr; i++) for (let j = 0; j < this.nc; j++) this.sheet.set(this.r + i, this.c + j, '');
    return this;
  }
}
['setFontWeight', 'setFontSize', 'setFontColor', 'setBackground', 'setNumberFormat'].forEach((m) => {
  FakeRange.prototype[m] = function (v) { if (m === 'setBackground') this.sheet.bg[`${this.r},${this.c}`] = v; return this; };
});

class FakeSheet {
  constructor(name) { this.name = name; this.cells = []; this.bg = {}; }
  set(r, c, v) { (this.cells[r - 1] = this.cells[r - 1] || [])[c - 1] = v; }
  getName() { return this.name; }
  getLastRow() {
    for (let i = this.cells.length - 1; i >= 0; i--) {
      if ((this.cells[i] || []).some((v) => v !== '' && v !== undefined)) return i + 1;
    }
    return 0;
  }
  getRange(a, b, c, d) {
    if (typeof a === 'string') {
      const m = a.match(/^([A-Z]+)(\d+)$/);
      if (m) return new FakeRange(this, Number(m[2]), colToNum(m[1]), 1, 1);
      return new FakeRange(this, 1, 1, 1, 1); // column ranges are only formatted
    }
    return new FakeRange(this, a, b, c || 1, d || 1);
  }
  appendRow(row) { const r = this.getLastRow() + 1; row.forEach((v, j) => this.set(r, j + 1, v)); }
  clear() { this.cells = []; this.bg = {}; }
  setFrozenRows() {}
  setColumnWidth() {}
  text(r, c) { return (this.cells[r - 1] || [])[c - 1]; }
}

function makeEnv() {
  const sheets = { Sheet1: new FakeSheet('Sheet1') };
  const props = {};
  const mails = [], alerts = [], prompts = [], dialogs = [];
  let serviceUrl = 'https://script.google.com/macros/s/FAKE/exec';
  let now = Date.UTC(2026, 11, 1, 0, 0);
  const RealDate = Date;
  class FakeDate extends RealDate {
    constructor(...a) { super(...(a.length ? a : [now])); }
    static now() { return now; }
  }
  const ss = {
    getSheetByName: (n) => sheets[n] || null,
    insertSheet: (n) => (sheets[n] = new FakeSheet(n)),
    getSheets: () => Object.values(sheets),
    deleteSheet: (s) => delete sheets[s.name],
    setActiveSheet: () => {}, moveActiveSheet: () => {},
    getUrl: () => 'https://docs.google.com/spreadsheets/d/fake'
  };
  const ui = {
    ButtonSet: { OK_CANCEL: 1, YES_NO: 2 }, Button: { OK: 'OK', YES: 'YES', NO: 'NO' },
    prompt: () => { const t = prompts.shift(); return { getSelectedButton: () => 'OK', getResponseText: () => t }; },
    alert: (msg, buttons) => { alerts.push(msg); return buttons ? prompts.shift() : undefined; },
    showModalDialog: (out, title) => dialogs.push({ title, html: out.html })
  };
  const ctx = {
    Date: FakeDate, Math, JSON, console,
    SpreadsheetApp: { getActive: () => ss, getUi: () => ({ ...ui, createMenu: () => ({ addItem() { return this; }, addSeparator() { return this; }, addToUi() {} }) }) },
    PropertiesService: { getScriptProperties: () => ({
      getProperty: (k) => (k in props ? props[k] : null), setProperty: (k, v) => { props[k] = String(v); },
      deleteProperty: (k) => { delete props[k]; }, getProperties: () => ({ ...props })
    }) },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }) },
    Utilities: {
      DigestAlgorithm: { SHA_256: 'sha256' }, Charset: { UTF_8: 'utf8' },
      computeDigest: (alg, text) => [...crypto.createHash('sha256').update(text, 'utf8').digest()].map((b) => (b > 127 ? b - 256 : b)),
      getUuid: () => crypto.randomUUID(),
      base64EncodeWebSafe: (text) => Buffer.from(text, 'utf8').toString('base64url') + '==',
      formatDate: (d) => new RealDate(d.getTime()).toISOString().slice(5, 16).replace('T', ' ')
    },
    ContentService: { MimeType: { JSON: 'json', TEXT: 'text' }, createTextOutput: (s) => ({ body: s, setMimeType() { return this; } }) },
    HtmlService: { createHtmlOutput: (html) => ({ html, setWidth() { return this; }, setHeight() { return this; } }) },
    Session: { getScriptTimeZone: () => 'Asia/Shanghai', getEffectiveUser: () => ({ getEmail: () => 'owner@example.com' }) },
    MailApp: { sendEmail: (to, subject, body) => mails.push({ to, subject, body }) },
    UrlFetchApp: { fetch: () => ({}) },
    ScriptApp: { getService: () => ({ getUrl: () => serviceUrl }), getProjectTriggers: () => [], newTrigger: () => ({ timeBased() { return this; }, everyMinutes() { return this; }, create() {} }) }
  };
  vm.createContext(ctx);
  for (const f of ['Logic.gs', 'Code.gs', 'Bundle.gs']) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'apps-script', f), 'utf8'), ctx, { filename: f });
  }
  return {
    ctx, sheets, props, mails, alerts, prompts, dialogs,
    setServiceUrl: (u) => { serviceUrl = u; },
    get: (params) => ctx.doGet({ parameter: params }).body,
    setNow: (t) => { now = t; },
    post: (body) => JSON.parse(ctx.doPost({ postData: { contents: JSON.stringify(body) } }).body)
  };
}

function unescapeHtml(s) { return s.replace(/&lt;/g, '<').replace(/&amp;/g, '&'); }

/** Decode the invite from the last "add member / reset key" dialog. */
function lastInvite(env) {
  const html = unescapeHtml(env.dialogs[env.dialogs.length - 1].html);
  const code = html.match(/FUT1\.([A-Za-z0-9_-]+)/)[1];
  return { text: html, code: 'FUT1.' + code, ...JSON.parse(Buffer.from(code, 'base64url').toString('utf8')) };
}

function iso(t) { return new Date(t).toISOString().slice(0, 19) + 'Z'; }

test('setup, members, uploads, calibration and panel', () => {
  const env = makeEnv();
  const T0 = Date.UTC(2026, 11, 1, 0, 0);
  env.ctx.setupSheets();
  assert.ok(env.sheets['面板'] && env.sheets['设置'] && env.sheets['明细']);
  assert.ok(!env.sheets.Sheet1, 'default empty sheet removed');

  const keys = {};
  for (const [name, owner] of [['车主', 'YES'], ['张三', 'NO'], ['李四', 'NO']]) {
    env.prompts.push(name, owner);
    env.ctx.addMember();
    keys[name] = lastInvite(env).k;
  }
  assert.ok(!Object.values(env.props).some((v) => Object.values(keys).some((k) => v.includes(k))), 'raw keys never stored');

  // ping and auth
  assert.deepStrictEqual(env.post({ key: keys['张三'], ping: true }), { ok: true, member: '张三', owner: false });
  assert.strictEqual(env.post({ key: 'nope', ping: true }).ok, false);
  assert.strictEqual(env.post({ key: keys['张三'], device_id: 'bad id!', rows: [] }).ok, false);

  // simulate 3 days: every 2 hours the owner reads quota; members use opus/sonnet in between
  const H = 3600e3, reset = T0 + 6 * 864e5;
  let used = { 'Claude and GPT Models': 2, 'Gemini Models': 1 };
  const dev = { 车主: 'dev-owner-1', 张三: 'dev-zhang-1', 李四: 'dev-li-0001' };
  const rowsBy = { 车主: [], 张三: [], 李四: [] };
  const plan = { 车主: ['claude-sonnet-4-6', 0.2e6], 张三: ['claude-opus-4-6', 0.3e6], 李四: ['gemini-3-flash', 1e6] };
  for (let k = 0; k < 36; k++) {
    const t = T0 + k * 2 * H;
    env.setNow(t);
    const quota = { captured_at: iso(t), source: 'agy', groups: Object.keys(used).map((g) => ({
      name: g, buckets: [{ window: 'weekly', used_pct: used[g], reset_at: iso(reset) }, { window: '5h', used_pct: 10, reset_at: iso(t + 3 * H) }]
    })) };
    const r = env.post({ key: keys['车主'], device_id: dev['车主'], device: 'PC', platform: 'windows', rows: [], quota });
    assert.ok(r.ok && r.quota, JSON.stringify(r));
    // usage in the next 2h, varying amounts so the fit is identifiable
    const f = 0.5 + ((k * 7) % 5) / 4;
    for (const m of Object.keys(plan)) {
      const [model, outTok] = plan[m];
      const scale = m === '张三' ? f : 2 - f / 2;
      const b = iso(t + 20 * 60e3);
      rowsBy[m].push([b, model, 0, 0, Math.round(outTok * scale / 5), 3]); // output x5 = units
    }
    const unitsOpus = 0.3e6 * f, unitsSonnet = 0.2e6 * (2 - f / 2);
    used['Claude and GPT Models'] += (unitsOpus * 4.8 + unitsSonnet * 1.0) / 1e6;
    used['Gemini Models'] += 1e6 * (2 - f / 2) * 0.3 / 1e6;
    env.setNow(t + 30 * 60e3);
    for (const m of Object.keys(plan)) {
      const resp = env.post({ key: keys[m], device_id: dev[m], device: m + '-PC', platform: 'macos', rows: rowsBy[m].slice(-1), last_event_at: iso(t) });
      assert.ok(resp.ok, JSON.stringify(resp));
    }
  }
  // resend of an existing bucket overwrites (idempotent), not duplicates
  const before = env.sheets['明细'].getLastRow();
  env.post({ key: keys['张三'], device_id: dev['张三'], rows: rowsBy['张三'].slice(-3) });
  assert.strictEqual(env.sheets['明细'].getLastRow(), before);
  // a member cannot overwrite another member's rows by reusing their device_id
  env.post({ key: keys['李四'], device_id: dev['张三'], rows: [rowsBy['张三'][0]] });
  assert.strictEqual(env.sheets['明细'].getLastRow(), before + 1);
  env.sheets['明细'].set(before + 1, 1, ''); // drop the probe row again
  env.sheets['明细'].cells.length = before;

  env.setNow(T0 + 36 * 2 * H + 2 * H);
  env.ctx.refreshNow();
  const panel = env.sheets['面板'];
  const dump = panel.cells.map((r) => (r || []).map((v) => (typeof v === 'string' && v.startsWith('=') ? '[bar]' : v)).join(' | ')).join('\n');
  console.log(dump);

  const calib = env.sheets['校准记录'].cells.slice(1).filter((r) => r && r[0] === 'Claude/GPT');
  const w = Object.fromEntries(calib.map((r) => [r[4], r[5]]));
  assert.strictEqual(calib[0][1], '已校准', dump);
  assert.ok(Math.abs(w['claude-opus-4-6'] / w['claude-sonnet-4-6'] - 4.8) < 0.5, JSON.stringify(w));

  const rowOf = (label) => panel.cells.findIndex((r) => r && String(r[0]).startsWith(label)) + 1;
  const pct = (r, c) => Number(String(panel.text(r, c)).replace(/[^\d.]/g, ''));
  const zhang = rowOf('张三'), owner = rowOf('车主（车主）'), li = rowOf('李四'), un = rowOf('未归属'), tot = rowOf('合计');
  assert.ok(zhang && owner && li && un && tot, dump);
  const sum = pct(zhang, 2) + pct(owner, 2) + pct(li, 2) + pct(un, 2);
  assert.ok(Math.abs(sum - pct(tot, 2)) < 0.5, `members + 未归属 = official (${sum} vs ${pct(tot, 2)})`);
  assert.ok(pct(zhang, 2) > pct(owner, 2), 'opus user carries more of Claude/GPT pool');
  assert.ok(String(panel.text(zhang, 3)).startsWith('=SPARKLINE('));
  const linkRow = panel.cells.findIndex((r) => r && /^其他额度/.test(String(r[0]))) + 1;
  assert.ok(linkRow > 0, 'other-quota pointer present');
  assert.deepStrictEqual(panel.cells[linkRow].slice(0, 4).map((v) => String(v).match(/HYPERLINK\("([^"]+)"/)[1]),
    ['https://gemini.google.com', 'https://notebooklm.google.com', 'https://colab.research.google.com', 'https://one.google.com']);
  assert.ok(env.sheets['面板'].bg[`${zhang},2`], 'over fair share is highlighted');

  // alerts were emailed to the owner once, and not again on the next refresh
  assert.ok(env.mails.length >= 1);
  assert.match(env.mails.map((m) => m.body).join('\n'), /张三 在 Claude\/GPT 组/);
  const n = env.mails.length;
  env.ctx.refreshNow();
  assert.strictEqual(env.mails.length, n, 'no duplicate alerts');

  const clock = () => env.ctx.Date.now();
  // any member's device may report the shared pool
  const reading = (claude, gemini) => ({ source: 'agy', captured_at: iso(clock()), groups: [
    { name: 'Claude and GPT Models', buckets: [{ window: 'weekly', used_pct: claude, reset_at: iso(reset) }] },
    { name: 'Gemini Models', buckets: [{ window: 'weekly', used_pct: gemini, reset_at: iso(reset) }] }] });
  const readings = env.sheets['官方读数'].getLastRow();
  const cNow = used['Claude and GPT Models'], gNow = used['Gemini Models'];
  let resp = env.post({ key: keys['张三'], device_id: dev['张三'], rows: [], quota: reading(cNow + 1, gNow + 1) });
  assert.strictEqual(resp.quota, true, JSON.stringify(resp));
  assert.strictEqual(env.sheets['官方读数'].getLastRow(), readings + 2);
  assert.strictEqual(env.sheets['官方读数'].text(readings + 1, 9), '张三');
  assert.strictEqual(Date.parse(resp.quota_wanted_after), clock() + 10 * 60e3, 'next reading wanted in 10 min');
  // a second device reporting right after is not stored
  resp = env.post({ key: keys['李四'], device_id: dev['李四'], rows: [], quota: reading(cNow + 1, gNow + 1) });
  assert.strictEqual(resp.quota, false);
  assert.strictEqual(env.sheets['官方读数'].getLastRow(), readings + 2);
  // 10 minutes later a member reads a clearly lower number in the same cycle: panel warns
  env.setNow(clock() + 10 * 60e3);
  resp = env.post({ key: keys['李四'], device_id: dev['李四'], rows: [], quota: reading(cNow - 9, gNow + 1) });
  assert.strictEqual(resp.quota, true);
  env.ctx.refreshNow();
  assert.ok(panel.cells.some((r) => r && /不同成员读到的官方额度对不上.*张三.*李四/.test(String(r[0]))), 'conflict shown');
  // owner can restrict readings to the owner device
  env.sheets['设置'].set(14, 2, '仅车主');
  env.setNow(clock() + 10 * 60e3);
  const n2 = env.sheets['官方读数'].getLastRow();
  resp = env.post({ key: keys['张三'], device_id: dev['张三'], rows: [], quota: reading(cNow + 2, gNow + 2) });
  assert.strictEqual(resp.quota, false);
  assert.strictEqual(env.sheets['官方读数'].getLastRow(), n2);
  assert.ok(Date.parse(resp.quota_wanted_after) > clock() + 6 * 864e5, 'non-owner is told not to bother');
  env.sheets['设置'].set(14, 2, '所有成员');

  // the weekly reset arrives: next refresh archives the finished cycle
  env.setNow(reset + 30 * 60e3);
  env.post({ key: keys['车主'], device_id: dev['车主'], rows: [], quota: { captured_at: iso(reset + 30 * 60e3), groups: [
    { name: 'Claude and GPT Models', buckets: [{ window: 'weekly', used_pct: 0.5, reset_at: iso(reset + 7 * 864e5) }] },
    { name: 'Gemini Models', buckets: [{ window: 'weekly', used_pct: 0.2, reset_at: iso(reset + 7 * 864e5) }] }] } });
  env.ctx.refreshNow();
  const hist = env.sheets['历史周期'].cells.slice(1).filter(Boolean);
  assert.ok(hist.some((r) => r[2] === 'Claude/GPT' && r[3] === '张三' && r[4] > 0), JSON.stringify(hist));
});

test('stale member is flagged red and alerted', () => {
  const env = makeEnv();
  const T0 = Date.UTC(2026, 11, 1);
  env.ctx.setupSheets();
  env.prompts.push('王五', 'NO');
  env.ctx.addMember();
  const key = lastInvite(env).k;
  env.setNow(T0);
  env.post({ key, device_id: 'dev-wang-01', rows: [] });
  env.setNow(T0 + 30 * 3600e3);
  env.ctx.refreshNow();
  const panel = env.sheets['面板'];
  const r = panel.cells.findIndex((row) => row && row[0] === '王五') + 1;
  assert.match(String(panel.text(r, 6)), /^⚠ 1 天前/);
  assert.match(env.mails.map((m) => m.body).join('\n'), /王五 的插件已 1 天没有同步/);
});

test('invite message and one-line installers', () => {
  const env = makeEnv();
  env.ctx.setupSheets();
  env.prompts.push('张三', 'NO');
  env.ctx.addMember();
  const inv = lastInvite(env);
  assert.deepStrictEqual([inv.m, inv.e, inv.o], ['张三', 'https://script.google.com/macros/s/FAKE/exec', 0]);
  assert.match(inv.k, /^[0-9a-f]{40}$/);
  assert.strictEqual(env.post({ key: inv.k, ping: true }).member, '张三');
  // the message carries both one-liners; the invite is never part of a URL
  assert.ok(inv.text.includes(`$env:FUT_INVITE='${inv.code}'; irm 'https://script.google.com/macros/s/FAKE/exec?a=win' | iex`));
  assert.ok(inv.text.includes(`curl -fsSL 'https://script.google.com/macros/s/FAKE/exec?a=sh' | FUT_INVITE='${inv.code}' bash`));
  assert.ok(!/\?[^' ]*FUT1\./.test(inv.text), 'invite must not appear in a query string');

  // owner flag travels in the invite; reset key replaces the old one
  env.prompts.push('我', 'YES');
  env.ctx.addMember();
  assert.strictEqual(lastInvite(env).o, 1);
  env.prompts.push('张三');
  env.ctx.resetMemberKey();
  const again = lastInvite(env);
  assert.notStrictEqual(again.k, inv.k);
  assert.strictEqual(env.post({ key: inv.k, ping: true }).ok, false, 'old key revoked');

  // settings override wins; without any URL the dialog explains what to do instead
  env.sheets['设置'].set(16, 2, 'https://example.com/macros/s/OTHER/exec');
  env.prompts.push('李四', 'NO');
  env.ctx.addMember();
  assert.strictEqual(lastInvite(env).e, 'https://example.com/macros/s/OTHER/exec');
  env.sheets['设置'].set(16, 2, '');
  env.setServiceUrl('https://script.google.com/macros/s/FAKE/dev');
  env.prompts.push('王五', 'NO');
  env.ctx.addMember();
  const last = unescapeHtml(env.dialogs[env.dialogs.length - 1].html);
  assert.ok(!last.includes('FUT1.') && last.includes('重置成员密钥'), last);

  // GET serves installers with the plugin zip embedded
  const B = env.ctx.FUT_BUNDLE;
  const win = env.get({ a: 'win' }), sh = env.get({ a: 'sh' });
  assert.ok(win.includes(B.zip) && !win.includes('__FUT_'), 'win installer filled');
  assert.ok(!sh.includes('__FUT_') && sh.replace(/\n/g, '').includes(B.zip), 'sh installer filled');
  assert.ok(/^[\x09\x0a\x0d\x20-\x7e]*$/.test(win), 'windows installer is ASCII');
  assert.strictEqual(JSON.parse(env.get({})).plugin_version, B.version);
});

test('owner one-command setup: config endpoint, single-use setup token, auto sheets and trigger', () => {
  const env = makeEnv();
  const token = 'tok-' + crypto.randomBytes(12).toString('hex');
  const hash = crypto.createHash('sha256').update(token, 'utf8').digest('hex');
  vm.runInContext(`var FUT_CONFIG = ${JSON.stringify({ endpoint: 'https://script.google.com/macros/s/CFG/exec', setupHash: hash })};`, env.ctx);
  let triggers = 0;
  env.ctx.ScriptApp.newTrigger = () => ({ timeBased() { return this; }, everyMinutes() { return this; }, create() { triggers++; } });

  // opening a brand-new sheet creates the tabs without any menu click
  env.ctx.onOpen();
  assert.ok(env.sheets['设置'] && env.sheets['面板'], 'sheets created on open');

  assert.strictEqual(env.post({ setup: 'wrong', owner: '我' }).ok, false);
  const r = env.post({ setup: token, owner: '我' });
  assert.ok(r.ok, JSON.stringify(r));
  const inv = JSON.parse(Buffer.from(r.invite.slice(5), 'base64url').toString('utf8'));
  assert.deepStrictEqual([inv.m, inv.e, inv.o], ['我', 'https://script.google.com/macros/s/CFG/exec', 1]);
  assert.deepStrictEqual(env.post({ key: inv.k, ping: true }), { ok: true, member: '我', owner: true });
  assert.strictEqual(triggers, 1, 'refresh trigger installed by setup');
  assert.match(env.post({ setup: token, owner: '别人' }).error, /已经有车主/, 'token works only once');

  // members added later also get the config endpoint; the 设置 override still wins
  env.prompts.push('张三', 'NO');
  env.ctx.addMember();
  assert.strictEqual(lastInvite(env).e, 'https://script.google.com/macros/s/CFG/exec');

  // family summary for the plugin: on request (fresh re-renders), and piggybacked on every sync
  const zhangKey = lastInvite(env).k;
  const r2 = env.post({ key: zhangKey, summary: true, fresh: true });
  assert.ok(r2.ok && r2.summary, JSON.stringify(r2));
  assert.deepStrictEqual(r2.summary.members.map((m) => [m.name, m.owner]), [['我', true], ['张三', false]]);
  assert.ok('Claude/GPT' in r2.summary.groups && 'Gemini' in r2.summary.groups);
  assert.ok(!JSON.stringify(r2.summary).includes(zhangKey), 'no keys in the summary');
  const r3 = env.post({ key: zhangKey, device_id: 'dev-zhang-1', rows: [] });
  assert.deepStrictEqual(r3.summary.members.length, 2);
  assert.strictEqual(env.post({ key: 'bad', summary: true }).ok, false, 'summary needs a member key');
});

test('missing mail permission does not stop the refresh, and alerts retry once mail works', () => {
  const env = makeEnv();
  const T0 = Date.UTC(2026, 11, 1);
  env.ctx.setupSheets();
  env.prompts.push('王五', 'NO');
  env.ctx.addMember();
  const key = lastInvite(env).k;
  env.setNow(T0);
  env.post({ key, device_id: 'dev-wang-01', rows: [] });
  let denied = true;
  const realSend = env.ctx.MailApp.sendEmail;
  env.ctx.MailApp.sendEmail = (...a) => {
    if (denied) throw new Error('You do not have permission to call MailApp.sendEmail. Required permissions: https://www.googleapis.com/auth/script.send_mail');
    return realSend(...a);
  };
  env.setNow(T0 + 30 * 3600e3);          // 王五 is now stale -> an alert is due
  env.ctx.refreshNow();
  const summary = JSON.parse(env.props.SUMMARY);
  assert.strictEqual(summary.at, T0 + 30 * 3600e3, 'summary saved despite the mail error');
  assert.ok(env.props.MAIL_ERROR, 'mail error remembered');
  assert.strictEqual(env.mails.length, 0);
  env.ctx.refreshNow();                  // the panel now tells the owner what to do
  assert.ok(env.sheets['面板'].cells.some((r) => r && /提醒邮件发不出去（没有发邮件的权限）/.test(String(r[0]))));
  denied = false;                        // owner grants the permission
  env.setNow(T0 + 31 * 3600e3);
  env.ctx.refreshNow();
  assert.match(env.mails.map((m) => m.body).join('\n'), /王五 的插件已 1 天没有同步/, 'the held-back alert goes out');
  assert.ok(!env.props.MAIL_ERROR, 'error cleared');
});
