"""Paths, config file and time helpers."""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import socket
import uuid
from typing import Any, Dict, Optional

from . import PLUGIN_NAME

SECRET_NAME = "key"

DEFAULTS: Dict[str, Any] = {
    "member": "",
    "device": "",
    "device_id": "",
    "endpoint": "",
    "since": "",
    "owner_device": False,
    "report_quota": True,
    "quota_min_interval_minutes": 10,
    "quota_command": [],
    "harness_dir": "",
    "bucket_minutes": 10,
}


def gemini_dir() -> pathlib.Path:
    override = os.environ.get("FUT_GEMINI_DIR")
    return pathlib.Path(override) if override else pathlib.Path.home() / ".gemini"


def plugins_dir() -> pathlib.Path:
    return gemini_dir() / "config" / "plugins"


def installed_plugin_dir() -> pathlib.Path:
    return plugins_dir() / PLUGIN_NAME


def data_dir() -> pathlib.Path:
    override = os.environ.get("FUT_DATA_DIR")
    path = (
        pathlib.Path(override)
        if override
        else gemini_dir() / "antigravity" / "plugin_data" / PLUGIN_NAME
    )
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> pathlib.Path:
    return data_dir() / "config.json"


# ---------------------------------------------------------------- time


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso_utc(value: dt.datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_now_iso() -> str:
    return iso_utc(utc_now())


_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(\.\d+)?\s*(Z|z|[+-]\d{2}:?\d{2})?$"
)


def parse_ts(value: Any) -> Optional[dt.datetime]:
    """Parse ISO-8601 timestamps (Z, offsets, any fraction length). Naive -> UTC."""
    if isinstance(value, (int, float)):
        seconds = value / 1000.0 if value > 1e11 else float(value)
        return dt.datetime.fromtimestamp(seconds, dt.timezone.utc)
    if not isinstance(value, str):
        return None
    m = _TS_RE.match(value.strip())
    if not m:
        return None
    year, month, day, hour, minute, second = (int(m.group(i)) for i in range(1, 7))
    tz_raw = m.group(8)
    tz = dt.timezone.utc
    if tz_raw and tz_raw not in ("Z", "z"):
        sign = 1 if tz_raw[0] == "+" else -1
        digits = tz_raw[1:].replace(":", "")
        tz = dt.timezone(sign * dt.timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))
    try:
        return dt.datetime(year, month, day, hour, minute, second, tzinfo=tz).astimezone(
            dt.timezone.utc
        )
    except ValueError:
        return None


def normalize_ts(value: Any) -> str:
    parsed = parse_ts(value)
    return iso_utc(parsed) if parsed else ""


# ---------------------------------------------------------------- config


def load_config() -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    path = config_path()
    if path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                cfg.update(stored)
        except (OSError, ValueError):
            pass
    changed = False
    if not cfg.get("device_id"):
        cfg["device_id"] = uuid.uuid4().hex
        changed = True
    if not cfg.get("device"):
        cfg["device"] = socket.gethostname().split(".")[0]
        changed = True
    if not cfg.get("since"):
        cfg["since"] = utc_now_iso()
        changed = True
    if changed:
        save_config(cfg)
    return cfg


def save_config(cfg: Dict[str, Any]) -> None:
    path = config_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(str(tmp), str(path))


# ---------------------------------------------------------------- invite codes

INVITE_PREFIX = "FUT1."


def parse_invite(code: str) -> Dict[str, Any]:
    """Decode an invite made by the owner's sheet: FUT1.<base64url(JSON {m, e, k, o})>."""
    import base64

    code = "".join((code or "").replace("﻿", "").split())  # tolerate BOMs and chat-app line breaks
    if not code.startswith(INVITE_PREFIX):
        raise ValueError("邀请码应以 FUT1. 开头，请从车主发来的消息里完整复制")
    body = code[len(INVITE_PREFIX):]
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ValueError("邀请码不完整或被改动过，请重新复制") from None
    if not isinstance(data, dict):
        raise ValueError("邀请码格式不对")
    member, endpoint, key = (str(data.get(k) or "").strip() for k in ("m", "e", "k"))
    if not member or not key or not endpoint.startswith(("https://", "http://")):
        raise ValueError("邀请码缺少成员名、接口地址或密钥")
    return {"member": member, "endpoint": endpoint, "key": key, "owner": bool(data.get("o"))}
