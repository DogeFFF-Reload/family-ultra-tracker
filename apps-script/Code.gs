/**
 * Family Ultra Tracker — Google Sheets receiver + dashboard.
 * Easiest: run `python tools/owner_setup.py` (creates the sheet, pushes this code with clasp,
 * deploys the web app and registers the owner). Manual route: paste Code.gs + Logic.gs +
 * Bundle.gs + appsscript.json, then Deploy > New deployment > Web app (Execute as: Me, Anyone).
 * tools/owner_setup.py also pushes a generated Config.gs: var FUT_CONFIG = {endpoint, setupHash}.
 */

var SH = {
  PANEL: '面板', SETTINGS: '设置', DEVICES: '设备', DETAILS: '明细',
  READINGS: '官方读数', CALIB: '校准记录', HISTORY: '历史周期'
};
var HEADERS = {};
HEADERS[SH.DEVICES] = ['设备键', '成员', '设备名', '系统', '插件版本', '最近同步', '最近使用(UTC)', 'device_id'];
HEADERS[SH.DETAILS] = ['键', '成员', 'device_id', '分桶(UTC)', '模型', '输入', '缓存读取', '输出', '调用次数'];
HEADERS[SH.READINGS] = ['读取时间(UTC)', '接收时间', '组', '原始组名', '窗口', '已用%', '重置时间(UTC)', '来源', '上报成员'];
HEADERS[SH.CALIB] = ['组', '状态', '样本数', '需要样本', '模型', '权重(%周额度/百万单位)', '可解释比例', '更新时间'];
HEADERS[SH.HISTORY] = ['周期起点', '周期结束', '组', '成员', '用了全车周额度≈%', '加权单位'];

var SETTING_ROWS = [
  ['邮件通知车主', '是', '是/否：超份额、全车用量高、设备掉线时发邮件给部署者'],
  ['Webhook 地址', '', '可选：Bark、Server酱等，POST JSON {title,text,body,desp,content}'],
  ['公平份额(%)', '', '留空 = 100 ÷ 成员数'],
  ['周期天数', 7, '官方周额度的周期长度'],
  ['掉线阈值(小时)', 24, '最近同步超过这个时间标红并提醒'],
  ['全车用量提醒(%)', 80, '某组全车周已用超过这个值时提醒'],
  ['输入折算', 1, '加权单位 = 输入×此值 + 输出×输出折算 + 缓存读取×缓存折算'],
  ['输出折算', 5, ''],
  ['缓存读取折算', 0.1, ''],
  ['分组规则', 'Claude/GPT=claude|gpt; Gemini=gemini', '模型名正则；以后按实测调整'],
  ['手动周期起点 Claude/GPT', '', '可选：车主手动指定（日期时间）'],
  ['手动周期起点 Gemini', '', '可选：车主手动指定（日期时间）'],
  ['明细保留天数', 60, '更早的明细每天清理一次'],
  ['官方读数来源', '所有成员', '所有成员/仅车主：谁的电脑可以上报官方额度（装了 agy 的才会上报）'],
  ['官方读数间隔(分钟)', 10, '全家合计多久要一次新读数；各设备按表格的回复错开读取'],
  ['接口地址', '', '留空 = 自动用网页应用地址（https://script.google.com/macros/s/.../exec）；邀请码和安装命令里用它']
];
var MEMBER_COL = 5; // E: 成员 | 车主 | 密钥后4位 | 添加时间
var BUCKET_MS_DEFAULT = 10 * 60e3;

// ================================================================== menu

function onOpen() {
  try { if (!SpreadsheetApp.getActive().getSheetByName(SH.SETTINGS)) ensureSheets_(); } catch (e) { console.error(e); }
  SpreadsheetApp.getUi().createMenu('家庭额度面板')
    .addItem('添加成员（生成安装消息）', 'addMember')
    .addItem('重置成员密钥', 'resetMemberKey')
    .addItem('删除成员', 'removeMember')
    .addSeparator()
    .addItem('立即刷新面板', 'refreshNow')
    .addItem('发送测试通知', 'testNotify')
    .addSeparator()
    .addItem('重新初始化表格（一般不需要）', 'setupSheets')
    .addItem('重新安装定时刷新（一般不需要）', 'installTriggers')
    .addToUi();
}

function setupSheets() {
  ensureSheets_();
  ensureTrigger_();
  renderPanel_(true);
  SpreadsheetApp.getUi().alert('表格已初始化，定时刷新已安装。下一步：菜单“添加成员”。');
}

/** Create the sheets and headers if missing. No UI, so it also runs from onOpen and the web app. */
function ensureSheets_() {
  var ss = SpreadsheetApp.getActive();
  [SH.PANEL, SH.SETTINGS, SH.DEVICES, SH.DETAILS, SH.READINGS, SH.CALIB, SH.HISTORY].forEach(function (name) {
    var sh = ss.getSheetByName(name) || ss.insertSheet(name);
    if (HEADERS[name] && sh.getLastRow() === 0) {
      sh.appendRow(HEADERS[name]);
      sh.setFrozenRows(1);
      sh.getRange(1, 1, 1, HEADERS[name].length).setFontWeight('bold');
    }
  });
  ss.getSheetByName(SH.DETAILS).getRange('A:E').setNumberFormat('@');
  ss.getSheetByName(SH.READINGS).getRange('A:A').setNumberFormat('@');
  ss.getSheetByName(SH.READINGS).getRange('G:G').setNumberFormat('@');
  ss.getSheetByName(SH.DEVICES).getRange('G:H').setNumberFormat('@');
  var st = ss.getSheetByName(SH.SETTINGS);
  if (st.getLastRow() === 0) {
    st.getRange(1, 1, SETTING_ROWS.length, 3).setValues(SETTING_ROWS);
    st.getRange(1, MEMBER_COL, 1, 4).setValues([['成员', '车主', '密钥后4位', '添加时间']]).setFontWeight('bold');
    st.setColumnWidth(1, 190); st.setColumnWidth(2, 260); st.setColumnWidth(3, 360);
    st.getRange(1, 1, SETTING_ROWS.length, 1).setFontWeight('bold');
  }
  var def = ss.getSheetByName('Sheet1') || ss.getSheetByName('工作表1');
  if (def && def.getLastRow() === 0 && ss.getSheets().length > 1) ss.deleteSheet(def);
  ss.setActiveSheet(ss.getSheetByName(SH.PANEL));
  ss.moveActiveSheet(1);
}

