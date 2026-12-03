#!/usr/bin/env python3
"""Family Ultra Tracker CLI.

  hook-stop        Antigravity Stop hook: spawn a background sync and return at once
  sync             Scan transcripts and upload changed usage buckets (+ official quota)
  install          Copy the plugin into Antigravity, store the key, register the schedule
  uninstall        Remove plugin, schedule and key (data kept unless --purge)
  doctor           Self-check: interpreter, config, key, endpoint, transcripts, agy
  status           Local usage since install, last sync result
  quota            Print the official quota reading (does not upload)
  family           The whole family's share of the pool (from the sheet), as a table
  statusline       One line for the Antigravity CLI status line (cached, never blocks)
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from fut_lib import PLUGIN_NAME, VERSION  # noqa: E402
from fut_lib import platform_layer as plat  # noqa: E402
from fut_lib.config import (  # noqa: E402
    SECRET_NAME, data_dir, gemini_dir, installed_plugin_dir, load_config, parse_invite, save_config,
    utc_now_iso,
)
from fut_lib import family  # noqa: E402
from fut_lib.quota import read_official  # noqa: E402
from fut_lib.store import discover_transcripts, get_meta, open_db, totals_by_model, transcript_roots  # noqa: E402
from fut_lib.sync import base_payload, post_json, run_sync  # noqa: E402

THIS_SCRIPT = pathlib.Path(__file__).resolve()
SOURCE_PLUGIN_DIR = THIS_SCRIPT.parent.parent


def emit(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def shell_join(args) -> str:
    return subprocess.list2cmdline(args) if plat.IS_WINDOWS else " ".join(shlex.quote(a) for a in args)


# ---------------------------------------------------------------- hooks


def cmd_hook_stop(_args) -> int:
    # On Windows the hook runs under pythonw.exe (no console window), where stdin/stdout are None
    # unless Antigravity passes pipes.
    try:
        if sys.stdin is not None and not sys.stdin.isatty():
            sys.stdin.read()
    except (OSError, ValueError):
        pass
    if not os.environ.get("FUT_IN_SYNC"):
        try:
            env = dict(os.environ)
            env["FUT_IN_SYNC"] = "1"
            plat.spawn_detached([sys.executable, str(THIS_SCRIPT), "sync", "--quiet"], env=env)
        except OSError:
            pass
    if sys.stdout is not None:
        sys.stdout.write("{}\n")
    return 0


def cmd_sync(args) -> int:
    result = run_sync(load_config(), force_quota=args.quota)
    if not args.quiet:
        emit(result)
    return 0 if result.get("ok") else 1


# ---------------------------------------------------------------- install


def statusline_command(target: pathlib.Path, python: str) -> str:
    return shell_join([python, str(target / "scripts" / "fut.py"), "statusline"])


def render_templates(target: pathlib.Path, python: str) -> None:
    script = str(target / "scripts" / "fut.py")
    # pythonw.exe on Windows: the Antigravity app is a GUI program, and starting the console
    # python.exe from it flashes a terminal window after every chat turn.
    command = shell_join([plat.windowless_python(python), script, "hook-stop"])
    hooks = {PLUGIN_NAME: {"Stop": [{"type": "command", "command": command, "timeout": 10}]}}
    (target / "hooks.json").write_text(json.dumps(hooks, ensure_ascii=False, indent=2), encoding="utf-8")
    skill_tpl = (target / "templates" / "SKILL.md.in").read_text(encoding="utf-8")
    skill_dir = target / "skills" / "family-ultra"
    skill_dir.mkdir(parents=True, exist_ok=True)
    run_prefix = shell_join([python, script])
    (skill_dir / "SKILL.md").write_text(skill_tpl.replace("{{RUN}}", run_prefix), encoding="utf-8")


def read_stdin_line() -> str:
    """One secret line from a pipe. Windows PowerShell on a UTF-8 console prepends a BOM."""
    return sys.stdin.readline().strip().lstrip("﻿").strip()


def cmd_install(args) -> int:
    python = sys.executable
    if plat.is_store_stub(python):
        emit({"ok": False, "error": "当前解释器是微软商店的占位程序，请先安装 python.org 的 Python"})
        return 1
    invite = read_stdin_line() if args.invite_stdin else (args.invite or "")
    if invite:
        try:
            inv = parse_invite(invite)
        except ValueError as exc:
            return fail(args, str(exc))
        member, endpoint, key, owner = inv["member"], inv["endpoint"], inv["key"], inv["owner"] or args.owner
    else:
        key = read_stdin_line() if args.key_stdin else (args.key or "")
        member, endpoint, owner = (args.member or "").strip(), (args.endpoint or "").strip(), args.owner
        if not key or not member or not endpoint:
            return fail(args, "需要邀请码（--invite / --invite-stdin），或者成员名、接口地址和密钥（--key-stdin）")

    target = installed_plugin_dir()
    if SOURCE_PLUGIN_DIR.resolve() != target.resolve():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            str(SOURCE_PLUGIN_DIR), str(target), dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    render_templates(target, python)

    plat.set_secret(SECRET_NAME, key)
    cfg = load_config()
    cfg["member"] = member
    cfg["endpoint"] = endpoint
    cfg["owner_device"] = bool(owner)
    cfg["report_quota"] = not args.no_quota
    if args.device:
        cfg["device"] = args.device.strip()
    if args.harness_dir is not None:
        cfg["harness_dir"] = args.harness_dir
    save_config(cfg)

    schedule = "已跳过"
    if not args.no_schedule:
        try:
            schedule = plat.install_schedule(python, str(target / "scripts" / "fut.py"))
        except (OSError, subprocess.CalledProcessError) as exc:
            schedule = f"设置失败：{exc}"
    statusline = "已跳过" if args.no_statusline else family.configure_statusline(statusline_command(target, python))
    try:
        run_sync(cfg)  # first sync also fetches the family summary for the status line
    except Exception:  # noqa: BLE001 - install must not fail on a network hiccup
        pass
    checks = run_doctor(cfg)
    ok = all(c["ok"] for c in checks if c.get("required"))
    if args.pretty:
        print_checks(checks)
        return 0 if ok else 2
    emit({
        "ok": ok,
        "plugin_dir": str(target),
        "data_dir": str(data_dir()),
        "schedule": schedule,
        "statusline": statusline,
        "checks": checks,
    })
    return 0


def fail(args, message: str) -> int:
    if getattr(args, "pretty", False):
        sys.stdout.write("✗ " + message + "\n")
    else:
        emit({"ok": False, "error": message})
    return 1


def print_checks(checks) -> None:
    """Human-readable doctor output for the installers."""
    for c in checks:
        mark = "✓" if c["ok"] else ("✗" if c.get("required") else "·")
        sys.stdout.write(f"  {mark} {c['name']}：{c['detail']}\n")
    bad = [c for c in checks if c.get("required") and not c["ok"]]
    if bad:
        sys.stdout.write("\n有必需的检查没通过，请把上面这几行截图发给车主。\n")


def cmd_uninstall(args) -> int:
    plat.remove_schedule()
    plat.delete_secret(SECRET_NAME)
    family.remove_statusline()
    target = installed_plugin_dir()
    removed = []
    if target.is_dir() and target.resolve() != SOURCE_PLUGIN_DIR.resolve():
        shutil.rmtree(str(target), ignore_errors=True)
        removed.append(str(target))
    if args.purge:
        shutil.rmtree(str(data_dir()), ignore_errors=True)
        removed.append(str(data_dir()))
    emit({"ok": True, "removed": removed, "note": "数据目录已保留" if not args.purge else ""})
    return 0


# ---------------------------------------------------------------- doctor / status


def endpoint_ok(url: str) -> bool:
    """https only; plain http is accepted for a local test server and nothing else."""
    url = str(url or "")
    return url.startswith("https://") or url.startswith(("http://127.0.0.1:", "http://localhost:"))


def run_doctor(cfg) -> list:
    checks = []

    def add(name, ok, detail, required=True):
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "required": required})

    add("Python", sys.version_info >= (3, 8) and not plat.is_store_stub(sys.executable),
        f"{sys.executable} ({sys.version.split()[0]})")
    add("成员名", bool(cfg.get("member")), cfg.get("member") or "未设置")
    add("接口地址", endpoint_ok(cfg.get("endpoint", "")), cfg.get("endpoint") or "未设置")
    key = plat.get_secret(SECRET_NAME)
    add("密钥", bool(key), "已保存在系统钥匙串/凭据管理器" if key else "未找到")

    hooks = installed_plugin_dir() / "hooks.json"
    add("插件已安装", hooks.is_file(), str(installed_plugin_dir()))
    roots = transcript_roots(gemini_dir())
    add("找到对话记录目录", bool(roots),
        f"{len(discover_transcripts(gemini_dir()))} 个对话，目录：" + ", ".join(str(r) for r in roots)
        if roots else "还没有（用 Antigravity 聊一次后再检查）", required=False)
    add("CLI 状态栏", family.statusline_installed(),
        "已添加：Antigravity CLI 底部显示全家额度" if family.statusline_installed() else "未添加（不影响统计）",
        required=False)
    add("定时同步", plat.schedule_installed(), "已注册" if plat.schedule_installed() else "未注册", required=False)

    if cfg.get("endpoint") and key:
        resp = post_json(cfg["endpoint"], {**base_payload(cfg, key), "ping": True}, timeout=30)
        if resp.get("ok"):
            detail = f"接口识别为成员「{resp.get('member')}」" + ("（车主）" if resp.get("owner") else "")
            mismatch = resp.get("member") != cfg.get("member")
            if mismatch:
                detail += f"，但本机配置的成员名是「{cfg.get('member')}」，请改成一致"
            add("接口连通", not mismatch, detail)
            if cfg.get("owner_device") and not resp.get("owner"):
                add("车主身份", False, "本机设为车主设备，但表格里这个成员不是车主")
        else:
            add("接口连通", False, resp.get("error", "失败"))

    if cfg.get("report_quota", True):
        agy = shutil.which("agy")
        if agy:
            detail = f"{agy}，本机会帮全家上报官方额度"
        elif cfg.get("harness_dir"):
            detail = "未找到 agy，将使用 harness：" + cfg["harness_dir"]
        else:
            detail = "未找到 agy：本机只上报用量，官方额度靠其他装了 agy 的家人电脑"
        add("官方额度读取", bool(agy) or bool(cfg.get("harness_dir")), detail, required=False)
    return checks


def cmd_doctor(_args) -> int:
    checks = run_doctor(load_config())
    emit({"ok": all(c["ok"] for c in checks if c["required"]), "version": VERSION, "checks": checks})
    return 0


def cmd_status(_args) -> int:
    cfg = load_config()
    conn = open_db()
    try:
        last = get_meta(conn, "last_sync")
        emit({
            "member": cfg.get("member"),
            "device": cfg.get("device"),
            "owner_device": cfg.get("owner_device"),
            "report_quota": cfg.get("report_quota", True),
            "counting_since": cfg.get("since"),
            "by_model": totals_by_model(conn, cfg.get("since", "")),
            "last_sync": json.loads(last) if last else None,
        })
    finally:
        conn.close()
    return 0


def cmd_family(args) -> int:
    cfg = load_config()
    resp = family.fetch_summary(cfg, fresh=not args.cached)
    cached = family.load_summary()
    if args.quiet:
        return 0 if resp.get("ok") else 1
    if args.json:
        emit({"ok": bool(resp.get("ok")), "error": resp.get("error"), **(cached or {})})
    else:
        if not resp.get("ok"):
            sys.stdout.write(f"（没连上表格：{resp.get('error')}，下面是上次缓存的数据）\n\n")
        sys.stdout.write(family.family_table(cached, cfg.get("member", ""), time.time()) + "\n")
    return 0 if resp.get("ok") or cached else 1


def cmd_statusline(_args) -> int:
    """Runs up to every 300 ms with a 5 s timeout: read the local cache only, refresh it in the background."""
    try:
        if not sys.stdin.isatty():
            sys.stdin.read()
    except (OSError, ValueError):
        pass
    try:
        now = time.time()
        cached = family.load_summary()
        if family.needs_refresh(cached, now):
            try:
                plat.spawn_detached([sys.executable, str(THIS_SCRIPT), "family", "--quiet", "--cached"])
            except OSError:
                pass
        sys.stdout.write(family.statusline_text(cached, load_config().get("member", ""), now) + "\n")
    except Exception:  # noqa: BLE001 - a status line must never error out
        sys.stdout.write("家庭额度：暂时读不到\n")
    return 0


def cmd_quota(_args) -> int:
    quota, err = read_official(load_config())
    emit({"ok": bool(quota), "quota": quota, "error": err or None, "at": utc_now_iso()})
    return 0 if quota else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="fut", description="Family Ultra Tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hook-stop").set_defaults(func=cmd_hook_stop)
    s = sub.add_parser("sync")
    s.add_argument("--quiet", action="store_true")
    s.add_argument("--quota", action="store_true", help="本次强制读取并上报官方额度")
    s.set_defaults(func=cmd_sync)
    i = sub.add_parser("install")
    i.add_argument("--invite", help="车主表格生成的邀请码（FUT1. 开头），包含成员名、接口地址和密钥")
    i.add_argument("--invite-stdin", action="store_true", help="从标准输入读取邀请码")
    i.add_argument("--member")
    i.add_argument("--endpoint")
    i.add_argument("--key")
    i.add_argument("--key-stdin", action="store_true")
    i.add_argument("--pretty", action="store_true", help="给人看的输出（安装脚本用）")
    i.add_argument("--owner", action="store_true")
    i.add_argument("--no-quota", action="store_true", help="本机不读取官方额度")
    i.add_argument("--no-statusline", action="store_true", help="不在 Antigravity CLI 底部显示全家额度")
    i.add_argument("--device")
    i.add_argument("--harness-dir")
    i.add_argument("--no-schedule", action="store_true")
    i.set_defaults(func=cmd_install)
    u = sub.add_parser("uninstall")
    u.add_argument("--purge", action="store_true")
    u.set_defaults(func=cmd_uninstall)
    sub.add_parser("doctor").set_defaults(func=cmd_doctor)
    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("quota").set_defaults(func=cmd_quota)
    f = sub.add_parser("family")
    f.add_argument("--json", action="store_true")
    f.add_argument("--quiet", action="store_true")
    f.add_argument("--cached", action="store_true", help="不让表格重新计算，直接取它上次的结果")
    f.set_defaults(func=cmd_family)
    sub.add_parser("statusline").set_defaults(func=cmd_statusline)
    return p


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
