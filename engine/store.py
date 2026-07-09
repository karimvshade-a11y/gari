"""GARI SQLite store (design §4.4). One .gari.db file per project."""
from __future__ import annotations
import json

from engine.retrieval import camel_tokens
import sqlite3
from pathlib import Path

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS files(
  id INTEGER PRIMARY KEY, path TEXT UNIQUE, sha1 TEXT, mtime REAL,
  loc INTEGER, language TEXT, parsed_ok INTEGER);
CREATE TABLE IF NOT EXISTS symbols(
  id INTEGER PRIMARY KEY, file_id INTEGER REFERENCES files(id),
  name TEXT, kind TEXT, start_line INTEGER, end_line INTEGER,
  exported INTEGER, signature TEXT, parent TEXT);
CREATE TABLE IF NOT EXISTS edges(
  id INTEGER PRIMARY KEY, src_file TEXT, dst_file TEXT, kind TEXT,
  via_barrel INTEGER DEFAULT 0, names_json TEXT);
CREATE TABLE IF NOT EXISTS externals(
  id INTEGER PRIMARY KEY, src_file TEXT, package TEXT);
CREATE TABLE IF NOT EXISTS unresolved(
  id INTEGER PRIMARY KEY, src_file TEXT, specifier TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS symbols_fts USING fts5(
  name, signature, tokens, content='symbols', content_rowid='id');
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src_file);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst_file);
"""


class Store:
    def __init__(self, db_path: str | Path):
        self.conn = sqlite3.connect(str(db_path))
        self.conn.executescript(SCHEMA)

    def reset(self):
        for t in ("files", "symbols", "edges", "externals", "unresolved", "symbols_fts"):
            self.conn.execute(f"DELETE FROM {t}")
        self.conn.commit()

    def add_file(self, path, sha1, mtime, loc, language, parsed_ok) -> int:
        cur = self.conn.execute(
            "INSERT OR REPLACE INTO files(path,sha1,mtime,loc,language,parsed_ok) "
            "VALUES(?,?,?,?,?,?)", (path, sha1, mtime, loc, language, int(parsed_ok)))
        return cur.lastrowid

    def add_symbols(self, file_id: int, symbols):
        for s in symbols:
            cur = self.conn.execute(
                "INSERT INTO symbols(file_id,name,kind,start_line,end_line,exported,signature,parent) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (file_id, s.name, s.kind, s.start_line, s.end_line,
                 int(s.exported), s.signature, s.parent))
            self.conn.execute(
                "INSERT INTO symbols_fts(rowid,name,signature,tokens) VALUES(?,?,?,?)",
                (cur.lastrowid, s.name, s.signature, camel_tokens(s.name)))

    def add_edge(self, src, dst, kind, via_barrel, names):
        self.conn.execute(
            "INSERT INTO edges(src_file,dst_file,kind,via_barrel,names_json) VALUES(?,?,?,?,?)",
            (src, dst, kind, int(via_barrel), json.dumps(names)))

    def add_external(self, src, package):
        self.conn.execute("INSERT INTO externals(src_file,package) VALUES(?,?)", (src, package))

    def add_unresolved(self, src, spec, reason):
        self.conn.execute("INSERT INTO unresolved(src_file,specifier,reason) VALUES(?,?,?)",
                          (src, spec, reason))

    def set_meta(self, key, value):
        self.conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)",
                          (key, json.dumps(value)))

    def commit(self):
        self.conn.commit()

    def keyword_search(self, query: str, limit: int = 20):
        return self.conn.execute(
            "SELECT s.name, s.kind, f.path, s.start_line FROM symbols_fts "
            "JOIN symbols s ON s.id = symbols_fts.rowid "
            "JOIN files f ON f.id = s.file_id "
            "WHERE symbols_fts MATCH ? LIMIT ?", (query, limit)).fetchall()
