"""Incremental transcript scanning into a local SQLite store, summarised in time buckets.

Transcript discovery follows rhymesofrivia/antigravity-token-usage-tracker (MIT):
~/.gemini/{antigravity,antigravity-cli,antigravity-ide}/brain/<conv>/.system_generated/logs/
transcript.jsonl, falling back to transcript_full.jsonl.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import pathlib
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .config import data_dir, iso_utc, normalize_ts, parse_ts

SURFACES = (("app", "antigravity"), ("cli", "antigravity-cli"), ("ide", "antigravity-ide"))
TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens")

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, offset INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    event_key TEXT PRIMARY KEY, surface TEXT, conv_id TEXT, created_at TEXT, bucket TEXT,
    model TEXT, input_tokens INTEGER, cache_read_tokens INTEGER, output_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS buckets (
    bucket TEXT NOT NULL, model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0, cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0,
    dirty INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (bucket, model)
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def open_db(path: Optional[pathlib.Path] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path or data_dir() / "usage.db"), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT v FROM meta WHERE k = ?", (key,)).fetchone()
    return row["v"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
        (key, value),
    )


# ---------------------------------------------------------------- discovery


def discover_transcripts(gemini_dir: pathlib.Path) -> List[Tuple[str, str, pathlib.Path]]:
    found: List[Tuple[str, str, pathlib.Path]] = []
    for surface, folder in SURFACES:
        brain = gemini_dir / folder / "brain"
        if not brain.is_dir():
            continue
        try:
            conv_dirs = sorted(p for p in brain.iterdir() if p.is_dir())
        except OSError:
            continue
        for conv in conv_dirs:
            logs = conv / ".system_generated" / "logs"
            compact, full = logs / "transcript.jsonl", logs / "transcript_full.jsonl"
            if compact.is_file() and compact.stat().st_size > 0:
                found.append((surface, conv.name, compact))
            elif full.is_file():
                found.append((surface, conv.name, full))
    return found


def transcript_roots(gemini_dir: pathlib.Path) -> List[pathlib.Path]:
    return [gemini_dir / folder / "brain" for _, folder in SURFACES if (gemini_dir / folder / "brain").is_dir()]


# ---------------------------------------------------------------- parsing


def bucket_start(ts: dt.datetime, minutes: int) -> str:
    ts = ts.astimezone(dt.timezone.utc)
    floored = ts.replace(minute=(ts.minute // minutes) * minutes, second=0, microsecond=0)
    return iso_utc(floored)


def parse_event(line: str, surface: str, conv_id: str) -> Optional[Dict[str, Any]]:
    """One transcript line -> token event, or None when the line carries no tokens."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if not isinstance(entry, dict) or not any(k in entry for k in TOKEN_KEYS):
        return None
    try:
        inp = int(entry.get("input_tokens") or 0)
        cache = int(entry.get("cache_read_tokens") or 0)
        out = int(entry.get("output_tokens") or 0)
    except (TypeError, ValueError):
        return None
    if inp <= 0 and cache <= 0 and out <= 0:
        return None
    created = parse_ts(entry.get("created_at"))
    if created is None:
        return None
    model = entry.get("model")
    model = model.strip() if isinstance(model, str) and model.strip() else "unknown"
    step = entry.get("step_index")
    if step is not None:
        key = f"{surface}:{conv_id}:{step}:{entry.get('type') or ''}"
    else:
        key = f"{surface}:{conv_id}:h:" + hashlib.sha1(line.encode("utf-8")).hexdigest()
    return {
        "event_key": key,
        "surface": surface,
        "conv_id": conv_id,
        "created": created,
        "created_at": iso_utc(created),
        "model": model[:100],
        "input_tokens": inp,
        "cache_read_tokens": cache,
        "output_tokens": out,
    }


# ---------------------------------------------------------------- ingestion


