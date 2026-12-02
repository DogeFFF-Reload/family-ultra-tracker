"""Read the official shared-pool quota (any family device with agy can do this).

Primary source: `agy --print /usage --output-format json` (official CLI, no model calls).
Fallback: `python -m harness.usage --json` from Drkarmic/antigravity-harness, if configured.
Both return groups[].buckets[] with remaining_fraction / window / reset_time.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from .config import normalize_ts, utc_now_iso

AGY_ARGS = ["--print", "/usage", "--output-format", "json"]


def _run_json(cmd: List[str], cwd: Optional[str] = None, timeout: int = 60) -> Tuple[Optional[Any], str]:
    env = dict(os.environ)
    env["FUT_IN_SYNC"] = "1"  # our own Stop hook must not re-trigger a sync from this call
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # agy otherwise starts its self-updater (`agy --bg-updater`) in a new console, which pops up a
    # terminal window on Windows during background syncs. Only our calls; interactive agy still updates.
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    try:
        proc = subprocess.run(
            cmd, cwd=cwd, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            # background syncs have no console; without this Windows opens a window for agy.exe
            creationflags=0x08000000 if sys.platform == "win32" else 0,  # CREATE_NO_WINDOW
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"{cmd[0]}: {exc}"
    if proc.returncode != 0 or not proc.stdout.strip():
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or [f"exit {proc.returncode}"]
        return None, f"{os.path.basename(cmd[0])} 失败：{tail[0][:200]}"
    try:
        return json.loads(proc.stdout), ""
    except ValueError:
        return None, f"{os.path.basename(cmd[0])} 输出不是 JSON"


def find_groups(payload: Any) -> Optional[List[Any]]:
    """Locate the `groups` list wherever the source nests it."""
    if isinstance(payload, dict):
        groups = payload.get("groups")
        if isinstance(groups, list):
            return groups
        for value in payload.values():
            found = find_groups(value)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = find_groups(value)
            if found is not None:
                return found
    return None


def _window(bucket: Dict[str, Any]) -> str:
    raw = f"{bucket.get('window') or ''} {bucket.get('name') or ''} {bucket.get('label') or ''}".lower()
    if "week" in raw:
        return "weekly"
    if "5h" in raw or "five" in raw or "5 hour" in raw or "5-hour" in raw:
        return "5h"
    return str(bucket.get("window") or "unknown")


def normalize(payload: Any, source: str) -> Optional[Dict[str, Any]]:
    groups = find_groups(payload)
    if not groups:
        return None
    out_groups = []
    for grp in groups:
        if not isinstance(grp, dict):
            continue
        buckets = []
        for b in grp.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            frac = b.get("remaining_fraction")
            if frac is None and b.get("remaining_percent") is not None:
                frac = float(b["remaining_percent"]) / 100.0
            if frac is None:
                continue
            frac = min(1.0, max(0.0, float(frac)))
            reset = normalize_ts(b.get("reset_time") or b.get("reset_time_utc") or "")
            if reset.startswith("1970"):
                reset = ""
            buckets.append({
                "window": _window(b),
                "used_pct": round((1.0 - frac) * 100.0, 2),
                "reset_at": reset,
                "disabled": bool(b.get("disabled")),
            })
        if buckets:
            out_groups.append({"name": str(grp.get("name") or "unknown"), "buckets": buckets})
    if not out_groups:
        return None
    return {"captured_at": utc_now_iso(), "source": source, "groups": out_groups}


def read_official(cfg: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    errors = []
    custom = cfg.get("quota_command") or []
    if custom:
        payload, err = _run_json([str(x) for x in custom])
        result = normalize(payload, "custom") if payload is not None else None
        if result:
            return result, ""
        errors.append(err or "自定义命令没有返回 groups")
    agy = shutil.which("agy")
    if agy:
        payload, err = _run_json([agy] + AGY_ARGS)
        result = normalize(payload, "agy") if payload is not None else None
        if result:
            return result, ""
        errors.append(err or "agy /usage 没有返回 groups")
    else:
        errors.append("找不到 agy 命令")
    harness_dir = cfg.get("harness_dir") or ""
    if harness_dir:
        payload, err = _run_json([sys.executable, "-m", "harness.usage", "--json"], cwd=harness_dir)
        result = normalize(payload, "harness") if payload is not None else None
        if result:
            return result, ""
        errors.append(err or "harness.usage 没有返回 groups")
    return None, "；".join(errors)