/** The 30-minute refresh trigger; installed automatically by setup and when adding members. */
function ensureTrigger_() {
  var has = ScriptApp.getProjectTriggers().some(function (t) { return t.getHandlerFunction() === 'scheduledRefresh'; });
  if (!has) ScriptApp.newTrigger('scheduledRefresh').timeBased().everyMinutes(30).create();
  return !has;
}

// ================================================================== members & keys

function sha256Hex_(text) {
  var bytes = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, text, Utilities.Charset.UTF_8);
  return bytes.map(function (b) { return ('0' + (b & 0xff).toString(16)).slice(-2); }).join('');
}

function readMembers_() {
  var st = SpreadsheetApp.getActive().getSheetByName(SH.SETTINGS);
  var last = st.getLastRow();
  if (last < 2) return [];
  return st.getRange(2, MEMBER_COL, last - 1, 4).getValues()
    .filter(function (r) { return String(r[0]).trim(); })
    .map(function (r, i) { return { name: String(r[0]).trim(), owner: String(r[1]).trim() === '是', row: i + 2 }; });
}

function newKeyFor_(member) {
  var props = PropertiesService.getScriptProperties();
  var all = props.getProperties();
  Object.keys(all).forEach(function (k) {
    if (k.indexOf('KEY_') === 0) {
      try { if (JSON.parse(all[k]).member === member) props.deleteProperty(k); } catch (e) {}
    }
  });
  var key = (Utilities.getUuid() + Utilities.getUuid()).replace(/-/g, '').slice(0, 40);
  props.setProperty('KEY_' + sha256Hex_(key), JSON.stringify({ member: member }));
  return key;
}

/** The deployed /exec URL: the 设置 override, then Config.gs from owner_setup, then Apps Script's guess. */
function endpointUrl_() {
  var manual = String(readSettings_().endpoint || '').trim();
  if (/^https:\/\//.test(manual)) return manual;
  if (typeof FUT_CONFIG !== 'undefined' && /^https:\/\/.*\/exec$/.test(String(FUT_CONFIG.endpoint || ''))) return FUT_CONFIG.endpoint;
  var url = '';
  try { url = ScriptApp.getService().getUrl() || ''; } catch (e) {}
  return /\/exec$/.test(url) ? url : '';
}

/** FUT1.<base64url JSON>: member, endpoint, key and owner flag in one string to paste. */
function makeInvite_(member, endpoint, key, owner) {
  var json = JSON.stringify({ m: member, e: endpoint, k: key, o: owner ? 1 : 0 });
  return 'FUT1.' + Utilities.base64EncodeWebSafe(json, Utilities.Charset.UTF_8).replace(/=+$/, '');
}

function installMessage_(member, endpoint, invite) {
  return member + '，这是家庭额度插件的安装方法（只发给你本人，不要转发或发到群里）：\n\n' +
    '【Windows】右键“开始”按钮 → 选“终端”（或“Windows PowerShell”），粘贴下面一整行，按回车：\n' +
    "$env:FUT_INVITE='" + invite + "'; irm '" + endpoint + "?a=win' | iex\n\n" +
    '【Mac】打开“终端”App，粘贴下面一整行，按回车：\n' +
    "curl -fsSL '" + endpoint + "?a=sh' | FUT_INVITE='" + invite + "' bash\n\n" +
    '装完后重新打开 Antigravity，随便聊一句就行。以后要升级插件，再运行一次同样的命令。\n\n' +
    '如果上面的命令用不了：向车主要安装包，双击里面的“安装.cmd”（Mac 运行 install.sh），粘贴这个邀请码：\n' + invite;
}

function showKey_(member, key, owner) {
  var endpoint = endpointUrl_();
  var text, title;
  if (endpoint) {
    text = installMessage_(member, endpoint, makeInvite_(member, endpoint, key, owner));
    title = '发给「' + member + '」的安装消息（只显示这一次）';
  } else {
    text = '成员「' + member + '」的密钥：' + key + '\n\n还没找到网页应用地址，所以没法生成一行安装命令。\n' +
      '请先“部署 > 新建部署 > 网页应用”（或在“设置”表填“接口地址”），再用菜单“重置成员密钥”生成安装消息。';
    title = '「' + member + '」的密钥（只显示这一次）';
  }
  var esc = text.replace(/&/g, '&amp;').replace(/</g, '&lt;');
  var html = HtmlService.createHtmlOutput(
    '<div style="font:13px sans-serif">' +
    '<p>整段复制后<b>私聊</b>发给对方。关掉这个窗口后就看不到了，丢了可以“重置成员密钥”。</p>' +
    '<textarea id="t" readonly style="width:100%;height:300px;font:12px monospace">' + esc + '</textarea>' +
    '<p><button onclick="var t=document.getElementById(\'t\');t.select();document.execCommand(\'copy\');this.textContent=\'已复制\'">复制全部</button></p></div>'
  ).setWidth(720).setHeight(440);
  SpreadsheetApp.getUi().showModalDialog(html, title);
}

function addMember() {
  var ui = SpreadsheetApp.getUi();
  var res = ui.prompt('添加成员', '成员名（安装插件时要填一模一样的名字）：', ui.ButtonSet.OK_CANCEL);
  if (res.getSelectedButton() !== ui.Button.OK) return;
  var name = res.getResponseText().trim();
  if (!name) return;
  if (readMembers_().some(function (m) { return m.name === name; })) {
    ui.alert('已有同名成员；如需新密钥请用“重置成员密钥”。');
    return;
  }
  var owner = ui.alert('「' + name + '」是车主吗？', ui.ButtonSet.YES_NO) === ui.Button.YES;
  var key = addMemberRow_(name, owner);
  try { ensureTrigger_(); } catch (e) { console.error(e); }
  showKey_(name, key, owner);
  renderPanel_(true);
}

function addMemberRow_(name, owner) {
  var key = newKeyFor_(name);
  var st = SpreadsheetApp.getActive().getSheetByName(SH.SETTINGS);
  var row = Math.max(2, readMembers_().reduce(function (a, m) { return Math.max(a, m.row); }, 1) + 1);
  st.getRange(row, MEMBER_COL, 1, 4).setValues([[name, owner ? '是' : '否', '…' + key.slice(-4), new Date()]]);
  return key;
}

/**
 * One-time owner bootstrap from tools/owner_setup.py: it generated a random token, pushed only its
 * SHA-256 in Config.gs, and now POSTs the token. Works once, and only while the sheet has no owner.
 */
function handleSetup_(body) {
  if (typeof FUT_CONFIG === 'undefined' || !FUT_CONFIG.setupHash) return { ok: false, error: '这个部署没有一键设置码' };
  if (typeof body.setup !== 'string' || body.setup.length > 200 || sha256Hex_(body.setup) !== FUT_CONFIG.setupHash) {
    return { ok: false, error: '一键设置码不对' };
  }
  var name = String(body.owner || '').trim().slice(0, 40);
  if (!name) return { ok: false, error: '缺少车主名字' };
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(25000)) return { ok: false, error: '服务器忙，稍后再试' };
  try {
    ensureSheets_();
    if (readMembers_().some(function (m) { return m.owner; })) return { ok: false, error: '表格里已经有车主了，一键设置只能用一次' };
    if (readMembers_().some(function (m) { return m.name === name; })) return { ok: false, error: '已有同名成员' };
    var key = addMemberRow_(name, true);
    ensureTrigger_();
    var endpoint = endpointUrl_();
    return { ok: true, member: name, invite: makeInvite_(name, endpoint, key, true),
      spreadsheet_url: SpreadsheetApp.getActive().getUrl() };
  } finally {
    lock.releaseLock();
  }
}

