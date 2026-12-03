# F-B41: events.created_at carries a UTC offset on NEW rows; legacy naive-local
# rows are never migrated. Both keep the local wall-clock prefix so the
# string-comparison consumers (retention cutoff, active-today) stay correct.
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import code_tools
from orchestrator.session import store


@pytest.fixture
def fb41_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = tmp_path / "sessions.db"
    monkeypatch.setattr(store, "_SESSIONS_DB", db)
    monkeypatch.setattr(code_tools, "_SESSIONS_DB", db)
    store._init_session_db()
    return db


def _created_at(db, event_id):
    with sqlite3.connect(db) as conn:
        return conn.execute(
            "SELECT created_at FROM events WHERE id=?", (event_id,)
        ).fetchone()[0]


def test_new_event_created_at_has_offset_and_parses(fb41_db):
    eid = store._log_session_event(
        "fb41", "read_file_range", {"file_path": "a.py"}, {}, 1, "ok",
    )
    raw = _created_at(fb41_db, eid)
    parsed = datetime.fromisoformat(raw)
    assert parsed.tzinfo is not None, raw
    assert parsed.utcoffset() == datetime.now().astimezone().utcoffset()
    # local wall-clock prefix preserved (legacy consumers compare strings)
    delta = abs((datetime.fromisoformat(raw[:19]) - datetime.now()).total_seconds())
    assert delta < 5, raw


def test_resolution_event_created_at_has_offset(fb41_db):
    eid = store._log_session_event(
        "fb41", "write_fix", {}, {"event_kind": "error", "error_name": "X"}, 1, "error", "X",
    )
    rid = store._record_error_resolution("fb41", eid, "recovered")
    raw = _created_at(fb41_db, rid)
    assert datetime.fromisoformat(raw).tzinfo is not None, raw


def test_active_today_accepts_legacy_naive_and_new_offset_rows(fb41_db):
    today_local = datetime.now().isoformat(timespec="seconds")
    yesterday_local = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
    today_offset = datetime.now().astimezone().isoformat(timespec="seconds")
    rows = [
        ("legacy-today", today_local),
        ("legacy-old", yesterday_local),
        ("offset-today", today_offset),
    ]
    with sqlite3.connect(fb41_db) as conn:
        for sid, ts in rows:
            conn.execute(
                "INSERT INTO events (session_id, tool_name, action_type, status, created_at) VALUES (?,?,?,?,?)",
                (sid, "read_file_range", "read", "ok", ts),
            )
        conn.commit()
        assert store._session_active_today(conn, "legacy-today") is True
        assert store._session_active_today(conn, "legacy-old") is False
        assert store._session_active_today(conn, "offset-today") is True


def test_retention_string_cutoff_still_matches_new_offset_rows(fb41_db):
    # _retention_cutoffs returns a NAIVE local ISO string; new offset rows
    # keep the same local prefix, so >= cutoff compares correctly.
    eid = store._log_session_event(
        "fb41-cut", "read_file_range", {}, {}, 1, "ok",
    )
    cutoff_iso, _epoch = store._retention_cutoffs(7)
    raw = _created_at(fb41_db, eid)
    assert raw[:19] >= cutoff_iso[:19]
