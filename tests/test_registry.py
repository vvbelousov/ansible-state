import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from ansible_state.observation import ingest
from ansible_state.state import Registry


def observation(path="/etc/app", checksum="abc", run="run1"):
    return {"host": "node", "resource_type": "copy", "resource_path": path,
            "checksum": checksum, "attributes": {"mode": "0644"}, "last_run": run}


def write_legacy(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE observations (
            host TEXT, resource_type TEXT, resource_path TEXT, checksum TEXT,
            attributes TEXT, last_run TEXT,
            PRIMARY KEY (host, resource_type, resource_path)
        )""")
        db.execute(
            "INSERT INTO observations VALUES (?, ?, ?, ?, ?, ?)",
            ("node", "copy", "/etc/app", "abc", '{"mode":"0644"}', "run1"),
        )


def test_registry_upsert_and_plain_json(tmp_path):
    path = tmp_path / "state.json"
    registry = Registry(path)
    registry.record_many([observation()])
    updated = observation(checksum="def", run="run2")
    other = observation(path="/etc/another")
    registry.record_many([updated, other])
    expected = [other, updated]
    assert Registry(path).list_resources() == expected
    assert json.loads(path.read_text()) == {"schema_version": 1, "resources": expected}


def test_ingest_ignores_skipped_absent_and_unrelated(tmp_path):
    events = tmp_path / "events.jsonl"
    base = {"status": "ok", "host": "node", "action": "copy",
            "result": {"dest": "/etc/app", "checksum": "abc"}, "args": {}}
    rows = [base, {**base, "status": "skipped"},
            {**base, "action": "shell"},
            {**base, "args": {"state": "absent"}}]
    events.write_text("\n".join(json.dumps(row) for row in rows))
    registry = Registry(tmp_path / "state.json")
    assert ingest(events, registry, "run1") == 1
    assert len(registry.list_resources()) == 1


@pytest.mark.parametrize("custom", [False, True])
def test_migration_from_existing_state(tmp_path, monkeypatch, custom):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANSIBLE_STATE_FILE", raising=False)
    monkeypatch.delenv("ANSIBLE_STATE_DB", raising=False)
    old = tmp_path / ".ansible-state/state.db"
    new = tmp_path / ".ansible-state/state.json"
    if custom:
        old = tmp_path / "registry #1"
        new = tmp_path / "registry #1.json"
        monkeypatch.setenv("ANSIBLE_STATE_DB", str(old))
    write_legacy(old)
    original = old.read_bytes()
    registry = Registry.from_environment()
    assert registry.list_resources() == [observation()]
    assert json.loads(new.read_text())["resources"] == [observation()]
    assert old.read_bytes() == original
    updated = observation(checksum="new")
    registry.record_many([updated])
    assert Registry.from_environment().list_resources() == [updated]
    assert old.read_bytes() == original


def test_first_apply_merges_legacy_and_new_records(tmp_path, monkeypatch):
    legacy = tmp_path / "legacy.db"
    target = tmp_path / "custom.json"
    write_legacy(legacy)
    monkeypatch.setenv("ANSIBLE_STATE_FILE", str(target))
    monkeypatch.setenv("ANSIBLE_STATE_DB", str(legacy))
    new = observation(path="/etc/other")
    Registry.from_environment().record_many([new])
    assert json.loads(target.read_text())["resources"] == [observation(), new]


def test_failed_replace_leaves_the_previous_state_intact(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    registry = Registry(path)
    registry.record_many([observation()])
    original = path.read_bytes()

    def fail_replace(self, target):
        raise OSError("replace failed")

    monkeypatch.setattr(type(path), "replace", fail_replace)
    with pytest.raises(OSError, match="replace failed"):
        registry.record_many([observation(checksum="new"), observation(path="/etc/other")])
    assert path.read_bytes() == original
    assert not list(tmp_path.glob(".*.tmp"))


def test_concurrent_updates_keep_both_runs_and_import_legacy_once(tmp_path):
    legacy = tmp_path / "state.db"
    write_legacy(legacy)
    target = tmp_path / "state.json"
    barrier = Barrier(2, timeout=5)

    def update(path):
        registry = Registry(target, legacy)
        barrier.wait()
        registry.record_many([observation(path=path)])

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, ("/etc/first", "/etc/second")))
    assert Registry(target).list_resources() == [
        observation(), observation(path="/etc/first"), observation(path="/etc/second")
    ]


@pytest.mark.parametrize("raw", ["{", '{"schema_version":9,"resources":[]}'])
def test_invalid_json_state_is_neither_reset_nor_reimported(tmp_path, raw):
    path = tmp_path / "state.json"
    legacy = tmp_path / "state.db"
    write_legacy(legacy)
    path.write_text(raw)
    registry = Registry(path, legacy)
    with pytest.raises(ValueError):
        registry.list_resources()
    with pytest.raises(ValueError):
        registry.record_many([observation()])
    assert path.read_text() == raw
