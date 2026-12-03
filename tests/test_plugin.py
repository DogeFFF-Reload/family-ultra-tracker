"""Device-side tests. Run: python -m unittest discover -s tests -v"""

from __future__ import annotations

import datetime as dt
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugin" / "scripts"
FUT = SCRIPTS / "fut.py"
sys.path.insert(0, str(SCRIPTS))

TMP = pathlib.Path(tempfile.mkdtemp(prefix="fut-test-"))
os.environ["FUT_DATA_DIR"] = str(TMP / "data")
os.environ["FUT_GEMINI_DIR"] = str(TMP / "gemini")
os.environ["FUT_SECRET_BACKEND"] = "file"
# never run the real Antigravity CLI from tests (it may update itself or open windows)
os.environ["PATH"] = os.pathsep.join(
    d for d in os.environ.get("PATH", "").split(os.pathsep)
    if not (os.path.isfile(os.path.join(d, "agy.exe")) or os.path.isfile(os.path.join(d, "agy"))))

from fut_lib import config, platform_layer, quota, store, sync  # noqa: E402


def iso(minutes_ago: float) -> str:
    t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes_ago)
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f") + "123Z"  # 9 fraction digits, like Go timestamps


def line(step, model, inp, out, cache=0, minutes_ago=5.0, typ="PLANNER_RESPONSE"):
    return json.dumps({
        "type": typ, "step_index": step, "model": model, "created_at": iso(minutes_ago),
        "input_tokens": inp, "output_tokens": out, "cache_read_tokens": cache,
    })


def write_transcript(surface_dir: str, conv: str, lines, mode="w", trailing_newline=True):
    logs = TMP / "gemini" / surface_dir / "brain" / conv / ".system_generated" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "transcript.jsonl"
    with open(path, mode, encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + ("\n" if trailing_newline else ""))
    return path


class FakeAppsScript(http.server.BaseHTTPRequestHandler):
    """Mimics Apps Script: POST runs doPost, then 302-redirects to a GET that returns the JSON."""

    received: list = []
    responses: dict = {}
    reply: dict = {"ok": True}

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        FakeAppsScript.received.append(body)
        rid = uuid.uuid4().hex
        reply = dict(FakeAppsScript.reply)
        if body.get("ping"):
            reply.update({"member": body.get("member"), "owner": False})
        FakeAppsScript.responses[rid] = reply
        self.send_response(302)
        self.send_header("Location", f"/echo?id={rid}")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        rid = self.path.split("id=")[-1]
        data = json.dumps(FakeAppsScript.responses.get(rid, {"ok": False})).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def setUpModule():
    global SERVER, ENDPOINT
    SERVER = http.server.HTTPServer(("127.0.0.1", 0), FakeAppsScript)
    threading.Thread(target=SERVER.serve_forever, daemon=True).start()
    ENDPOINT = f"http://127.0.0.1:{SERVER.server_port}/exec"


def tearDownModule():
    SERVER.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)


class TimeTests(unittest.TestCase):
    def test_parse_variants(self):
        self.assertEqual(config.normalize_ts("2026-12-01T10:20:30.123456789Z"), "2026-12-01T10:20:30Z")
        self.assertEqual(config.normalize_ts("2026-12-01T18:20:30+08:00"), "2026-12-01T10:20:30Z")
        self.assertEqual(config.normalize_ts("2026-12-01 10:20:30"), "2026-12-01T10:20:30Z")
        self.assertEqual(config.normalize_ts("garbage"), "")

    def test_bucket(self):
        t = config.parse_ts("2026-12-01T10:27:59Z")
        self.assertEqual(store.bucket_start(t, 10), "2026-12-01T10:20:00Z")


class IngestTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TMP / "gemini", ignore_errors=True)
        self.db_path = TMP / f"db-{uuid.uuid4().hex}.sqlite"
        self.conn = store.open_db(self.db_path)
        self.since = config.iso_utc(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1))

    def tearDown(self):
        self.conn.close()

    def test_incremental_dedup_and_since(self):
        path = write_transcript("antigravity", "conv1", [
            json.dumps({"type": "USER_INPUT", "created_at": iso(6)}),
            line(1, "claude-opus-4-6", 1000, 200, cache=5000, minutes_ago=5),
            line(2, "gemini-3-flash", 300, 50, minutes_ago=4),
            line(0, "claude-opus-4-6", 999, 999, minutes_ago=600),  # before `since`: ignored
        ])
        n = store.ingest(self.conn, TMP / "gemini", self.since, 10)
        self.assertEqual(n, 2)
        self.assertEqual(store.ingest(self.conn, TMP / "gemini", self.since, 10), 0, "unchanged file is skipped")

        # append one full line + one partial line (still being written)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line(3, "claude-opus-4-6", 10, 1, minutes_ago=1) + "\n")
            fh.write(line(4, "claude-opus-4-6", 7, 7, minutes_ago=0.5)[:30])
        self.assertEqual(store.ingest(self.conn, TMP / "gemini", self.since, 10), 1)
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line(4, "claude-opus-4-6", 7, 7, minutes_ago=0.5)[30:] + "\n")
        self.assertEqual(store.ingest(self.conn, TMP / "gemini", self.since, 10), 1, "partial line completed later")

        totals = {t["model"]: t for t in store.totals_by_model(self.conn, self.since)}
        self.assertEqual(totals["claude-opus-4-6"]["input_tokens"], 1017)
        self.assertEqual(totals["claude-opus-4-6"]["cache_read_tokens"], 5000)
        self.assertEqual(totals["claude-opus-4-6"]["calls"], 3)
        self.assertEqual(totals["gemini-3-flash"]["output_tokens"], 50)

    def test_rewritten_file_does_not_double_count(self):
        lines = [line(1, "claude-sonnet-4-6", 100, 10), line(2, "claude-sonnet-4-6", 100, 10)]
        path = write_transcript("antigravity-cli", "c2", lines)
        store.ingest(self.conn, TMP / "gemini", self.since, 10)
        path.write_text(lines[0] + "\n", encoding="utf-8")  # file shrank (rewritten)
        store.ingest(self.conn, TMP / "gemini", self.since, 10)
        self.assertEqual(store.totals_by_model(self.conn)[0]["calls"], 2)

    def test_dirty_rows_cycle(self):
        write_transcript("antigravity-ide", "c3", [line(1, "gemini-3-pro", 10, 1), line(2, "gemini-3-pro", 20, 2)])
        store.ingest(self.conn, TMP / "gemini", self.since, 10)
        rows = store.dirty_rows(self.conn, 100)
        self.assertTrue(rows)
        self.assertEqual(sum(r[5] for r in rows), 2)
        store.mark_clean(self.conn, rows)
        self.assertEqual(store.count_dirty(self.conn), 0)


class PlatformTests(unittest.TestCase):
    def test_lock_is_exclusive(self):
        p = TMP / "x.lock"
        a, b = platform_layer.FileLock(p), platform_layer.FileLock(p)
        self.assertTrue(a.try_acquire())
        self.assertFalse(b.try_acquire())
        a.release()
        self.assertTrue(b.try_acquire())
        b.release()

    @unittest.skipUnless(platform_layer.IS_WINDOWS, "Windows Credential Manager")
    def test_windows_credential_roundtrip(self):
        os.environ.pop("FUT_SECRET_BACKEND")
        name = "selftest-" + uuid.uuid4().hex[:8]
        try:
            platform_layer.set_secret(name, "s3cret-值")
            self.assertEqual(platform_layer.get_secret(name), "s3cret-值")
        finally:
            platform_layer.delete_secret(name)
            os.environ["FUT_SECRET_BACKEND"] = "file"
        self.assertIsNone(platform_layer.get_secret(name))


