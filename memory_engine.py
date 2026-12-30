"""Persistent Local Memory Engine (SQLite + FTS5) for Axon AI Studio."""

from contextlib import contextmanager
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

LAB_ROOT = Path(__file__).resolve().parent
DEFAULT_DB_PATH = LAB_ROOT / "axon_memory.db"


class MemoryStore:
    """Zero-dependency local SQLite memory store with full-text search."""

    def __init__(self, db_path: Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT NOT NULL,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'general',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                        key, content, category, content='memories', content_rowid='id'
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                        INSERT INTO memories_fts(rowid, key, content, category)
                        VALUES (new.id, new.key, new.content, new.category);
                    END
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                        INSERT INTO memories_fts(memories_fts, rowid, key, content, category)
                        VALUES('delete', old.id, old.key, old.content, old.category);
                    END
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                        INSERT INTO memories_fts(memories_fts, rowid, key, content, category)
                        VALUES('delete', old.id, old.key, old.content, old.category);
                        INSERT INTO memories_fts(rowid, key, content, category)
                        VALUES (new.id, new.key, new.content, new.category);
                    END
                    """
                )
            except sqlite3.OperationalError:
                pass
            conn.commit()

    def remember(self, key: str, content: str, category: str = "general") -> Dict[str, Any]:
        clean_key = (key or "").strip()[:120]
        clean_content = (content or "").strip()[:4000]
        clean_cat = (category or "general").strip()[:40].lower() or "general"
        if not clean_key or not clean_content:
            return {"error": "Both key and content are required."}
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM memories WHERE lower(key) = lower(?) LIMIT 1",
                (clean_key,),
            ).fetchone()
            if existing:
                mem_id = int(existing["id"])
                conn.execute(
                    "UPDATE memories SET key=?, content=?, category=?, updated_at=? WHERE id=?",
                    (clean_key, clean_content, clean_cat, now, mem_id),
                )
                action = "updated"
            else:
                cur = conn.execute(
                    "INSERT INTO memories (key, content, category, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (clean_key, clean_content, clean_cat, now, now),
                )
                mem_id = int(cur.lastrowid)
                action = "saved"
            conn.commit()
        return {"status": action, "id": mem_id, "key": clean_key, "category": clean_cat, "content": clean_content}

    def list_all(self, limit: int = 50, category: Optional[str] = None) -> List[Dict[str, Any]]:
        limit = max(1, min(200, int(limit)))
        with self._connect() as conn:
            if category:
                rows = conn.execute(
                    "SELECT id, key, content, category, created_at, updated_at FROM memories "
                    "WHERE lower(category) = lower(?) ORDER BY updated_at DESC LIMIT ?",
                    (category.strip(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, key, content, category, created_at, updated_at FROM memories "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def recall(self, query: str = "", limit: int = 8) -> List[Dict[str, Any]]:
        limit = max(1, min(30, int(limit)))
        q = (query or "").strip()
        if not q:
            return self.list_all(limit=limit)
        tokens = [t for t in q.replace('"', " ").replace("'", " ").split() if len(t) >= 2]
        with self._connect() as conn:
            if tokens:
                fts_q = " OR ".join(f'"{tok}"*' for tok in tokens[:8])
                try:
                    rows = conn.execute(
                        """
                        SELECT m.id, m.key, m.content, m.category, m.created_at, m.updated_at
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.rowid
                        WHERE memories_fts MATCH ?
                        ORDER BY rank, m.updated_at DESC
                        LIMIT ?
                        """,
                        (fts_q, limit),
                    ).fetchall()
                    if rows:
                        return [dict(r) for r in rows]
                except sqlite3.OperationalError:
                    pass
            like_q = f"%{q}%"
            rows = conn.execute(
                "SELECT id, key, content, category, created_at, updated_at FROM memories "
                "WHERE key LIKE ? OR content LIKE ? OR category LIKE ? "
                "ORDER BY updated_at DESC LIMIT ?",
                (like_q, like_q, like_q, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def forget(self, memory_id: int) -> Dict[str, Any]:
        try:
            mid = int(memory_id)
        except (TypeError, ValueError):
            return {"error": f"Invalid memory_id: {memory_id}"}
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (mid,))
            conn.commit()
            if cur.rowcount == 0:
                return {"error": f"Memory {mid} not found."}
        return {"status": "deleted", "id": mid}

    def format_prompt_context(self, query: str = "", limit: int = 6) -> str:
        items = self.recall(query=query, limit=limit)
        if not items:
            return ""
        lines = ["Persistent User Memory (auto-loaded from local SQLite):"]
        for m in items:
            lines.append(f"- [{m['category']}] {m['key']}: {m['content']}")
        return "\n".join(lines)


MEMORY = MemoryStore()