function resetMemberKey() {
  var ui = SpreadsheetApp.getUi();
  var res = ui.prompt('重置成员密钥', '成员名：', ui.ButtonSet.OK_CANCEL);
  if (res.getSelectedButton() !== ui.Button.OK) return;
  var m = readMembers_().filter(function (x) { return x.name === res.getResponseText().trim(); })[0];
  if (!m) { ui.alert('找不到这个成员'); return; }
  var key = newKeyFor_(m.name);
  SpreadsheetApp.getActive().getSheetByName(SH.SETTINGS).getRange(m.row, MEMBER_COL + 2).setValue('…' + key.slice(-4));
  showKey_(m.name, key, m.owner);
}

function removeMember() {
  var ui = SpreadsheetApp.getUi();
  var res = ui.prompt('删除成员', '成员名（已上传的明细会保留）：', ui.ButtonSet.OK_CANCEL);
  if (res.getSelectedButton() !== ui.Button.OK) return;
  var m = readMembers_().filter(function (x) { return x.name === res.getResponseText().trim(); })[0];
  if (!m) { ui.alert('找不到这个成员'); return; }
  newKeyFor_(m.name); // invalidates the old key
  var props = PropertiesService.getScriptProperties(), all = props.getProperties();
  Object.keys(all).forEach(function (k) {
    if (k.indexOf('KEY_') === 0) { try { if (JSON.parse(all[k]).member === m.name) props.deleteProperty(k); } catch (e) {} }
  });
  SpreadsheetApp.getActive().getSheetByName(SH.SETTINGS).getRange(m.row, MEMBER_COL, 1, 4).clearContent();
  renderPanel_(true);
}

function authenticate_(key) {
  if (!key || typeof key !== 'string' || key.length > 200) return null;
  var raw = PropertiesService.getScriptProperties().getProperty('KEY_' + sha256Hex_(key));
  if (!raw) return null;
  var member = JSON.parse(raw).member;
  var m = readMembers_().filter(function (x) { return x.name === member; })[0];
  if (!m) return null;
  return { member: member, owner: m.owner };
}

// ================================================================== web app

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

/**
 * GET ?a=win / ?a=sh returns the one-line installer (plugin zip embedded, see Bundle.gs).
 * It contains no secrets: the member's invite stays in their own terminal, never in the URL.
 */