class QuotaTests(unittest.TestCase):
    AGY = {"command": {"data": {"groups": [
        {"name": "Gemini Models", "buckets": [
            {"name": "Weekly Limit Remaining", "window": "weekly", "remaining_fraction": 0.3826,
             "reset_time": "2026-12-03T11:18:41Z"},
            {"name": "Five Hour Limit Remaining", "window": "5h", "remaining_fraction": 1.0,
             "reset_time": "1970-01-01T00:00:00Z"}]},
        {"name": "Claude and GPT Models", "buckets": [
            {"name": "Weekly Limit Remaining", "window": "weekly", "remaining_fraction": 0.0,
             "reset_time": "2026-12-03T12:22:13Z"}]}]}}}

    def test_normalize_agy(self):
        q = quota.normalize(self.AGY, "agy")
        g = {x["name"]: x for x in q["groups"]}
        w = g["Gemini Models"]["buckets"][0]
        self.assertEqual((w["window"], w["used_pct"], w["reset_at"]), ("weekly", 61.74, "2026-12-03T11:18:41Z"))
        self.assertEqual(g["Gemini Models"]["buckets"][1]["reset_at"], "")
        self.assertEqual(g["Claude and GPT Models"]["buckets"][0]["used_pct"], 100.0)

    def test_normalize_harness_shape(self):
        payload = {"source": "antigravity-local", "groups": [{"name": "Gemini Models", "buckets": [
            {"label": "Five Hour Limit Remaining", "window": "", "remaining_percent": 40}]}]}
        b = quota.normalize(payload, "harness")["groups"][0]["buckets"][0]
        self.assertEqual((b["window"], b["used_pct"]), ("5h", 60.0))

    @unittest.skipUnless(platform_layer.IS_WINDOWS, "console windows are a Windows thing")
    def test_agy_runs_without_a_console_window(self):
        with mock.patch.object(quota.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=json.dumps(self.AGY), stderr="")
            quota._run_json(["agy", "--print", "/usage"])
        self.assertEqual(run.call_args.kwargs["creationflags"], 0x08000000)

    def test_agy_self_updater_is_disabled_for_our_calls(self):
        with mock.patch.object(quota.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=json.dumps(self.AGY), stderr="")
            quota._run_json(["agy", "--print", "/usage"])
        self.assertEqual(run.call_args.kwargs["env"]["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
        self.assertNotIn("AGY_CLI_DISABLE_AUTO_UPDATE", os.environ, "only for the child process")

    def test_no_groups(self):
        self.assertIsNone(quota.normalize({"error": "x"}, "agy"))


class SyncTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TMP / "data", ignore_errors=True)
        shutil.rmtree(TMP / "gemini", ignore_errors=True)
        FakeAppsScript.received.clear()
        FakeAppsScript.reply = {"ok": True}
        platform_layer.set_secret(config.SECRET_NAME, "k" * 40)
        self.cfg = config.load_config()
        self.cfg.update({"member": "张三", "endpoint": ENDPOINT,
                         "since": config.iso_utc(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1))})
        config.save_config(self.cfg)

    def test_sync_sends_rows_once(self):
        self.cfg["report_quota"] = False
        write_transcript("antigravity", "s1", [line(1, "claude-opus-4-6", 100, 10), line(2, "gemini-3-flash", 5, 5)])
        r = sync.run_sync(self.cfg)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["sent_rows"], 2)
        body = FakeAppsScript.received[-1]
        self.assertEqual(body["member"], "张三")
        self.assertEqual(len(body["device_id"]), 32)
        self.assertNotIn("quota", body)
        r2 = sync.run_sync(self.cfg)
        self.assertEqual(r2["sent_rows"], 0, "already-synced buckets are not resent")

    def test_failed_post_keeps_rows_dirty(self):
        write_transcript("antigravity", "s2", [line(1, "claude-opus-4-6", 100, 10)])
        FakeAppsScript.reply = {"ok": False, "error": "密钥无效"}
        r = sync.run_sync(self.cfg)
        self.assertFalse(r["ok"])
        FakeAppsScript.reply = {"ok": True}
        self.assertEqual(sync.run_sync(self.cfg)["sent_rows"], 1)

    def _fake_agy(self):
        self.cfg["quota_command"] = [sys.executable, "-c",
                                     "import json;print(json.dumps(%r))" % QuotaTests.AGY]

    def test_family_device_reports_quota_and_is_throttled(self):
        self.assertFalse(self.cfg.get("owner_device"))
        self._fake_agy()
        sync.run_sync(self.cfg)
        self.assertEqual(FakeAppsScript.received[-1]["quota"]["source"], "custom")
        sync.run_sync(self.cfg)
        self.assertNotIn("quota", FakeAppsScript.received[-1], "second read within 10 minutes is skipped")

    def test_sheet_says_someone_else_just_reported(self):
        self._fake_agy()
        later = config.iso_utc(dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=8))
        FakeAppsScript.reply = {"ok": True, "quota": False, "quota_wanted_after": later}
        conn = store.open_db()
        store.set_meta(conn, "last_quota_attempt", "2000-01-01T00:00:00Z")
        conn.commit()
        conn.close()
        sync.run_sync(self.cfg, force_quota=False)          # first read happens, sheet replies "next after +8 min"
        self.assertIn("quota", FakeAppsScript.received[-1])
        conn = store.open_db()
        store.set_meta(conn, "last_quota_attempt", "2000-01-01T00:00:00Z")  # our own throttle would allow it...
        conn.commit()
        conn.close()
        sync.run_sync(self.cfg)
        self.assertNotIn("quota", FakeAppsScript.received[-1], "...but the sheet asked to wait")
        sync.run_sync(self.cfg, force_quota=True)
        self.assertIn("quota", FakeAppsScript.received[-1], "--quota always reads")

    def test_device_without_agy_backs_off(self):
        self.cfg["quota_command"] = [sys.executable, "-c", "import sys;sys.exit(3)"]
        with mock.patch.object(quota.shutil, "which", return_value=None):
            r = sync.run_sync(self.cfg)
        self.assertIn("读取失败", r["quota"])
        conn = store.open_db()
        try:
            self.assertEqual(store.get_meta(conn, "quota_fail_count"), "1")
            store.set_meta(conn, "last_quota_attempt",
                           config.iso_utc(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=15)))
            conn.commit()
            self.assertFalse(sync._quota_due(conn, self.cfg), "after a failure the wait doubles to 20 min")
            store.set_meta(conn, "last_quota_attempt",
                           config.iso_utc(dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=25)))
            self.assertTrue(sync._quota_due(conn, self.cfg))
        finally:
            conn.close()

    def test_opt_out(self):
        self._fake_agy()
        self.cfg["report_quota"] = False
        sync.run_sync(self.cfg)
        self.assertNotIn("quota", FakeAppsScript.received[-1])

    def test_concurrent_sync_queues(self):
        lock = platform_layer.FileLock(config.data_dir() / "sync.lock")
        self.assertTrue(lock.try_acquire())
        try:
            r = sync.run_sync(self.cfg)
            self.assertIn("skipped", r)
            self.assertTrue((config.data_dir() / "sync.pending").exists())
        finally:
            lock.release()


