"""Family view inside Antigravity: the "全家用了多少" command and the CLI status line.

The sheet stores a small summary after every panel render and returns it on each sync and on
explicit summary requests. This module caches it locally (summary.json) so the status line,
which Antigravity may run every 300 ms with a 5 s timeout, never touches the network.
"""

from __future__ import annotations

import json
import pathlib
import time
from typing import Any, Dict, List, Optional

from .config import SECRET_NAME, data_dir, gemini_dir
from .platform_layer import get_secret

GROUP_SHORT = {"Claude/GPT": "Claude", "Gemini": "Gemini"}
STALE_SECONDS = 10 * 60          # refresh the cache in the background after this
REFRESH_EVERY_SECONDS = 5 * 60   # ...but start at most one background refresh per 5 minutes
STATUSLINE_MARK = "family-ultra-tracker"
# Per-person Google quotas outside the shared pool; no public API, so links only (same list as Logic.gs).
OTHER_QUOTAS_LINE = ("其他额度（每人一份，不在全家共享池里，各自去网页查看）："
                     "[Gemini / Deep Research](https://gemini.google.com) · [NotebookLM](https://notebooklm.google.com) · "
                     "[Colab](https://colab.research.google.com) · [AI credits / 套餐](https://one.google.com)")


# ---------------------------------------------------------------- cache


def cache_path() -> pathlib.Path:
    return data_dir() / "summary.json"