function doGet(e) {
  var a = e && e.parameter ? e.parameter.a : '';
  if (a === 'win' || a === 'sh') {
    var text;
    if (typeof FUT_BUNDLE === 'undefined') {
      text = a === 'win'
        ? "Write-Host 'The family sheet has no Bundle.gs yet: ask the owner to paste it and redeploy.' -ForegroundColor Red"
        : "echo 'The family sheet has no Bundle.gs yet: ask the owner to paste it and redeploy.' >&2; exit 1";
    } else {
      text = FUT_renderBootstrap(a, FUT_BUNDLE);
    }
    return ContentService.createTextOutput(text).setMimeType(ContentService.MimeType.TEXT);
  }
  return json_({ ok: true, service: 'family-ultra-tracker',
    plugin_version: typeof FUT_BUNDLE === 'undefined' ? null : FUT_BUNDLE.version });
}

function doPost(e) {
  var body;
  try { body = JSON.parse(e.postData.contents); } catch (err) { return json_({ ok: false, error: '请求不是 JSON' }); }
  if (body && body.setup != null) return json_(handleSetup_(body));
  var auth = authenticate_(body.key);
  if (!auth) return json_({ ok: false, error: '密钥无效或成员已删除' });
  if (body.ping) return json_({ ok: true, member: auth.member, owner: auth.owner });
  if (body.summary) {
    // family view for the plugin (chat command / status line); fresh=true re-renders if older than 2 min
    var last = Number(PropertiesService.getScriptProperties().getProperty('LAST_RENDER') || 0);
    if (body.fresh && Date.now() - last > 120e3) { try { renderPanel_(false); } catch (err) { console.error(err); } }
    return json_({ ok: true, member: auth.member, summary: storedSummary_() });
  }

  var deviceId = String(body.device_id || '').slice(0, 64);
  if (!/^[A-Za-z0-9_-]{6,64}$/.test(deviceId)) return json_({ ok: false, error: 'device_id 无效' });
  var rows = validRows_(body.rows);
  if (rows === null) return json_({ ok: false, error: 'rows 格式不对或超过 3000 行' });

  var lock = LockService.getScriptLock();
  if (!lock.tryLock(25000)) return json_({ ok: false, error: '服务器忙，稍后自动重试' });
  var hasQuota = false, S = readSettings_(), props = PropertiesService.getScriptProperties();
  var mayReport = S.readingSource !== '仅车主' || auth.owner;
  try {
    upsertDevice_(auth.member, deviceId, body);
    if (rows.length) upsertDetails_(auth.member, deviceId, rows);
    if (body.quota && mayReport) hasQuota = appendReadings_(body.quota, auth.member, S.readingMinutes) > 0;
  } finally {
    lock.releaseLock();
  }
  var lastRender = Number(props.getProperty('LAST_RENDER') || 0);
  if (hasQuota || Date.now() - lastRender > 10 * 60e3) {
    try { renderPanel_(false); } catch (err) { console.error(err); }
  }
  // tell the device when the family next needs an official reading, so devices take turns
  var wantedAfter = mayReport
    ? Number(props.getProperty('LAST_READING_AT') || 0) + S.readingMinutes * 60e3
    : Date.now() + 7 * 864e5;
  return json_({ ok: true, accepted: rows.length, quota: hasQuota,
    quota_wanted_after: new Date(wantedAfter).toISOString().slice(0, 19) + 'Z', summary: storedSummary_() });
}

function storedSummary_() {
  try { return JSON.parse(PropertiesService.getScriptProperties().getProperty('SUMMARY') || 'null'); } catch (e) { return null; }
}

var ISO_RE_ = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/;

function validRows_(rows) {
  if (rows == null) return [];
  if (!Array.isArray(rows) || rows.length > 3000) return null;
  var out = [];
  for (var i = 0; i < rows.length; i++) {
    var r = rows[i];
    if (!Array.isArray(r) || r.length < 6 || !ISO_RE_.test(String(r[0]))) return null;
    var nums = [r[2], r[3], r[4], r[5]].map(Number);
    if (nums.some(function (n) { return !isFinite(n) || n < 0 || n > 1e12; })) return null;
    out.push([String(r[0]), String(r[1]).slice(0, 100)].concat(nums));
  }
  return out;
}

function upsertDevice_(member, deviceId, body) {
  var sh = SpreadsheetApp.getActive().getSheetByName(SH.DEVICES);
  var key = member + '|' + deviceId;
  var vals = [key, member, String(body.device || '').slice(0, 60), String(body.platform || '').slice(0, 20),
    String(body.plugin_version || '').slice(0, 20), new Date(), String(body.last_event_at || ''), deviceId];
  var last = sh.getLastRow();
  var keys = last > 1 ? sh.getRange(2, 1, last - 1, 1).getValues() : [];
  for (var i = 0; i < keys.length; i++) {
    if (keys[i][0] === key) { sh.getRange(i + 2, 1, 1, vals.length).setValues([vals]); return; }
  }
  sh.appendRow(vals);
}

function upsertDetails_(member, deviceId, rows) {
  var sh = SpreadsheetApp.getActive().getSheetByName(SH.DETAILS);
  var width = HEADERS[SH.DETAILS].length;
  var last = sh.getLastRow();
  var existing = last > 1 ? sh.getRange(2, 1, last - 1, 1).getValues() : [];
  var rowOf = {};
  existing.forEach(function (k, i) { rowOf[k[0]] = i + 2; });
  var updates = {}, appends = [], appendIdx = {};
  rows.forEach(function (r) {
    var key = member + '|' + deviceId + '|' + r[0] + '|' + r[1];
    var vals = [key, member, deviceId, r[0], r[1], r[2], r[3], r[4], r[5]];
    if (rowOf[key]) updates[rowOf[key]] = vals;
    else if (appendIdx[key] != null) appends[appendIdx[key]] = vals;
    else { appendIdx[key] = appends.length; appends.push(vals); }
  });
  var updRows = Object.keys(updates).map(Number);
  if (updRows.length > 30) {
    var all = sh.getRange(2, 1, last - 1, width).getValues();
    updRows.forEach(function (r) { all[r - 2] = updates[r]; });
    sh.getRange(2, 1, all.length, width).setValues(all);
  } else {
    updRows.forEach(function (r) { sh.getRange(r, 1, 1, width).setValues([updates[r]]); });
  }
  if (appends.length) sh.getRange(last + 1, 1, appends.length, width).setValues(appends);
}

