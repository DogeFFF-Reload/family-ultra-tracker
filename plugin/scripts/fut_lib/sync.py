"""Background sync: scan transcripts, POST changed buckets (and the official quota) to Apps Script."""

from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

from . import VERSION
from .config import SECRET_NAME, data_dir, gemini_dir, parse_ts, utc_now, utc_now_iso
from .platform_layer import FileLock, get_secret, platform_name
from .family import save_summary
from .quota import read_official
from .store import count_dirty, dirty_rows, get_meta, ingest, last_event_at, mark_clean, open_db, set_meta

MAX_ROWS_PER_POST = 1500
MAX_ROUNDS = 6


def post_json(url: str, payload: Dict[str, Any], timeout: int = 45) -> Dict[str, Any]:
    """POST JSON. Apps Script answers with a 302 to googleusercontent; urllib follows it as GET."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return {"ok": False, "error": f"HTTP {exc.code}"}
    except (urllib.error.URLError, OSError) as exc:
        return {"ok": False, "error": f"网络错误：{getattr(exc, 'reason', exc)}"}
    try:
        data = json.loads(text)
    except ValueError:
        return {"ok": False, "error": "接口返回的不是 JSON（部署权限要设成“任何人”）"}
    return data if isinstance(data, dict) else {"ok": False, "error": "接口返回格式不对"}


def base_payload(cfg: Dict[str, Any], key: str) -> Dict[str, Any]:
    return {
        "v": 1,
        "key": key,
        "member": cfg.get("member", ""),
        "device_id": cfg.get("device_id", ""),
        "device": cfg.get("device", ""),
        "platform": platform_name(),
        "plugin_version": VERSION,
        "bucket_minutes": int(cfg.get("bucket_minutes") or 10),
        "sent_at": utc_now_iso(),
    }


QUOTA_BACKOFF_CAP = 36  # failing devices (no agy) retry at most every 36 x interval (6h at 10 min)


def _quota_due(conn, cfg: Dict[str, Any]) -> bool:
    """Any device may report the official pool; the sheet tells us when it next wants a reading."""
    if not cfg.get("report_quota", True):
        return False
    now = utc_now()
    wanted_after = parse_ts(get_meta(conn, "quota_wanted_after"))
    if wanted_after is not None and now < wanted_after:
        return False
    last = parse_ts(get_meta(conn, "last_quota_attempt"))
    fails = int(get_meta(conn, "quota_fail_count") or 0)
    base = int(cfg.get("quota_min_interval_minutes") or 10)
    interval = dt.timedelta(minutes=base * min(2 ** fails, QUOTA_BACKOFF_CAP))
    return last is None or now - last >= interval


def _remember_quota_result(conn, ok: bool) -> None:
    fails = 0 if ok else int(get_meta(conn, "quota_fail_count") or 0) + 1
    set_meta(conn, "quota_fail_count", str(min(fails, 10)))


def run_sync(cfg: Dict[str, Any], force_quota: bool = False) -> Dict[str, Any]:
    endpoint = cfg.get("endpoint") or ""
    key = get_secret(SECRET_NAME) or ""
    if not endpoint or not key or not cfg.get("member"):
        return {"ok": False, "error": "还没配置成员名、接口地址或密钥，请先运行安装脚本"}

    pending_flag = data_dir() / "sync.pending"
    lock = FileLock(data_dir() / "sync.lock")
    if not lock.try_acquire():
        pending_flag.write_text(utc_now_iso(), encoding="utf-8")
        return {"ok": True, "skipped": "另一个同步正在进行，已排队"}

    result: Dict[str, Any] = {"ok": True, "sent_rows": 0, "new_events": 0}
    try:
        conn = open_db()
        try:
            for _ in range(MAX_ROUNDS):
                if pending_flag.exists():
                    pending_flag.unlink()
                result["new_events"] += ingest(
                    conn, gemini_dir(), cfg.get("since", ""), int(cfg.get("bucket_minutes") or 10)
                )
                rows = dirty_rows(conn, MAX_ROWS_PER_POST)
                payload = base_payload(cfg, key)
                payload["rows"] = rows
                payload["last_event_at"] = last_event_at(conn)
                quota_error: Optional[str] = None
                if force_quota or _quota_due(conn, cfg):
                    set_meta(conn, "last_quota_attempt", utc_now_iso())
                    conn.commit()
                    quota, quota_error = read_official(cfg)
                    _remember_quota_result(conn, bool(quota))
                    conn.commit()
                    payload["quota"] = quota
                    if quota_error:
                        payload["quota_error"] = quota_error[:300]
                    force_quota = False
                resp = post_json(endpoint, payload)
                if not resp.get("ok"):
                    result.update({"ok": False, "error": resp.get("error", "未知错误")})
                    break
                mark_clean(conn, rows)
                save_summary(resp.get("summary"))
                if parse_ts(resp.get("quota_wanted_after")):
                    set_meta(conn, "quota_wanted_after", resp["quota_wanted_after"])
                result["sent_rows"] += len(rows)
                if "quota" in payload:
                    if payload["quota"]:
                        result["quota"] = "已上报" if resp.get("quota") else "已读取（表格刚收到别人的读数，本次没存）"
                    else:
                        result["quota"] = f"读取失败：{quota_error}"
                if count_dirty(conn) == 0 and not pending_flag.exists():
                    break
            set_meta(conn, "last_sync", json.dumps({**result, "at": utc_now_iso()}, ensure_ascii=False))
            conn.commit()
        finally:
            conn.close()
    finally:
        lock.release()
    return result