class CliTests(unittest.TestCase):
    def env(self):
        e = dict(os.environ)
        e["PYTHONIOENCODING"] = "utf-8"
        return e

    def test_hook_stop_is_fast_and_silent(self):
        env = self.env()
        env["FUT_IN_SYNC"] = "1"
        t = time.time()
        p = subprocess.run([sys.executable, str(FUT), "hook-stop"], input='{"conversationId":"x"}',
                           capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(p.stdout.strip(), "{}")
        self.assertLess(time.time() - t, 5)

    def test_install_renders_hooks_and_skill(self):
        FakeAppsScript.received.clear()
        p = subprocess.run(
            [sys.executable, str(FUT), "install", "--member", "李四", "--endpoint", ENDPOINT,
             "--key-stdin", "--no-schedule"],
            input="abc123key\n", capture_output=True, text=True, encoding="utf-8", env=self.env(), timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        target = pathlib.Path(out["plugin_dir"])
        hooks = json.loads((target / "hooks.json").read_text(encoding="utf-8"))
        cmd = hooks["family-ultra-tracker"]["Stop"][0]["command"]
        self.assertIn(platform_layer.windowless_python(sys.executable), cmd)
        if platform_layer.IS_WINDOWS:
            self.assertIn("pythonw.exe", cmd.lower(), "hook must not flash a console window on Windows")
        self.assertIn(str(target / "scripts" / "fut.py"), cmd)
        skill = (target / "skills" / "family-ultra" / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("{{RUN}}", skill)
        ping = [b for b in FakeAppsScript.received if b.get("ping")]
        self.assertTrue(ping and ping[-1]["key"] == "abc123key")
        names = {c["name"]: c for c in out["checks"]}
        self.assertTrue(names["密钥"]["ok"])
        self.assertTrue(names["接口地址"]["ok"], "local test server is accepted")
        sys.path.insert(0, str(SCRIPTS))
        import fut  # noqa: E402
        self.assertFalse(fut.endpoint_ok("http://example.com/exec"), "real endpoints must be https")
        self.assertTrue(fut.endpoint_ok("https://script.google.com/macros/s/x/exec"))

        # the installed copy's hook command really runs
        env = self.env()
        env["FUT_IN_SYNC"] = "1"
        run = subprocess.run(cmd, shell=True, input="{}", capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual(run.stdout.strip(), "{}", run.stderr)

        # the Antigravity CLI status line was added below the built-in one, and its command runs
        settings = json.loads((TMP / "gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8"))
        line_cfg = settings["statusLine"]
        self.assertEqual((line_cfg["type"], line_cfg["stack_with_default"]), ("command", True))
        self.assertTrue(names["CLI 状态栏"]["ok"])
        run = subprocess.run(line_cfg["command"], shell=True, input='{"agent_state":"idle"}', capture_output=True,
                             text=True, encoding="utf-8", env=self.env(), timeout=5)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(run.stdout.strip().startswith(("Ultra", "家庭额度")), run.stdout)

    def test_install_with_invite(self):
        FakeAppsScript.received.clear()
        code = make_invite("王五", ENDPOINT, "invitekey123")
        p = subprocess.run([sys.executable, str(FUT), "install", "--invite-stdin", "--no-schedule", "--pretty"],
                           input=code + "\n", capture_output=True, text=True, encoding="utf-8",
                           env=self.env(), timeout=60)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("✓ 接口连通", p.stdout)
        cfg = config.load_config()
        self.assertEqual((cfg["member"], cfg["endpoint"], cfg["owner_device"]), ("王五", ENDPOINT, False))
        self.assertEqual(platform_layer.get_secret(config.SECRET_NAME), "invitekey123")
        bad = subprocess.run([sys.executable, str(FUT), "install", "--invite", "FUT1.garbage!!", "--pretty"],
                             capture_output=True, text=True, encoding="utf-8", env=self.env(), timeout=30)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("邀请码", bad.stdout)


def make_invite(member, endpoint, key, owner=False):
    """Same encoding as makeInvite_() in Code.gs."""
    import base64
    raw = json.dumps({"m": member, "e": endpoint, "k": key, "o": 1 if owner else 0}, ensure_ascii=False)
    return "FUT1." + base64.urlsafe_b64encode(raw.encode("utf-8")).decode().rstrip("=")


SUMMARY = {
    "at": 1796112000000, "fair": 16.7,
    "groups": {"Claude/GPT": {"used": 62.9, "five": 10, "resetAt": 1796400000000, "readingAt": 1796111000000,
                              "calibrated": True, "unattributed": 2.0},
               "Gemini": {"used": 16.8, "five": None, "resetAt": 0, "readingAt": 0, "calibrated": False,
                          "unattributed": 1.0}},
    "members": [{"name": "张三", "owner": False, "pct": {"Claude/GPT": 50.4, "Gemini": 0.0}, "lastSync": 1796111000000},
                {"name": "我", "owner": True, "pct": {"Claude/GPT": 10.5, "Gemini": None}, "lastSync": 0}],
}


class FamilyTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(TMP / "data", ignore_errors=True)
        shutil.rmtree(TMP / "gemini" / "antigravity-cli", ignore_errors=True)
        from fut_lib import family
        self.family = family

    def test_statusline_and_table(self):
        f, now = self.family, 1796112000.0
        self.assertIn("还没有数据", f.statusline_text(None, "我", now))
        cached = {"fetched_at": now - 60, "summary": SUMMARY}
        line = f.statusline_text(cached, "我", now)
        self.assertEqual(line, "Ultra 全车 Claude 63% · Gemini 17% ｜ 我 Claude 10% · Gemini — ｜ 份额 17%")
        self.assertNotIn("\n", line)
        self.assertIn("分钟前", f.statusline_text({"fetched_at": now - 3600, "summary": SUMMARY}, "我", now))
        table = f.family_table(cached, "我", now)
        self.assertIn("| 张三 | ≈ 50% ⚠ | ≈ 0.0% |", table)
        self.assertIn("我（车主）（我）", table)
        self.assertIn("校准中", table)
        self.assertIn("| 未归属 | 2.0% | 1.0% |", table)
        self.assertTrue(table.endswith("[AI credits / 套餐](https://one.google.com)"), table[-200:])

    def test_sync_caches_summary_and_refresh_is_throttled(self):
        platform_layer.set_secret(config.SECRET_NAME, "k" * 40)
        cfg = config.load_config()
        cfg.update({"member": "我", "endpoint": ENDPOINT, "report_quota": False,
                    "since": config.iso_utc(dt.datetime.now(dt.timezone.utc))})
        FakeAppsScript.reply = {"ok": True, "summary": SUMMARY}
        try:
            sync.run_sync(cfg)
        finally:
            FakeAppsScript.reply = {"ok": True}
        cached = self.family.load_summary()
        self.assertEqual(cached["summary"]["fair"], 16.7)
        now = time.time()
        self.assertFalse(self.family.needs_refresh(cached, now), "fresh cache")
        old = {"fetched_at": now - 3600, "summary": SUMMARY}
        self.assertTrue(self.family.needs_refresh(old, now))
        self.assertFalse(self.family.needs_refresh(old, now), "at most one background refresh per 5 minutes")

    def test_configure_statusline_respects_existing_settings(self):
        f = self.family
        path = f.cli_settings_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
        self.assertIn("已添加", f.configure_statusline('"py" "x/family-ultra-tracker/scripts/fut.py" statusline'))
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["theme"], "dark")
        self.assertTrue(f.statusline_installed())
        self.assertIn("已添加", f.configure_statusline('"py2" "x/family-ultra-tracker/scripts/fut.py" statusline'))
        self.assertTrue(f.remove_statusline())
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"theme": "dark"})
        path.write_text(json.dumps({"statusLine": {"type": "command", "command": "my-own.sh"}}), encoding="utf-8")
        self.assertIn("跳过", f.configure_statusline('"py" "family-ultra-tracker/fut.py" statusline'))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["statusLine"]["command"], "my-own.sh")
        self.assertFalse(f.remove_statusline(), "never removes someone else's status line")
        path.write_text("{not json", encoding="utf-8")
        self.assertIn("跳过", f.configure_statusline("x"))