/**
 * Store one official reading. Any family device may report the shared pool; readings closer
 * together than half the requested interval are dropped to keep the sheet small.
 */
function appendReadings_(quota, member, minutes) {
  if (!quota || !Array.isArray(quota.groups)) return 0;
  var props = PropertiesService.getScriptProperties();
  var lastAt = Number(props.getProperty('LAST_READING_AT') || 0);
  if (Date.now() - lastAt < (minutes || 10) * 30e3) return 0;
  var captured = ISO_RE_.test(String(quota.captured_at)) ? String(quota.captured_at) : new Date().toISOString().slice(0, 19) + 'Z';
  var out = [];
  quota.groups.forEach(function (g) {
    (g.buckets || []).forEach(function (b) {
      var used = Number(b.used_pct);
      if (!isFinite(used)) return;
      out.push([captured, new Date(), FUT_officialGroup(g.name), String(g.name).slice(0, 60), String(b.window || ''),
        used, ISO_RE_.test(String(b.reset_at)) ? String(b.reset_at) : '', String(quota.source || '').slice(0, 20),
        String(member || '')]);
    });
  });
  if (!out.length) return 0;
  var sh = SpreadsheetApp.getActive().getSheetByName(SH.READINGS);
  sh.getRange(sh.getLastRow() + 1, 1, out.length, out[0].length).setValues(out);
  props.setProperty('LAST_READING_AT', String(Date.now()));
  return out.length;
}

// ================================================================== settings & data readers

function readSettings_() {
  var st = SpreadsheetApp.getActive().getSheetByName(SH.SETTINGS);
  var vals = st.getRange(1, 1, SETTING_ROWS.length, 2).getValues();
  var map = {};
  vals.forEach(function (r) { map[String(r[0]).trim()] = r[1]; });
  function num(label, def) { var v = Number(map[label]); return map[label] === '' || !isFinite(v) ? def : v; }
  function time(label) {
    var v = map[label];
    if (v instanceof Date) return v.getTime();
    var t = v ? Date.parse(v) : NaN;
    return isFinite(t) ? t : null;
  }
  var rules = String(map['分组规则'] || '').split(';').map(function (part) {
    var i = part.indexOf('=');
    return i > 0 ? { group: part.slice(0, i).trim(), pattern: part.slice(i + 1).trim() } : null;
  }).filter(function (r) { return r && r.group && r.pattern; });
  return {
    email: String(map['邮件通知车主']).trim() !== '否',
    webhook: String(map['Webhook 地址'] || '').trim(),
    fairShare: num('公平份额(%)', null),
    days: num('周期天数', 7),
    staleHours: num('掉线阈值(小时)', 24),
    poolWarnPct: num('全车用量提醒(%)', 80),
    factors: { input: num('输入折算', 1), output: num('输出折算', 5), cache: num('缓存读取折算', 0.1) },
    rules: rules.length ? rules : FUT_DEFAULT_GROUP_RULES,
    manual: { 'Claude/GPT': time('手动周期起点 Claude/GPT'), 'Gemini': time('手动周期起点 Gemini') },
    keepDays: num('明细保留天数', 60),
    readingSource: String(map['官方读数来源'] || '').trim() === '仅车主' ? '仅车主' : '所有成员',
    readingMinutes: Math.max(5, num('官方读数间隔(分钟)', 10)),
    endpoint: String(map['接口地址'] || '').trim()
  };
}

function readRows_(name) {
  var sh = SpreadsheetApp.getActive().getSheetByName(name);
  var last = sh.getLastRow();
  return last > 1 ? sh.getRange(2, 1, last - 1, HEADERS[name].length).getValues() : [];
}

function readDetails_(S) {
  return readRows_(SH.DETAILS).map(function (r) {
    var row = { input: Number(r[5]), cache: Number(r[6]), output: Number(r[7]) };
    return {
      member: r[1], t: Date.parse(r[3]), model: String(r[4]),
      group: FUT_groupForModel(r[4], S.rules), units: FUT_units(row, S.factors), tokens: row.input + row.output
    };
  }).filter(function (u) { return isFinite(u.t); });
}

function readReadings_() {
  return readRows_(SH.READINGS).map(function (r) {
    return { t: Date.parse(r[0]), group: r[2], window: r[4], used: Number(r[5]), resetAt: r[6] ? Date.parse(r[6]) : 0,
      member: String(r[8] || '') };
  }).filter(function (x) { return isFinite(x.t) && isFinite(x.used); });
}

function readDevices_() {
  return readRows_(SH.DEVICES).map(function (r) {
    return { member: r[1], device: r[2], lastSync: r[5] instanceof Date ? r[5].getTime() : Date.parse(r[5]) };
  });
}

// ================================================================== panel

function refreshNow() { renderPanel_(true); }

function scheduledRefresh() {
  renderPanel_(true);
  var props = PropertiesService.getScriptProperties();
  var today = new Date().toISOString().slice(0, 10);
  if (props.getProperty('LAST_PRUNE') !== today) {
    pruneDetails_();
    props.setProperty('LAST_PRUNE', today);
  }
}

function installTriggers() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'scheduledRefresh') ScriptApp.deleteTrigger(t);
  });
  ensureTrigger_();
  SpreadsheetApp.getUi().alert('已安装：每 30 分钟刷新面板并检查提醒。');
}

