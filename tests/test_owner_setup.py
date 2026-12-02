"""Owner one-command setup (tools/owner_setup.py) against a fake clasp and a fake web app.

Everything runs in subprocesses with their own environment, so this file does not disturb the
environment variables test_plugin.py sets for itself.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SETUP = ROOT / "tools" / "owner_setup.py"

FAKE_CLASP = r'''
import json, os, pathlib, shutil, sys
args = sys.argv[1:]
log = pathlib.Path(os.environ["FAKE_CLASP_LOG"])
entry = {"args": args}
cwd = pathlib.Path.cwd()
if args[0] == "create-script":
    root = args[args.index("--rootDir") + 1]
    (cwd / root).mkdir(exist_ok=True)
    (cwd / root / "appsscript.json").write_text("{}")
    (cwd / ".clasp.json").write_text(json.dumps({"scriptId": "SCRIPT123", "rootDir": root, "parentId": ["SHEET456"]}))
    print("Created new document: https://drive.google.com/open?id=SHEET456")
elif args[0] == "push":
    cfg = json.loads((cwd / ".clasp.json").read_text())
    push = cwd / cfg["rootDir"]
    entry["files"] = sorted(p.name for p in push.iterdir())
    entry["config"] = (push / "Config.gs").read_text(encoding="utf-8")
    entry["script_id"] = cfg["scriptId"]
elif args[0] == "create-deployment":
    print("Deployed AKfycbFAKEDEPLOYMENT0000000000001 @1")
elif args[0] == "update-deployment":
    pass
with log.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(entry) + "\n")
'''


class FakeWebApp(http.server.BaseHTTPRequestHandler):
    """First setup POST answers with an HTML page (not yet authorized), the next ones work."""

    calls: list = []
    token_hash = ""
    authorized_after = 1

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        FakeWebApp.calls.append(body)
        if body.get("setup") is not None:
            setups = [c for c in FakeWebApp.calls if c.get("setup") is not None]
            if len(setups) <= FakeWebApp.authorized_after:
                return self._send(b"<html>Authorization is required</html>", "text/html")
            if hashlib.sha256(body["setup"].encode()).hexdigest() != FakeWebApp.token_hash:
                return self._json({"ok": False, "error": "一键设置码不对"})
            endpoint = f"http://127.0.0.1:{self.server.server_port}/macros/s/AKfycbFAKEDEPLOYMENT0000000000001/exec"
            inv = {"m": body["owner"], "e": endpoint, "k": "f" * 40, "o": 1}
            code = "FUT1." + base64.urlsafe_b64encode(json.dumps(inv).encode()).decode().rstrip("=")
            return self._json({"ok": True, "member": body["owner"], "invite": code,
                               "spreadsheet_url": "https://docs.google.com/spreadsheets/d/SHEET456"})
        if body.get("ping"):
            return self._json({"ok": True, "member": "车主", "owner": True})
        return self._json({"ok": True})

    def _json(self, obj):
        self._send(json.dumps(obj).encode(), "application/json")

    def _send(self, data, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class OwnerSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), FakeWebApp)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="fut-owner-"))
        (self.tmp / "fake_clasp.py").write_text(FAKE_CLASP, encoding="utf-8")
        self.log = self.tmp / "clasp.log"
        FakeWebApp.calls = []
        self.env = dict(os.environ)
        self.env["PATH"] = os.pathsep.join(  # never run the real Antigravity CLI from tests
            d for d in self.env.get("PATH", "").split(os.pathsep)
            if not (os.path.isfile(os.path.join(d, "agy.exe")) or os.path.isfile(os.path.join(d, "agy"))))
        self.env.update({
            "PYTHONIOENCODING": "utf-8",
            "FUT_CLASP": json.dumps([sys.executable, str(self.tmp / "fake_clasp.py")]),
            "FAKE_CLASP_LOG": str(self.log),
            "FUT_OWNER_DIR": str(self.tmp / "owner"),
            "FUT_OWNER_EXEC_BASE": f"http://127.0.0.1:{self.server.server_port}/macros/s/",
            "FUT_OWNER_SKIP_LOGIN": "1",
            "FUT_OWNER_ASSUME_ENTER": "1",
            "FUT_DATA_DIR": str(self.tmp / "data"),
            "FUT_GEMINI_DIR": str(self.tmp / "gemini"),
            "FUT_SECRET_BACKEND": "file",
            "FUT_OWNER_NO_BROWSER": "1",  # never open the real browser during tests
        })
        bundle = ROOT / "apps-script" / "Bundle.gs"
        self.bundle_before = bundle.read_bytes() if bundle.exists() else None

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_setup(self, *args):
        return subprocess.run([sys.executable, str(SETUP)] + list(args), env=self.env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=180)

    def clasp_calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]

    def test_first_setup_end_to_end(self):
        # the token is random; learn its hash from the Config.gs the fake clasp saw, once pushed
        orig = FakeWebApp.do_POST

        def do_post(handler):
            pushes = [c for c in self.clasp_calls() if c["args"][0] == "push"]
            cfg = json.loads(pushes[-1]["config"].split("=", 1)[1].strip().rstrip(";"))
            FakeWebApp.token_hash = cfg["setupHash"]
            orig(handler)

        FakeWebApp.do_POST = do_post
        try:
            r = self.run_setup("--owner", "车主", "--no-schedule")
        finally:
            FakeWebApp.do_POST = orig
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("完成", r.stdout)
        self.assertIn("（未打开浏览器）", r.stdout, "authorization page would have been opened, but not in tests")

        calls = self.clasp_calls()
        kinds = [c["args"][0] for c in calls]
        self.assertEqual(kinds, ["create-script", "push", "create-deployment", "push", "update-deployment",
                                 "push", "update-deployment"])
        pushes = [c for c in calls if c["args"][0] == "push"]
        for p in pushes:
            self.assertEqual(p["script_id"], "SCRIPT123")
            for f in ("Code.gs", "Logic.gs", "Bundle.gs", "Config.gs", "appsscript.json"):
                self.assertIn(f, p["files"])
        endpoint = f"http://127.0.0.1:{self.server.server_port}/macros/s/AKfycbFAKEDEPLOYMENT0000000000001/exec"
        self.assertIn('"endpoint": ""', pushes[0]["config"])            # address unknown before deploying
        self.assertIn(endpoint, pushes[1]["config"])                    # then baked in
        self.assertRegex(pushes[1]["config"], r'"setupHash": "[0-9a-f]{64}"')
        self.assertIn('"setupHash": ""', pushes[2]["config"])            # single-use token removed after setup
        self.assertTrue(all(c["args"][1] == "AKfycbFAKEDEPLOYMENT0000000000001"
                            for c in calls if c["args"][0] == "update-deployment"), "address never changes")

        state = json.loads((self.tmp / "owner" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["endpoint"], endpoint)
        self.assertEqual(state["script_id"], "SCRIPT123")
        self.assertNotIn("setup", json.dumps(state), "token is not stored")
        # plugin installed on this computer with the owner's invite, and its self-check pinged the app
        cfg = json.loads((self.tmp / "data" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual((cfg["member"], cfg["endpoint"]), ("车主", endpoint))
        self.assertTrue(any(c.get("ping") for c in FakeWebApp.calls))

        # second run refuses; --update pushes again to the same deployment
        self.assertEqual(self.run_setup("--owner", "车主").returncode, 1)
        r = self.run_setup("--update")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        last = self.clasp_calls()[-2:]
        self.assertEqual([c["args"][0] for c in last], ["push", "update-deployment"])
        self.assertIn(endpoint, last[0]["config"])

    def test_adopt_existing_sheet_with_update(self):
        r = self.run_setup("--update", "--script-id", "EXISTING1", "--deployment-id", "AKfycbEXISTINGDEPLOY000000000002")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.clasp_calls()
        self.assertEqual([c["args"][0] for c in calls], ["push", "update-deployment"])
        self.assertEqual(calls[0]["script_id"], "EXISTING1")
        self.assertIn("AKfycbEXISTINGDEPLOY000000000002/exec", calls[0]["config"])
        self.assertEqual(calls[1]["args"][1], "AKfycbEXISTINGDEPLOY000000000002")

    def test_update_without_state_explains(self):
        r = self.run_setup("--update")
        self.assertEqual(r.returncode, 1)
        self.assertIn("--script-id", r.stdout)


class ScopeTests(unittest.TestCase):
    def test_missing_scopes(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import owner_setup
        full = ("https://www.googleapis.com/auth/script.projects https://www.googleapis.com/auth/script.deployments "
                "https://www.googleapis.com/auth/drive.file openid")
        self.assertEqual(owner_setup.missing_scopes(full), [])
        self.assertEqual(owner_setup.missing_scopes("openid email https://www.googleapis.com/auth/userinfo.email"),
                         ["script.projects", "script.deployments"])

    def test_granted_scopes_reads_saved_token(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import owner_setup
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="fut-rc-"))
        try:
            rc = tmp / ".clasprc.json"
            rc.write_text(json.dumps({"tokens": {"default": {"access_token": "x", "scope": "a/script.projects"}}}))
            self.assertEqual(owner_setup.granted_scopes(rc), "a/script.projects")
            rc.write_text("not json")
            self.assertIsNone(owner_setup.granted_scopes(rc))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
