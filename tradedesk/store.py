"""A transaction is the publication boundary for each book or experiment."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True)


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "lab.sqlite3"
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS days(
                mode TEXT, day TEXT, digest TEXT NOT NULL, state TEXT NOT NULL,
                payload TEXT NOT NULL, PRIMARY KEY (mode, day))""")
            db.execute("""CREATE TABLE IF NOT EXISTS watches(
                mode TEXT, day TEXT, payload TEXT NOT NULL, PRIMARY KEY(mode,day))""")
            db.execute("""CREATE TABLE IF NOT EXISTS upgraded_inputs(
                mode TEXT, day TEXT, digest TEXT NOT NULL, PRIMARY KEY(mode,day))""")
            db.execute("""CREATE TABLE IF NOT EXISTS data_holds(
                mode TEXT PRIMARY KEY, reason TEXT NOT NULL, source TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS forward(
                mode TEXT, campaign TEXT, day TEXT, state TEXT NOT NULL, summary TEXT NOT NULL,
                PRIMARY KEY(mode,campaign,day))""")

    @contextmanager
    def transaction(self, write=True):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def publication(self):
        """Give only this batch access to its uncommitted rows until the brief is written."""
        with self.transaction() as db:
            yield _Draft(self, db)


class _Draft:
    def __init__(self, store, db):
        self.root, self.path, self.db = store.root, store.path, db

    @contextmanager
    def transaction(self, write=True):
        # A failed side study rolls back independently of the paper account.
        self.db.execute("SAVEPOINT component")
        try:
            yield self.db
        except BaseException:
            self.db.execute("ROLLBACK TO component")
            raise
        finally:
            self.db.execute("RELEASE component")