function computePanel_(S, now) {
  var members = readMembers_();
  var names = members.map(function (m) { return m.name; });
  var details = readDetails_(S), readings = readReadings_(), devices = readDevices_();
  var fair = S.fairShare || (names.length ? 100 / names.length : 100);
  var panel = { now: now, fair: fair, groups: {}, cycleKey: {}, members: [], lastOfficial: 0, lastOfficialBy: '', conflicts: [] };
  var calibFrom = now - 21 * 864e5;

  FUT_GROUPS.forEach(function (g) {
    var weekly = readings.filter(function (r) { return r.group === g && r.window === 'weekly'; });
    var five = readings.filter(function (r) { return r.group === g && r.window === '5h'; });
    var latestW = weekly.reduce(function (a, r) { return !a || r.t > a.t ? r : a; }, null);
    var latest5 = five.reduce(function (a, r) { return !a || r.t > a.t ? r : a; }, null);
    var official = latestW ? latestW.used : null, resetAt = latestW ? latestW.resetAt : 0, expired = false;
    if (resetAt && resetAt <= now) { official = null; expired = true; }
    var start = expired ? resetAt : FUT_cycleStart(resetAt, S.days, S.manual[g], now);
    if (latestW && latestW.t > panel.lastOfficial) { panel.lastOfficial = latestW.t; panel.lastOfficialBy = latestW.member; }
    FUT_readingConflicts(weekly.filter(function (r) { return r.t >= now - 864e5; })).forEach(function (c) {
      panel.conflicts.push(g + '：' + c.higher + ' ' + c.highUsed.toFixed(1) + '% → ' + c.lower + ' ' + c.lowUsed.toFixed(1) + '%');
    });

    var usage = details.filter(function (u) { return u.group === g; });
    var idx = FUT_usageIndex(usage.filter(function (u) { return u.t >= calibFrom; }), BUCKET_MS_DEFAULT);
    var samples = FUT_buildSamples(weekly.filter(function (r) { return r.t >= calibFrom; }), idx, { now: now });
    var fit = FUT_fitGroup(samples);
    // compare like with like: only usage up to the moment of the official reading
    var end = official != null ? latestW.t : now;
    var split = FUT_splitGroup(names, usage.filter(function (u) { return u.t >= start && u.t < end; }), official,
      FUT_splitFit(fit, g));
    panel.cycleKey[g] = resetAt ? new Date(resetAt).toISOString() : 'none';
    panel.groups[g] = {
      official: official, expired: expired, resetAt: resetAt, start: start, readingAt: latestW ? latestW.t : 0,
      five: latest5 && (!latest5.resetAt || latest5.resetAt > now) ? latest5.used : (latest5 ? 0 : null),
      fit: fit, split: split
    };
  });
  members.forEach(function (m) {
    var mine = devices.filter(function (d) { return d.member === m.name && isFinite(d.lastSync); });
    panel.members.push({
      name: m.name, owner: m.owner, devices: mine.length,
      lastSync: mine.reduce(function (a, d) { return Math.max(a, d.lastSync); }, 0)
    });
  });
  return panel;
}

function renderPanel_(force) {
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(force ? 20000 : 1000)) return;
  try {
    var S = readSettings_(), now = Date.now();
    var panel = computePanel_(S, now);
    drawPanel_(panel, S);
    // save the plugin's summary first: a failing side job below must not leave it stale
    var props = PropertiesService.getScriptProperties();
    props.setProperty('LAST_RENDER', String(now));
    props.setProperty('SUMMARY', JSON.stringify(FUT_summarizePanel(panel)));
    [function () { writeCalibration_(panel); }, function () { archiveCycles_(panel); },
      function () { sendAlerts_(panel, S); }].forEach(function (job) {
      try { job(); } catch (err) { console.error(err); }
    });
  } finally {
    lock.releaseLock();
  }
}

var COLORS = { 'Claude/GPT': '#7F77DD', 'Gemini': '#1D9E75', warn: '#EF9F27', warnBg: '#FCEBC8', danger: '#A32D2D', muted: '#888780' };