def ingest(conn: sqlite3.Connection, gemini_dir: pathlib.Path, since: str, bucket_minutes: int) -> int:
    """Read new transcript lines; return how many new token events were stored."""
    since_norm = normalize_ts(since)
    known = {r["path"]: r for r in conn.execute("SELECT * FROM files")}
    added = 0
    for surface, conv_id, path in discover_transcripts(gemini_dir):
        try:
            st = path.stat()
        except OSError:
            continue
        rec = known.get(str(path))
        if rec and rec["size"] == st.st_size and rec["mtime_ns"] == st.st_mtime_ns:
            continue
        start = rec["offset"] if rec and st.st_size >= rec["offset"] else 0
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                data = fh.read()
        except OSError:
            continue
        cut = data.rfind(b"\n")
        consumed = cut + 1 if cut >= 0 else 0
        events = []
        for raw in data[:consumed].splitlines():
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            ev = parse_event(line, surface, conv_id)
            if ev and (not since_norm or ev["created_at"] >= since_norm):
                events.append(ev)
        added += _store_events(conn, events, bucket_minutes)
        conn.execute(
            "INSERT INTO files (path, size, mtime_ns, offset) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(path) DO UPDATE SET size = excluded.size, mtime_ns = excluded.mtime_ns, "
            "offset = excluded.offset",
            (str(path), st.st_size, st.st_mtime_ns, start + consumed),
        )
        conn.commit()
    return added


def _store_events(conn: sqlite3.Connection, events: Iterable[Dict[str, Any]], bucket_minutes: int) -> int:
    added = 0
    for ev in events:
        bucket = bucket_start(ev["created"], bucket_minutes)
        cur = conn.execute(
            "INSERT OR IGNORE INTO events (event_key, surface, conv_id, created_at, bucket, model, "
            "input_tokens, cache_read_tokens, output_tokens) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ev["event_key"], ev["surface"], ev["conv_id"], ev["created_at"], bucket, ev["model"],
                ev["input_tokens"], ev["cache_read_tokens"], ev["output_tokens"],
            ),
        )
        if cur.rowcount != 1:
            continue
        added += 1
        conn.execute(
            "INSERT INTO buckets (bucket, model, input_tokens, cache_read_tokens, output_tokens, calls, dirty) "
            "VALUES (?, ?, ?, ?, ?, 1, 1) ON CONFLICT(bucket, model) DO UPDATE SET "
            "input_tokens = input_tokens + excluded.input_tokens, "
            "cache_read_tokens = cache_read_tokens + excluded.cache_read_tokens, "
            "output_tokens = output_tokens + excluded.output_tokens, "
            "calls = calls + 1, dirty = 1",
            (bucket, ev["model"], ev["input_tokens"], ev["cache_read_tokens"], ev["output_tokens"]),
        )
    return added


# ---------------------------------------------------------------- sync helpers


def dirty_rows(conn: sqlite3.Connection, limit: int) -> List[List[Any]]:
    rows = conn.execute(
        "SELECT bucket, model, input_tokens, cache_read_tokens, output_tokens, calls FROM buckets "
        "WHERE dirty = 1 ORDER BY bucket LIMIT ?",
        (limit,),
    ).fetchall()
    return [[r["bucket"], r["model"], r["input_tokens"], r["cache_read_tokens"], r["output_tokens"], r["calls"]] for r in rows]


def mark_clean(conn: sqlite3.Connection, rows: List[List[Any]]) -> None:
    conn.executemany(
        "UPDATE buckets SET dirty = 0 WHERE bucket = ? AND model = ? AND calls = ?",
        [(r[0], r[1], r[5]) for r in rows],
    )
    conn.commit()


def count_dirty(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM buckets WHERE dirty = 1").fetchone()[0])


def last_event_at(conn: sqlite3.Connection) -> str:
    row = conn.execute("SELECT MAX(created_at) FROM events").fetchone()
    return row[0] or ""


def totals_by_model(conn: sqlite3.Connection, since: str = "") -> List[Dict[str, Any]]:
    rows = conn.execute(
        "SELECT model, SUM(input_tokens) AS i, SUM(cache_read_tokens) AS c, SUM(output_tokens) AS o, "
        "COUNT(*) AS n FROM events WHERE created_at >= ? GROUP BY model ORDER BY SUM(input_tokens + output_tokens) DESC",
        (normalize_ts(since) or "",),
    ).fetchall()
    return [
        {"model": r["model"], "input_tokens": r["i"], "cache_read_tokens": r["c"], "output_tokens": r["o"], "calls": r["n"]}
        for r in rows
    ]
