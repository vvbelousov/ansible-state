"""Local JSON registry of observations from successful Ansible runs."""
from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

DEFAULT_STATE = Path(".ansible-state/state.json")
DEFAULT_LEGACY_STATE = DEFAULT_STATE.with_suffix(".db")
SCHEMA_VERSION = 1


def resource_key(resource: dict) -> tuple[str, str, str]:
    return resource["host"], resource["resource_type"], resource["resource_path"]


class Registry:
    def __init__(self, path: str | Path, legacy_path: str | Path | None = None):
        self.path = Path(path).resolve()
        self.legacy_path = Path(legacy_path).resolve() if legacy_path is not None else None
        if self.path == self.legacy_path:
            raise ValueError("JSON and legacy SQLite state must use different paths")

    @classmethod
    def from_environment(cls) -> Registry:
        path = os.environ.get("ANSIBLE_STATE_FILE")
        legacy = os.environ.get("ANSIBLE_STATE_DB")
        if path:
            return cls(path, legacy)
        if legacy and Path(legacy).resolve() != DEFAULT_LEGACY_STATE.resolve():
            return cls(f"{legacy}.json", legacy)
        return cls(DEFAULT_STATE, DEFAULT_LEGACY_STATE)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Keep the lock on a separate inode so it survives replacing the state.
        with self.path.with_name(f"{self.path.name}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _read(self) -> list[dict] | None:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"Invalid JSON state in {self.path}: {exc}") from exc
        if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
                or data["schema_version"] != SCHEMA_VERSION):
            raise ValueError(f"Unsupported state schema in {self.path}")
        return self._validate(data.get("resources"), self.path)

    @staticmethod
    def _validate(resources: object, path: Path) -> list[dict]:
        if not isinstance(resources, list) or not all(
            isinstance(resource, dict)
            and all(isinstance(resource.get(field), str)
                    for field in ("host", "resource_type", "resource_path", "last_run"))
            and "checksum" in resource
            and (resource["checksum"] is None or isinstance(resource["checksum"], str))
            and isinstance(resource.get("attributes"), dict)
            for resource in resources
        ):
            raise ValueError(f"Invalid resources in {path}")
        if len({resource_key(resource) for resource in resources}) != len(resources):
            raise ValueError(f"Duplicate resources in {path}")
        return sorted(resources, key=resource_key)

    def _read_legacy(self) -> list[dict] | None:
        import sqlite3

        if self.legacy_path is None:
            return None
        try:
            self.legacy_path.stat()
        except FileNotFoundError:
            return None
        try:
            with closing(sqlite3.connect(f"{self.legacy_path.as_uri()}?mode=ro", uri=True)) as db:
                rows = db.execute(
                    "SELECT host, resource_type, resource_path, checksum, attributes, last_run "
                    "FROM observations"
                ).fetchall()
            resources = [
                {"host": host, "resource_type": kind, "resource_path": path,
                 "checksum": checksum, "attributes": json.loads(attributes), "last_run": run}
                for host, kind, path, checksum, attributes, run in rows
            ]
            return self._validate(resources, self.legacy_path)
        except (sqlite3.Error, ValueError) as exc:
            raise ValueError(f"Cannot import SQLite state from {self.legacy_path}: {exc}") from exc

    def _write(self, resources: list[dict]) -> None:
        data = {"schema_version": SCHEMA_VERSION, "resources": sorted(resources, key=resource_key)}
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as stream:
                temporary = Path(stream.name)
                json.dump(data, stream, indent=2, sort_keys=True, ensure_ascii=False)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def list_resources(self) -> list[dict]:
        resources = self._read()
        if resources is not None:
            return resources
        if self.legacy_path is None or not self.legacy_path.exists():
            return []
        with self._locked():
            resources = self._read()
            if resources is not None:
                return resources
            resources = self._read_legacy()
            if resources is None:
                return []
            self._write(resources)
            return resources

    def record_many(self, observations: list[dict]) -> None:
        if not observations:
            self.list_resources()
            return
        with self._locked():
            resources = self._read()
            if resources is None:
                resources = self._read_legacy() or []
            by_key = {resource_key(resource): resource for resource in resources}
            by_key.update((resource_key(resource), resource) for resource in observations)
            self._write(list(by_key.values()))