function drawPanel_(p, S) {
  var sh = SpreadsheetApp.getActive().getSheetByName(SH.PANEL);
  sh.clear();
  sh.getRange('A1').setValue('家庭 Ultra 额度面板').setFontSize(16).setFontWeight('bold');
  var tz = Session.getScriptTimeZone();
  var sub = '更新于 ' + Utilities.formatDate(new Date(p.now), tz, 'MM-dd HH:mm') +
    (p.lastOfficial ? ' · 官方读数 ' + FUT_formatAgo(p.lastOfficial, p.now) + (p.lastOfficialBy ? '（' + p.lastOfficialBy + '）' : '')
      : ' · 还没有官方读数（还没有装了 agy 的设备上报）') +
    ' · 每人数值为估算，只统计 Antigravity';
  sh.getRange('A2').setValue(sub).setFontColor(COLORS.muted);

  var cards = FUT_GROUPS.map(function (g) {
    var info = p.groups[g];
    var used = info.official != null ? '全车已用 ' + info.official.toFixed(1) + '%' :
      (info.expired ? '已重置，等待新读数' : '暂无官方读数');
    var detail = (info.resetAt && !info.expired ? FUT_formatIn(info.resetAt, p.now) : '') +
      (info.five != null ? ' · 5h 已用 ' + info.five.toFixed(0) + '%' : '');
    var fit = info.fit, calib = fit.status === '已校准'
      ? '已校准' + (FUT_ratioLabel(fit) ? ' · ' + FUT_ratioLabel(fit) : '')
      : '校准中（样本 ' + fit.n + '/' + fit.need + '）' + (FUT_REFERENCE_WEIGHTS[g] ? '，先用参考权重' : '');
    return [g + ' 周额度', used, detail, calib];
  });
  sh.getRange(4, 1, cards.length, 4).setValues(cards);
  sh.getRange(4, 1, cards.length, 1).setFontColor(COLORS.muted);
  sh.getRange(4, 2, cards.length, 1).setFontSize(13).setFontWeight('bold');
  FUT_GROUPS.forEach(function (g, i) {
    var info = p.groups[g];
    if (info.official != null && info.official >= S.poolWarnPct) sh.getRange(4 + i, 2).setFontColor(COLORS.warn);
  });

  var head = ['成员', 'Claude/GPT 周额度', '', 'Gemini 周额度', '', '最近同步', '本周期加权单位'];
  sh.getRange(7, 1, 1, head.length).setValues([head]).setFontWeight('bold').setFontColor(COLORS.muted);
  var barMax = Math.min(100, p.fair * 3);
  var r = 8;
  p.members.forEach(function (m) {
    var stale = !m.lastSync || p.now - m.lastSync > S.staleHours * 3600e3;
    var units = [];
    var row = [m.name + (m.owner ? '（车主）' : '')];
    FUT_GROUPS.forEach(function (g) {
      var rec = p.groups[g].split.rows[m.name] || { pct: null, units: 0 };
      units.push(FUT_formatTokens(rec.units));
      row.push(rec.pct == null ? '— (' + FUT_formatTokens(rec.units) + ')' : '≈ ' + rec.pct.toFixed(1) + '%');
      row.push(rec.pct == null ? '' : sparkline_(rec.pct, barMax, rec.pct > p.fair ? COLORS.warn : COLORS[g]));
    });
    row.push(m.devices ? (stale ? '⚠ ' : '') + FUT_formatAgo(m.lastSync, p.now) : '未安装');
    row.push(units.join(' / '));
    sh.getRange(r, 1, 1, row.length).setValues([row]);
    FUT_GROUPS.forEach(function (g, i) {
      var rec = p.groups[g].split.rows[m.name];
      if (rec && rec.pct != null && rec.pct > p.fair) sh.getRange(r, 2 + i * 2).setBackground(COLORS.warnBg).setFontColor(COLORS.warn);
    });
    if (stale) sh.getRange(r, 6).setFontColor(COLORS.danger);
    r++;
  });

  var un = ['未归属'], total = ['合计（官方）'];
  FUT_GROUPS.forEach(function (g) {
    var info = p.groups[g];
    un.push(info.split.unattributed == null ? '—' : '≈ ' + info.split.unattributed.toFixed(1) + '%');
    un.push(info.split.unattributed == null ? '' : sparkline_(info.split.unattributed, barMax, COLORS.muted));
    total.push(info.official == null ? '—' : info.official.toFixed(1) + '%');
    total.push('');
  });
  un.push('', '没装插件的设备、掉线期间等');
  total.push('', '');
  sh.getRange(r, 1, 2, un.length).setValues([un, total]);
  sh.getRange(r, 1, 2, un.length).setFontColor(COLORS.muted);
  sh.getRange(r + 1, 1, 1, un.length).setFontWeight('bold');
  sh.getRange(r + 3, 1).setValue('公平份额 = ' + p.fair.toFixed(1) + '%（超过标黄）；条形图满格 = ' + barMax.toFixed(0) +
    '%；最近同步超过 ' + S.staleHours + ' 小时标红。官方读数来源：' + S.readingSource + '。').setFontColor(COLORS.muted);
  var mailErr = PropertiesService.getScriptProperties().getProperty('MAIL_ERROR');
  if (mailErr) {
    sh.getRange(r + 5, 1).setValue('⚠ 提醒邮件发不出去（' + (/permission|权限/i.test(mailErr) ? '没有发邮件的权限' : mailErr) +
      '）。车主打开菜单“家庭额度面板 → 发送测试通知”，按提示授权一次即可。').setFontColor(COLORS.danger);
  }
  if (p.conflicts.length) {
    sh.getRange(r + 4, 1).setValue('⚠ 不同成员读到的官方额度对不上（同一周期内反而下降），可能不是同一个额度池：' +
      p.conflicts.slice(0, 3).join('；')).setFontColor(COLORS.danger);
  }
  // other Google quotas are per person (not the shared pool) and have no public API: links only
  sh.getRange(r + 6, 1).setValue('其他额度（每人一份，不在全家共享池里，各自去网页查看）：').setFontColor(COLORS.muted);
  sh.getRange(r + 7, 1, 1, FUT_OTHER_QUOTA_LINKS.length).setValues([FUT_OTHER_QUOTA_LINKS.map(function (l) {
    return '=HYPERLINK("' + l.url + '","' + l.label + '")';
  })]);

  sh.setColumnWidth(1, 130); sh.setColumnWidth(2, 140); sh.setColumnWidth(3, 160);
  sh.setColumnWidth(4, 140); sh.setColumnWidth(5, 160); sh.setColumnWidth(6, 110); sh.setColumnWidth(7, 160);
}

function sparkline_(value, max, color) {
  var v = Math.max(0, Math.min(value, max));
  return '=SPARKLINE(' + v.toFixed(2) + ',{"charttype","bar";"max",' + max.toFixed(2) + ';"color1","' + color + '"})';
}

