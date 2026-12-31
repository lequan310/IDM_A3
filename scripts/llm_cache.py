"""Saves LLM replies, so versions that send the same prompt get the same reply."""

import hashlib
import pickle
import sqlite3
import threading
from pathlib import Path

from langchain_core.caches import BaseCache


class ReplyCache(BaseCache):
    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS replies (key TEXT PRIMARY KEY, reply BLOB)")

    def lookup(self, prompt: str, llm_string: str):
        with self._lock:
            row = self._db.execute("SELECT reply FROM replies WHERE key = ?", (_key(prompt, llm_string),)).fetchone()
        return pickle.loads(row[0]) if row else None

    def update(self, prompt: str, llm_string: str, return_val):
        with self._lock, self._db:
            self._db.execute("INSERT OR IGNORE INTO replies VALUES (?, ?)",
                             (_key(prompt, llm_string), pickle.dumps(return_val)))

    def clear(self, **kwargs):
        with self._lock, self._db:
            self._db.execute("DELETE FROM replies")


def _key(prompt: str, llm_string: str) -> str:
    return hashlib.sha256(f"{llm_string}\n{prompt}".encode()).hexdigest()