def save_summary(summary: Optional[Dict[str, Any]]) -> None:
    if not isinstance(summary, dict):
        return
    data_dir().mkdir(parents=True, exist_ok=True)
    tmp = cache_path().with_suffix(".tmp")
    tmp.write_text(json.dumps({"fetched_at": time.time(), "summary": summary}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache_path())


def load_summary() -> Optional[Dict[str, Any]]:
    try:
        return json.loads(cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def fetch_summary(cfg: Dict[str, Any], fresh: bool) -> Dict[str, Any]:
    from .sync import base_payload, post_json  # local import: sync imports this module too
    key = get_secret(SECRET_NAME) or ""
    if not cfg.get("endpoint") or not key:
        return {"ok": False, "error": "还没安装好（缺接口地址或密钥）"}
    resp = post_json(cfg["endpoint"], {**base_payload(cfg, key), "summary": True, "fresh": bool(fresh)}, timeout=60)
    if resp.get("ok"):
        save_summary(resp.get("summary"))
    return resp


def needs_refresh(cached: Optional[Dict[str, Any]], now: float) -> bool:
    if not cached or now - float(cached.get("fetched_at") or 0) > STALE_SECONDS:
        stamp = data_dir() / "summary.refresh"
        try:
            last = stamp.stat().st_mtime
        except OSError:
            last = 0
        if now - last > REFRESH_EVERY_SECONDS:
            data_dir().mkdir(parents=True, exist_ok=True)
            stamp.write_text(str(now), encoding="utf-8")
            return True
    return False


# ---------------------------------------------------------------- formatting


def _pct(v: Any) -> str:
    return "—" if v is None else f"{float(v):.0f}%" if float(v) >= 10 else f"{float(v):.1f}%"


def _ago(ms: float, now: float) -> str:
    if not ms:
        return "从未"
    minutes = int(max(0, now - ms / 1000) // 60)
    if minutes < 1:
        return "刚刚"
    if minutes < 60:
        return f"{minutes} 分钟前"
    if minutes < 48 * 60:
        return f"{minutes // 60} 小时前"
    return f"{minutes // 1440} 天前"


def _reset_in(ms: float, now: float) -> str:
    if not ms:
        return ""
    left = ms / 1000 - now
    if left <= 0:
        return "已重置"
    hours = int(left // 3600)
    return f"{hours // 24}天{hours % 24}小时后重置" if hours >= 24 else f"{hours}小时后重置"


def statusline_text(cached: Optional[Dict[str, Any]], me: str, now: float) -> str:
    """One short line: pool used per group | my share | fair share."""
    if not cached or not cached.get("summary"):
        return "家庭额度：还没有数据（聊一句后自动同步）"
    s = cached["summary"]
    groups = s.get("groups") or {}
    pool = " · ".join(f"{GROUP_SHORT.get(g, g)} {_pct(v.get('used'))}" for g, v in groups.items())
    mine = next((m for m in s.get("members") or [] if m.get("name") == me), None)
    parts = [f"全车 {pool}" if pool else "全车 —"]
    if mine:
        own = " · ".join(f"{GROUP_SHORT.get(g, g)} {_pct((mine.get('pct') or {}).get(g))}" for g in groups)
        parts.append(f"我 {own}")
    if s.get("fair") is not None:
        parts.append(f"份额 {_pct(s['fair'])}")
    age = (now - float(cached.get("fetched_at") or now)) / 60
    tail = f" ({int(age)} 分钟前)" if age >= 30 else ""
    return "Ultra " + " ｜ ".join(parts) + tail


def family_table(cached: Optional[Dict[str, Any]], me: str, now: float) -> str:
    if not cached or not cached.get("summary"):
        return "还没有全家数据：表格还没生成过面板，或者本机还没同步成功。"
    s = cached["summary"]
    groups: List[str] = list((s.get("groups") or {}).keys())
    lines = [f"家庭 Ultra 额度（面板更新于 {_ago(s.get('at') or 0, now)}）", ""]
    for g in groups:
        info = s["groups"][g]
        extra = "，".join(x for x in [
            _reset_in(info.get("resetAt") or 0, now),
            f"5h 已用 {_pct(info.get('five'))}" if info.get("five") is not None else "",
            "已校准" if info.get("calibrated") else
            ("校准中，每人数值先按参考权重估算" if info.get("reference") else "校准中，每人数值先按原始用量估算"),
        ] if x)
        lines.append(f"- {g}：全车已用 {_pct(info.get('used'))}；{extra}")
    lines += ["", "| 成员 | " + " | ".join(groups) + " | 最近同步 |", "|---" * (len(groups) + 2) + "|"]
    for m in s.get("members") or []:
        name = m["name"] + ("（车主）" if m.get("owner") else "") + ("（我）" if m["name"] == me else "")
        cells = []
        for g in groups:
            v = (m.get("pct") or {}).get(g)
            over = v is not None and s.get("fair") is not None and v > s["fair"]
            cells.append(("≈ " + _pct(v) if v is not None else "—") + (" ⚠" if over else ""))
        lines.append(f"| {name} | " + " | ".join(cells) + f" | {_ago(m.get('lastSync') or 0, now)} |")
    un = [_pct((s["groups"][g] or {}).get("unattributed")) for g in groups]
    lines.append("| 未归属 | " + " | ".join(un) + " |  |")
    if s.get("fair") is not None:
        lines += ["", f"公平份额 {_pct(s['fair'])}，⚠ 表示超过。每人数值是估算，只统计 Antigravity。"]
    lines += ["", OTHER_QUOTAS_LINE]
    return "\n".join(lines)


# ---------------------------------------------------------------- Antigravity CLI status line


def cli_settings_path() -> pathlib.Path:
    return gemini_dir() / "antigravity-cli" / "settings.json"


def _is_ours(entry: Any) -> bool:
    return isinstance(entry, dict) and STATUSLINE_MARK in str(entry.get("command") or "")


def configure_statusline(command: str) -> str:
    """Add our line below the built-in one, unless the user already has their own status line."""
    path = cli_settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return f"跳过：{path} 不是合法 JSON，没有改动"
    if not isinstance(data, dict):
        return "跳过：settings.json 格式不认识"
    current = data.get("statusLine")
    if current and not _is_ours(current):
        return "跳过：你已经有自定义状态栏，没有覆盖（可以手动把本插件的 statusline 命令合进去）"
    data["statusLine"] = {"type": "command", "command": command, "stack_with_default": True}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return "已添加（Antigravity CLI 底部，叠在自带状态栏下面）"


def remove_statusline() -> bool:
    path = cli_settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if isinstance(data, dict) and _is_ours(data.get("statusLine")):
        del data["statusLine"]
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return True
    return False


def statusline_installed() -> bool:
    try:
        return _is_ours(json.loads(cli_settings_path().read_text(encoding="utf-8")).get("statusLine"))
    except (OSError, ValueError, AttributeError):
        return False