function writeCalibration_(p) {
  var sh = SpreadsheetApp.getActive().getSheetByName(SH.CALIB);
  var rows = [];
  FUT_GROUPS.forEach(function (g) {
    var fit = p.groups[g].fit;
    if (fit.weights) {
      fit.models.forEach(function (m) {
        rows.push([g, fit.status, fit.n, fit.need, m, fit.weights[m], fit.explained == null ? '' : fit.explained, new Date(p.now)]);
      });
    } else {
      rows.push([g, fit.status, fit.n, fit.need, fit.models.join(', '), '', '', new Date(p.now)]);
    }
  });
  var last = sh.getLastRow();
  if (last > 1) sh.getRange(2, 1, last - 1, HEADERS[SH.CALIB].length).clearContent();
  if (rows.length) sh.getRange(2, 1, rows.length, rows[0].length).setValues(rows);
}

function archiveCycles_(p) {
  var props = PropertiesService.getScriptProperties();
  var hist = SpreadsheetApp.getActive().getSheetByName(SH.HISTORY);
  FUT_GROUPS.forEach(function (g) {
    var info = p.groups[g], key = p.cycleKey[g];
    var prev = props.getProperty('CYCLE_' + g);
    prev = prev ? JSON.parse(prev) : null;
    if (prev && prev.key !== key && prev.key !== 'none') {
      var rows = Object.keys(prev.rows).map(function (m) {
        return [new Date(prev.start), new Date(prev.end), g, m, prev.rows[m].pct == null ? '' : prev.rows[m].pct, prev.rows[m].units];
      });
      if (prev.unattributed != null) rows.push([new Date(prev.start), new Date(prev.end), g, '未归属', prev.unattributed, '']);
      if (rows.length) hist.getRange(hist.getLastRow() + 1, 1, rows.length, rows[0].length).setValues(rows);
    }
    if (info.official == null && prev && prev.key === key) return; // keep last good snapshot
    var snap = { key: key, start: info.start, end: info.resetAt || p.now, rows: {}, unattributed: info.split.unattributed };
    Object.keys(info.split.rows).forEach(function (m) {
      snap.rows[m] = { pct: info.split.rows[m].pct, units: Math.round(info.split.rows[m].units) };
    });
    props.setProperty('CYCLE_' + g, JSON.stringify(snap));
  });
}

// ================================================================== alerts

function sendAlerts_(p, S) {
  var props = PropertiesService.getScriptProperties();
  var sent = JSON.parse(props.getProperty('ALERTS_SENT') || '{}');
  var due = FUT_dueAlerts(p, sent, {
    fairShare: p.fair, poolWarnPct: S.poolWarnPct, staleHours: S.staleHours, now: p.now
  });
  if (!due.length) return;
  // only remember alerts that actually went out, so they are retried once e.g. mail is authorised
  if (!notify_(S, '家庭额度提醒', due.map(function (a) { return '• ' + a.text; }).join('\n')).delivered) return;
  due.forEach(function (a) { sent[a.id] = p.now; });
  var ids = Object.keys(sent).sort(function (a, b) { return sent[b] - sent[a]; }).slice(0, 400);
  var trimmed = {};
  ids.forEach(function (id) { trimmed[id] = sent[id]; });
  props.setProperty('ALERTS_SENT', JSON.stringify(trimmed));
}

/**
 * Email the owner and/or POST the webhook. Never throws: a missing mail permission used to abort
 * the whole refresh. Returns {delivered, errors}; delivered is true when nothing was configured.
 */
function notify_(S, title, text) {
  var link = SpreadsheetApp.getActive().getUrl();
  var props = PropertiesService.getScriptProperties();
  var tried = 0, ok = 0, errors = [];
  if (S.email) {
    tried++;
    try {
      var to = Session.getEffectiveUser().getEmail();
      if (to) { MailApp.sendEmail(to, title, text + '\n\n面板：' + link); ok++; props.deleteProperty('MAIL_ERROR'); }
    } catch (err) {
      errors.push('邮件：' + err.message);
      props.setProperty('MAIL_ERROR', String(err.message).slice(0, 300));
    }
  }
  if (S.webhook && /^https:\/\//.test(S.webhook)) {
    tried++;
    try {
      var res = UrlFetchApp.fetch(S.webhook, {
        method: 'post', contentType: 'application/json', muteHttpExceptions: true,
        payload: JSON.stringify({ title: title, text: text, body: text, desp: text, content: title + '\n' + text })
      });
      var code = res && res.getResponseCode ? res.getResponseCode() : 200;
      if (code < 400) ok++; else errors.push('Webhook：HTTP ' + code);
    } catch (err) {
      errors.push('Webhook：' + err.message);
    }
  }
  return { delivered: tried === 0 || ok > 0, errors: errors };
}

function testNotify() {
  var r = notify_(readSettings_(), '家庭额度面板：测试通知', '如果你收到了这条，通知配置正常。');
  SpreadsheetApp.getUi().alert(r.errors.length ? '有通知没发出去：\n' + r.errors.join('\n') : '已发送（邮件和/或 Webhook）。');
}

function pruneDetails_() {
  var S = readSettings_();
  var cutoff = Date.now() - S.keepDays * 864e5;
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(20000)) return;
  try {
    var sh = SpreadsheetApp.getActive().getSheetByName(SH.DETAILS);
    var rows = readRows_(SH.DETAILS);
    var keep = rows.filter(function (r) { var t = Date.parse(r[3]); return !isFinite(t) || t >= cutoff; });
    if (keep.length === rows.length) return;
    sh.getRange(2, 1, rows.length, HEADERS[SH.DETAILS].length).clearContent();
    if (keep.length) sh.getRange(2, 1, keep.length, keep[0].length).setValues(keep);
  } finally {
    lock.releaseLock();
  }
}
