"""Small SQLite key-value store. Survives a restart, so a repeated request_id
or a repeated approval event never acts twice."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any


class Store:
    def __init__(self, path: str | Path = "data/harness.db"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("CREATE TABLE IF NOT EXISTS kv (ns TEXT, k TEXT, v TEXT, PRIMARY KEY (ns, k))")
        self._lock = threading.Lock()

    def get(self, ns: str, k: str, default: Any = None) -> Any:
        row = self._db.execute("SELECT v FROM kv WHERE ns=? AND k=?", (ns, k)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, ns: str, k: str, v: Any) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO kv VALUES (?,?,?)", (ns, k, json.dumps(v)))

    def put_if_absent(self, ns: str, k: str, v: Any) -> bool:
        """True if we stored it; False if the key already existed."""
        with self._lock:
            cur = self._db.execute("INSERT OR IGNORE INTO kv VALUES (?,?,?)", (ns, k, json.dumps(v)))
            return cur.rowcount == 1

    def all(self, ns: str) -> dict[str, Any]:
        return {k: json.loads(v) for k, v in self._db.execute("SELECT k, v FROM kv WHERE ns=?", (ns,))}
