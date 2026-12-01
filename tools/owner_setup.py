#!/usr/bin/env python3
"""One command for the owner (车主): create the family sheet, push the Apps Script, deploy the web
app, register the owner and install the plugin on this computer. Re-run with --update after
pulling a new version of this repository.

Uses Google's official Apps Script CLI (clasp) through npx, so it needs Node.js.

  python tools/owner_setup.py                        # first time: new sheet + everything
  python tools/owner_setup.py --update               # later: push new code, same /exec address
  python tools/owner_setup.py --script-id ID --deployment-id AKfy...   # adopt a sheet made by hand

State (script id, deployment id, address) lives in .owner/state.json (git-ignored).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import webbrowser
from typing import Any, Dict, List, Optional

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))

from fut_lib.sync import post_json  # noqa: E402

import build_bundle  # noqa: E402

CLASP_VERSION = "3.4.1"
APPS_SCRIPT_DIR = ROOT / "apps-script"
SHEET_TITLE = "家庭 Ultra 额度面板"
API_SETTINGS_URL = "https://script.google.com/home/usersettings"
DEPLOY_RE = re.compile(r"\b(AKfy[A-Za-z0-9_-]{20,})\b")


def state_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get("FUT_OWNER_DIR") or ROOT / ".owner")


def exec_url(deployment_id: str) -> str:
    base = os.environ.get("FUT_OWNER_EXEC_BASE", "https://script.google.com/macros/s/")
    return f"{base}{deployment_id}/exec"


def say(text: str = "") -> None:
    print(text, flush=True)


def open_url(url: str) -> None:
    """Open a page for the owner; FUT_OWNER_NO_BROWSER=1 (tests) only prints it."""
    if os.environ.get("FUT_OWNER_NO_BROWSER"):
        say(f"  （未打开浏览器）{url}")
        return
    webbrowser.open(url)


def ask(prompt: str) -> str:
    if os.environ.get("FUT_OWNER_ASSUME_ENTER"):
        return ""
    try:
        return input(prompt)
    except EOFError:
        return ""


# ---------------------------------------------------------------- state


def load_state() -> Dict[str, Any]:
    path = state_dir() / "state.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_state(state: Dict[str, Any]) -> None:
    state_dir().mkdir(parents=True, exist_ok=True)
    (state_dir() / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- clasp


def clasp_cmd() -> List[str]:
    custom = os.environ.get("FUT_CLASP")  # JSON list, e.g. ["python", "fake_clasp.py"] in tests
    if custom:
        return json.loads(custom)
    local = shutil.which("clasp")
    if local:
        return [local]
    npx = shutil.which("npx")
    if npx:
        return [npx, "--yes", f"@google/clasp@{CLASP_VERSION}"]
    raise SystemExit(
        "需要 Node.js 才能自动部署（用来运行 Google 官方的 clasp）。\n"
        "Windows：winget install OpenJS.NodeJS.LTS    macOS：brew install node 或从 https://nodejs.org 安装\n"
        "装好后重新打开终端，再运行一次本命令。")


class ClaspError(RuntimeError):
    pass


def clasp(args: List[str], cwd: pathlib.Path, interactive: bool = False) -> str:
    cmd = clasp_cmd() + args
    if interactive:
        proc = subprocess.run(cmd, cwd=str(cwd))
        out = ""
    else:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        if "Apps Script API" in out and ("not enabled" in out or "has not been used" in out or "disabled" in out):
            raise ClaspError("API_DISABLED")
        raise ClaspError(f"clasp {args[0]} 失败：\n{out.strip()[-1500:]}")
    return out


def clasp_retry_api(args: List[str], cwd: pathlib.Path) -> str:
    """Run clasp; if the Apps Script API is off for this Google account, walk the owner through it."""
    for attempt in range(3):
        try:
            return clasp(args, cwd)
        except ClaspError as exc:
            if str(exc) != "API_DISABLED" or attempt == 2:
                raise
            say("\n需要打开一个开关：Google Apps Script API（只需一次）。")
            say(f"  浏览器会打开 {API_SETTINGS_URL}，把“Google Apps Script API”切到“开”。")
            open_url(API_SETTINGS_URL)
            ask("  打开后回到这里按回车继续……")
            time.sleep(3)
    raise AssertionError("unreachable")


REQUIRED_SCOPES = ("script.projects", "script.deployments")


def missing_scopes(granted: str) -> List[str]:
    """Google lets people untick permissions on the consent page; clasp then fails much later."""
    have = {s.rsplit("/", 1)[-1] for s in granted.split()}
    return [s for s in REQUIRED_SCOPES if s not in have]


def granted_scopes(rc: pathlib.Path) -> Optional[str]:
    """Scopes of the saved clasp token, or None if that cannot be checked (expired token, offline)."""
    def find(obj):
        if isinstance(obj, dict):
            if obj.get("access_token"):
                return obj
            for v in obj.values():
                hit = find(v)
                if hit:
                    return hit
        return None
    try:
        tok = find(json.loads(rc.read_text(encoding="utf-8"))) or {}
        if tok.get("scope"):
            return tok["scope"]
        url = "https://oauth2.googleapis.com/tokeninfo?access_token=" + urllib.parse.quote(tok["access_token"])
        with urllib.request.urlopen(url, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8")).get("scope", "")
    except Exception:  # noqa: BLE001 - best effort only
        return None


def ensure_login(cwd: pathlib.Path) -> None:
    rc = pathlib.Path.home() / ".clasprc.json"
    if os.environ.get("FUT_OWNER_SKIP_LOGIN"):
        return
    for attempt in range(3):
        if not rc.is_file():
            say("第 1 步：登录 Google（浏览器会打开）。用车主的 Google 账号登录，")
            say("  授权页上点“全选”（或把每一项都勾上）再继续，少勾一项后面就推送不了。")
            clasp(["login"], cwd, interactive=True)
        scopes = granted_scopes(rc)
        missing = missing_scopes(scopes) if scopes is not None else []
        if not missing:
            return
        say(f"\n登录时有权限没勾上（缺少：{', '.join(missing)}），需要重新登录一次，这次请点“全选”。")
        clasp(["logout"], cwd)
    raise ClaspError("登录权限还是不全：请重新运行，在授权页点“全选”。")


# ---------------------------------------------------------------- staging


def write_config(push_dir: pathlib.Path, endpoint: str, setup_hash: str) -> None:
    cfg = {"endpoint": endpoint, "setupHash": setup_hash}
    (push_dir / "Config.gs").write_text(
        "// GENERATED by tools/owner_setup.py on each push - do not edit by hand.\n"
        f"var FUT_CONFIG = {json.dumps(cfg, ensure_ascii=False)};\n", encoding="utf-8")


def stage(push_dir: pathlib.Path, endpoint: str, setup_hash: str) -> None:
    """Fresh copy of apps-script/ (with a current Bundle.gs) plus Config.gs, ready for clasp push."""
    build_bundle.main([])
    if push_dir.exists():
        for p in push_dir.iterdir():
            if p.is_file():
                p.unlink()
    push_dir.mkdir(parents=True, exist_ok=True)
    for p in APPS_SCRIPT_DIR.iterdir():
        if p.suffix in (".gs", ".json") and p.name != "Config.gs":
            shutil.copy2(str(p), str(push_dir / p.name))
    write_config(push_dir, endpoint, setup_hash)


def write_clasp_json(sdir: pathlib.Path, script_id: str) -> None:
    (sdir / ".clasp.json").write_text(json.dumps({"scriptId": script_id, "rootDir": "push"}), encoding="utf-8")


def push_and_deploy(sdir: pathlib.Path, state: Dict[str, Any], description: str) -> str:
    clasp_retry_api(["push", "--force"], sdir)
    if state.get("deployment_id"):
        clasp_retry_api(["update-deployment", state["deployment_id"], "-d", description], sdir)
        return state["deployment_id"]
    out = clasp_retry_api(["create-deployment", "-d", description], sdir)
    found = DEPLOY_RE.findall(out)
    if not found:
        raise ClaspError(f"没从 clasp 的输出里找到部署编号：\n{out.strip()[-800:]}")
    return found[-1]


# ---------------------------------------------------------------- owner bootstrap


def wait_for_authorization(endpoint: str, token: str, owner: str) -> Dict[str, Any]:
    """The web app runs as the owner, so the owner must grant its permissions once in the browser."""
    resp = post_json(endpoint, {"setup": token, "owner": owner}, timeout=60)
    if resp.get("ok") or "不是 JSON" not in str(resp.get("error", "")):
        return resp
    say("\n第 3 步：授权表格脚本（只需一次）。")
    say("  浏览器会打开接口地址：点“Review permissions / 查看权限”，选车主账号，")
    say("  如果出现“Google 尚未验证此应用”，点“高级”→“转至……（不安全）”→“允许”。")
    say("  （这是你自己的脚本，只在你自己的账号里运行。）")
    open_url(endpoint)
    for _ in range(40):
        ask("  授权完、看到一行 {\"ok\":true…} 之后，回到这里按回车……")
        resp = post_json(endpoint, {"setup": token, "owner": owner}, timeout=60)
        if resp.get("ok") or "不是 JSON" not in str(resp.get("error", "")):
            return resp
        say("  还没授权成功，再试一次。")
        if os.environ.get("FUT_OWNER_ASSUME_ENTER"):
            break
    return resp


def install_plugin(invite: str, extra: List[str]) -> int:
    cmd = [sys.executable, str(ROOT / "plugin" / "scripts" / "fut.py"), "install", "--invite-stdin", "--pretty"] + extra
    return subprocess.run(cmd, input=invite + "\n", text=True, encoding="utf-8").returncode


# ---------------------------------------------------------------- commands


def first_setup(args) -> int:
    sdir = state_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    state = load_state()
    if state.get("deployment_id") and not args.force:
        say(f"这台电脑已经部署过：{state.get('endpoint')}\n要更新代码请用 --update；要重来一遍加 --force。")
        return 1
    owner = (args.owner or ask("你在面板上显示的名字（车主）：")).strip()
    if not owner:
        say("名字不能为空")
        return 1

    ensure_login(sdir)
    push_dir = sdir / "push"
    if args.script_id:
        state["script_id"] = args.script_id
        state["deployment_id"] = args.deployment_id or ""
    else:
        say("第 2 步：新建表格并上传脚本……")
        if push_dir.exists():
            shutil.rmtree(str(push_dir))
        push_dir.mkdir(parents=True)
        if (sdir / ".clasp.json").exists():
            (sdir / ".clasp.json").unlink()
        out = clasp_retry_api(["create-script", "--type", "sheets", "--title", args.title, "--rootDir", "push"], sdir)
        project = json.loads((sdir / ".clasp.json").read_text(encoding="utf-8"))
        state["script_id"] = project["scriptId"]
        state["spreadsheet_id"] = project.get("parentId", [""])[0] if isinstance(project.get("parentId"), list) \
            else project.get("parentId", "")
        m = re.search(r"https://(?:drive|docs)\.google\.com/\S+", out)
        state["created_output"] = m.group(0) if m else ""
        state["deployment_id"] = ""
    write_clasp_json(sdir, state["script_id"])

    token = secrets.token_hex(24)
    setup_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    endpoint = exec_url(state["deployment_id"]) if state.get("deployment_id") else ""
    stage(push_dir, endpoint, setup_hash)
    state["deployment_id"] = push_and_deploy(sdir, state, "family-ultra-tracker setup")
    endpoint = exec_url(state["deployment_id"])
    state["endpoint"] = endpoint
    save_state(state)
    # second push so the sheet knows its own /exec address (for invites and install commands)
    stage(push_dir, endpoint, setup_hash)
    push_and_deploy(sdir, state, "family-ultra-tracker setup (address)")
    say(f"  接口地址：{endpoint}")

    resp = wait_for_authorization(endpoint, token, owner)
    if not resp.get("ok"):
        say(f"\n车主登记没有完成：{resp.get('error')}")
        say("  如果表格里已经有车主，直接在表格菜单“添加成员”给自己生成安装消息即可。")
        return 1
    state["spreadsheet_url"] = resp.get("spreadsheet_url", "")
    state["owner"] = owner
    save_state(state)
    # the token is single-use; push again without it so it is gone from the deployed code
    stage(push_dir, endpoint, "")
    push_and_deploy(sdir, state, "family-ultra-tracker")

    say("\n第 4 步：在这台电脑上安装插件……")
    code = 0 if args.no_plugin else install_plugin(resp["invite"], ["--no-schedule"] if args.no_schedule else [])
    say("\n完成！")
    say(f"  面板表格：{state['spreadsheet_url'] or '在 Google 云端硬盘里找“' + args.title + '”'}")
    say("  添加家人：打开表格 → 菜单“家庭额度面板” → “添加成员”，把弹出的安装消息私聊发给对方。")
    say("  分享表格：右上角“共享”，家人只给“查看者”。")
    return code


def update(args) -> int:
    sdir = state_dir()
    state = load_state()
    if args.script_id:
        state["script_id"] = args.script_id
    if args.deployment_id:
        state["deployment_id"] = args.deployment_id
    if not state.get("script_id") or not state.get("deployment_id"):
        say("找不到之前的部署记录。手动建的表格请加 --script-id（Apps Script → 项目设置 → 脚本 ID）"
            "和 --deployment-id（/macros/s/ 和 /exec 中间那段）。")
        return 1
    sdir.mkdir(parents=True, exist_ok=True)
    ensure_login(sdir)
    write_clasp_json(sdir, state["script_id"])
    state["endpoint"] = exec_url(state["deployment_id"])
    stage(sdir / "push", state["endpoint"], "")
    push_and_deploy(sdir, state, "family-ultra-tracker update")
    save_state(state)
    say(f"已更新，接口地址不变：{state['endpoint']}")
    say("家人重跑一次原来那条安装命令就会升级插件。")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="Family Ultra Tracker: 车主一键部署")
    p.add_argument("--update", action="store_true", help="只更新已部署的脚本（接口地址不变）")
    p.add_argument("--owner", help="车主在面板上显示的名字")
    p.add_argument("--title", default=SHEET_TITLE, help="新建表格的标题")
    p.add_argument("--script-id", help="接管手动建的表格：Apps Script 项目的脚本 ID")
    p.add_argument("--deployment-id", help="接管手动建的表格：现有网页应用的部署编号（保持地址不变）")
    p.add_argument("--force", action="store_true", help="已经部署过也重新来一遍")
    p.add_argument("--no-plugin", action="store_true", help="不在这台电脑上装插件")
    p.add_argument("--no-schedule", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    try:
        return update(args) if args.update else first_setup(args)
    except ClaspError as exc:
        say(f"\n{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