class InviteTests(unittest.TestCase):
    def test_roundtrip_and_chat_line_breaks(self):
        self.assertTrue(config.parse_invite(make_invite("车主", "https://a/exec", "k", owner=True))["owner"])
        code = make_invite("张三", "https://script.google.com/macros/s/X/exec", "k" * 40)
        broken = code[:20] + "\n " + code[20:]  # chat apps sometimes wrap long strings
        inv = config.parse_invite(broken)
        self.assertEqual(inv, {"member": "张三", "endpoint": "https://script.google.com/macros/s/X/exec",
                               "key": "k" * 40, "owner": False})

    def test_bom_from_powershell_pipe_is_ignored(self):
        inv = {"m": "张三", "e": "https://script.google.com/macros/s/x/exec", "k": "a" * 40, "o": 0}
        code = "FUT1." + __import__("base64").urlsafe_b64encode(json.dumps(inv).encode()).decode().rstrip("=")
        self.assertEqual(config.parse_invite("﻿" + code)["member"], "张三")

    def test_rejects_bad_codes(self):
        for bad in ["", "hello", "FUT1.", "FUT1.!!!!", make_invite("", "https://x/exec", "k"),
                    make_invite("a", "ftp://x", "k")]:
            with self.assertRaises(ValueError, msg=bad):
                config.parse_invite(bad)


