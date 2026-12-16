import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS notes(
  relpath TEXT PRIMARY KEY, opened INTEGER NOT NULL DEFAULT 0, edited INTEGER NOT NULL DEFAULT 0,
  last_opened REAL, deleted INTEGER NOT NULL DEFAULT 0, source_path TEXT,
  link_off INTEGER NOT NULL DEFAULT 0, linked_hash TEXT, unnamed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS links(src TEXT, target TEXT, line TEXT, PRIMARY KEY(src, target));
CREATE TABLE IF NOT EXISTS tags(relpath TEXT, tag TEXT, PRIMARY KEY(relpath, tag));
CREATE TABLE IF NOT EXISTS imports(relpath TEXT PRIMARY KEY, hash TEXT);
CREATE TABLE IF NOT EXISTS queue(
  id INTEGER PRIMARY KEY, relpath TEXT, job TEXT, force INTEGER DEFAULT 0,
  attempts INTEGER DEFAULT 0, UNIQUE(relpath, job));
"""


class DB:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)

    def q(self, sql, *args):
        with self.lock:
            return self.c.execute(sql, args).fetchall()

    def get(self, rel):
        rows = self.q("SELECT * FROM notes WHERE relpath=?", rel)
        return dict(rows[0]) if rows else {}

    def set(self, rel, **kw):
        with self.lock:
            self.q("INSERT OR IGNORE INTO notes(relpath) VALUES(?)", rel)
            for k, v in kw.items():
                self.q(f"UPDATE notes SET {k}=? WHERE relpath=?", v, rel)

    def bump(self, rel, column):
        with self.lock:
            self.set(rel)
            self.q(f"UPDATE notes SET {column}={column}+1 WHERE relpath=?", rel)

    def tags(self, rel):
        return [r["tag"] for r in self.q("SELECT tag FROM tags WHERE relpath=? ORDER BY rowid", rel)]

    def set_tags(self, rel, tags):
        with self.lock:
            self.q("DELETE FROM tags WHERE relpath=?", rel)
            for tag in tags:
                self.q("INSERT OR IGNORE INTO tags VALUES(?,?)", rel, tag)

    def import_hash(self, rel):
        rows = self.q("SELECT hash FROM imports WHERE relpath=?", rel)
        return rows[0]["hash"] if rows else None

    def set_import_hash(self, rel, value):
        self.q("INSERT OR REPLACE INTO imports VALUES(?,?)", rel, value)

    def rename(self, old, new):
        with self.lock:
            self.q("DELETE FROM notes WHERE relpath=?", new)
            self.q("UPDATE notes SET relpath=? WHERE relpath=?", new, old)
            self.q("DELETE FROM tags WHERE relpath=?", new)
            self.q("UPDATE tags SET relpath=? WHERE relpath=?", new, old)
            self.q("DELETE FROM imports WHERE relpath=?", new)
            self.q("UPDATE imports SET relpath=? WHERE relpath=?", new, old)
            for col in ("src", "target"):
                self.q(f"UPDATE OR REPLACE links SET {col}=? WHERE {col}=?", new, old)
            self.q("UPDATE OR REPLACE queue SET relpath=? WHERE relpath=?", new, old)

    def enqueue(self, rel, job, force=False):
        self.q("INSERT INTO queue(relpath, job, force) VALUES(?,?,?) "
               "ON CONFLICT(relpath, job) DO UPDATE SET force=max(force, excluded.force), attempts=0",
               rel, job, int(force))
