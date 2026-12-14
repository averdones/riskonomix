"""Local run catalogue. Scientific results remain portable files."""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ACTIVE = ("running", "cancelling")
DATABASE_FORMAT = 2
# Data left by other app versions moves here, untouched, so the app can start.
ARCHIVE = "previous-versions"
KEEP = {ARCHIVE, ".app.lock"}

log = logging.getLogger("riskonomix")


def now() -> str:
    return datetime.now(UTC).isoformat()


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "runs").mkdir(exist_ok=True)
        (self.root / "inputs").mkdir(exist_ok=True)
        self.path = self.root / "app.sqlite3"
        self.archived: Path | None = None
        if self.path.exists():
            with self.connect() as db:
                schema = db.execute("PRAGMA user_version").fetchone()[0]
            if schema not in (0, DATABASE_FORMAT):
                self.archived = self._archive(schema)
                (self.root / "runs").mkdir(exist_ok=True)
                (self.root / "inputs").mkdir(exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    config TEXT NOT NULL, progress TEXT NOT NULL DEFAULT '{}',
                    bundle TEXT, error TEXT, parent_id TEXT, pid INTEGER,
                    bytes INTEGER NOT NULL DEFAULT 0
                );
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_run ON runs((1))
                    WHERE status IN ('running', 'cancelling');
                CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, config TEXT NOT NULL, updated_at TEXT NOT NULL);
                PRAGMA user_version=2;
            """)

    def _archive(self, schema: int) -> Path:
        """Move data written by another app version aside, without changing it."""
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        target = self.root / ARCHIVE / f"{stamp}-database-format-{schema}"
        target.mkdir(parents=True)
        for item in sorted(self.root.iterdir()):
            if item.name not in KEEP:
                item.rename(target / item.name)
        log.warning(
            "Data from another Riskonomix version (database format %s) was moved "
            "to %s. This version starts with an empty run list; earlier runs "
            "cannot be opened here.",
            schema,
            target,
        )
        return target

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def decode(row) -> dict[str, Any]:
        value = dict(row)
        value["config"] = json.loads(value["config"])
        value["progress"] = json.loads(value["progress"])
        return value

    def get(self, identifier: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise KeyError("Run not found")
        return self.decode(row)

    def list_runs(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [
                self.decode(row)
                for row in db.execute("SELECT * FROM runs ORDER BY created_at DESC")
            ]

    def create(
        self,
        identifier: str,
        config: dict,
        kind: str = "simulation",
        parent_id: str | None = None,
    ):
        try:
            with self.connect() as db:
                db.execute(
                    "INSERT INTO runs(id, kind, status, created_at, updated_at, config, parent_id) VALUES (?, ?, 'running', ?, ?, ?, ?)",
                    (
                        identifier,
                        kind,
                        now(),
                        now(),
                        json.dumps(config, allow_nan=False),
                        parent_id,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise RuntimeError(
                "Another job is running. Wait for it to finish or cancel it first."
            ) from exc

    def update(self, identifier: str, **values):
        allowed = {"status", "progress", "bundle", "error", "pid", "bytes"}
        if not values.keys() <= allowed:
            raise ValueError("Unknown run metadata field")
        if "progress" in values:
            values["progress"] = json.dumps(values["progress"], allow_nan=False)
        values["updated_at"] = now()
        with self.connect() as db:
            db.execute(
                "UPDATE runs SET "
                + ", ".join(f"{k}=?" for k in values)
                + " WHERE id=?",
                (*values.values(), identifier),
            )

    def finish(self, identifier: str, status: str, **values):
        # Container shutdown may already have recorded an interruption.
        if self.get(identifier)["status"] in ACTIVE:
            self.update(identifier, status=status, **values)

    def save_draft(self, config: dict):
        with self.connect() as db:
            db.execute(
                "INSERT INTO drafts VALUES ('current', ?, ?) ON CONFLICT(id) DO UPDATE SET config=excluded.config, updated_at=excluded.updated_at",
                (json.dumps(config, allow_nan=False), now()),
            )

    def draft(self) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT config FROM drafts WHERE id='current'").fetchone()
        return json.loads(row[0]) if row else None


def directory_bytes(path: Path) -> int:
    total = 0
    for item in path.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except FileNotFoundError:
            # SQLite sidecars and atomic writes can disappear during a scan.
            continue
    return total