class BundleTests(unittest.TestCase):
    """The sheet serves installers from apps-script/Bundle.gs; it must match the sources."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / "tools"))
        import build_bundle  # noqa: E402
        cls.bb = build_bundle

    def test_bundle_is_up_to_date(self):
        self.assertEqual(self.bb.main(["--check"]), 0, "run: python tools/build_bundle.py")

    def test_bundle_contents(self):
        import io
        import zipfile
        names = zipfile.ZipFile(io.BytesIO(self.bb.build_zip())).namelist()
        self.assertIn("install.ps1", names)
        self.assertIn("install.sh", names)
        self.assertIn("plugin/scripts/fut.py", names)
        self.assertFalse([n for n in names if "__pycache__" in n or n.endswith(".pyc")])

    def installer_env(self, member):
        env = dict(os.environ)
        base = TMP / ("oneline-" + member)
        env.update({
            "FUT_INVITE": make_invite(member, ENDPOINT, "onelinekey-" + member),
            "FUT_DATA_DIR": str(base / "data"), "FUT_GEMINI_DIR": str(base / "gemini"),
            "FUT_SECRET_BACKEND": "file", "FUT_NO_SCHEDULE": "1", "FUT_NO_PYTHON_INSTALL": "1",
        })
        return env, base

    def check_installed(self, base, member, output):
        plugin = base / "gemini" / "config" / "plugins" / "family-ultra-tracker"
        self.assertTrue((plugin / "hooks.json").is_file(), output)
        cfg = json.loads((base / "data" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["member"], member, output)
        pings = [b for b in FakeAppsScript.received if b.get("ping") and b.get("key") == "onelinekey-" + member]
        self.assertTrue(pings, output)

    @unittest.skipUnless(sys.platform == "win32", "Windows one-liner")
    def test_windows_one_line_install(self):
        FakeAppsScript.received.clear()
        script = self.bb.render_bootstrap("win", base64_zip(self.bb), "test")
        boot = TMP / "boot.ps1"
        boot.write_text(script, encoding="ascii")
        env, base = self.installer_env("win-user")
        # same as: $env:FUT_INVITE='...'; irm '<url>?a=win' | iex
        p = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                            f"iex ([IO.File]::ReadAllText('{boot}')); Write-Host \"INVITE-LEFT=[$env:FUT_INVITE]\""],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=240)
        out = p.stdout + p.stderr
        self.check_installed(base, "win-user", out)
        self.assertIn("INVITE-LEFT=[]", out, "invite is cleared from the user's session")
        self.assertNotIn("Installer failed", out)

    def test_shell_one_line_install(self):
        bash = shutil.which("bash")
        if not bash or "system32" in bash.lower() or not shutil.which("base64", path=os.path.dirname(bash)) and not shutil.which("base64"):
            self.skipTest("needs bash + base64")
        FakeAppsScript.received.clear()
        script = self.bb.render_bootstrap("sh", base64_zip(self.bb), "test")
        env, base = self.installer_env("sh-user")
        # same as: curl -fsSL '<url>?a=sh' | FUT_INVITE='...' bash
        p = subprocess.run([bash], input=script.encode("utf-8"), capture_output=True, env=env, timeout=240)
        out = (p.stdout + p.stderr).decode("utf-8", "replace")
        self.assertEqual(p.returncode, 0, out)
        self.check_installed(base, "sh-user", out)


def base64_zip(bb) -> str:
    import base64
    return base64.b64encode(bb.build_zip()).decode("ascii")


if __name__ == "__main__":
    unittest.main()
