"""새 웹의 저장(SQLite 파일 하나)."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
from pathlib import Path

from .common import ROOT, config, now

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS session(sid_hash TEXT PRIMARY KEY, alias TEXT, key_hash TEXT, started REAL, expires REAL,
  csrf TEXT);
CREATE TABLE IF NOT EXISTS dbinfo(db TEXT PRIMARY KEY, title TEXT, license TEXT, rights_default TEXT, rights TEXT,
  level_default TEXT, by TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS source(key TEXT PRIMARY KEY, db TEXT, title TEXT, url TEXT, level TEXT, period TEXT,
  record TEXT, aks INTEGER DEFAULT 1, extra TEXT);
CREATE INDEX IF NOT EXISTS source_db ON source(db);
CREATE TABLE IF NOT EXISTS passage(id TEXT PRIMARY KEY, record TEXT, article TEXT, section TEXT, page TEXT, ord INTEGER,
  text TEXT);
CREATE INDEX IF NOT EXISTS passage_rec ON passage(record, ord);
CREATE INDEX IF NOT EXISTS passage_art ON passage(article, ord);
CREATE TABLE IF NOT EXISTS mention(id INTEGER PRIMARY KEY, passage TEXT, start INTEGER, end INTEGER, text TEXT, cls TEXT,
  node TEXT, origin TEXT);
CREATE INDEX IF NOT EXISTS mention_p ON mention(passage);
CREATE INDEX IF NOT EXISTS mention_n ON mention(node);
CREATE TABLE IF NOT EXISTS node(id TEXT PRIMARY KEY, key TEXT UNIQUE, cls TEXT, sub TEXT, name TEXT, hanja TEXT, alt TEXT,
  period TEXT, orig_date TEXT, dict TEXT, state TEXT, replaced_by TEXT, note TEXT, by TEXT, batch TEXT,
  touched INTEGER DEFAULT 0, draft TEXT, extra TEXT);
CREATE TABLE IF NOT EXISTS stmt(id INTEGER PRIMARY KEY, key TEXT UNIQUE, s TEXT, rel TEXT, o TEXT, layer TEXT, aspect TEXT,
  period TEXT, orig_date TEXT, state TEXT, judge TEXT, broader TEXT, note TEXT, owner TEXT, draft TEXT, by TEXT,
  batch TEXT, touched INTEGER DEFAULT 0, extra TEXT);
CREATE INDEX IF NOT EXISTS stmt_s ON stmt(s);
CREATE INDEX IF NOT EXISTS stmt_o ON stmt(o);
CREATE INDEX IF NOT EXISTS stmt_owner ON stmt(owner);
CREATE TABLE IF NOT EXISTS stmt_ev(stmt INTEGER, src TEXT, passage TEXT DEFAULT '', quote TEXT DEFAULT '',
  kind TEXT DEFAULT '근거', PRIMARY KEY(stmt, src, passage, kind));
CREATE TABLE IF NOT EXISTS exemplar(id TEXT PRIMARY KEY, node TEXT, event TEXT, ritual TEXT, title TEXT, genre TEXT,
  period TEXT, orig_date TEXT, sources TEXT, approval TEXT, by TEXT, batch TEXT, touched INTEGER DEFAULT 0, extra TEXT);
CREATE TABLE IF NOT EXISTS scene(id TEXT PRIMARY KEY, code TEXT, title TEXT, work TEXT, exemplar TEXT, desc_source TEXT,
  summary TEXT, texts TEXT, period TEXT, approval TEXT, missing TEXT, missing_state TEXT, by TEXT, batch TEXT,
  touched INTEGER DEFAULT 0, draft TEXT, extra TEXT);
CREATE TABLE IF NOT EXISTS cell(scene TEXT, cell TEXT, state TEXT, why TEXT, searched TEXT, draft TEXT, by TEXT,
  touched INTEGER DEFAULT 0, PRIMARY KEY(scene, cell));
CREATE TABLE IF NOT EXISTS doubt(id INTEGER PRIMARY KEY, key TEXT UNIQUE, target TEXT, text TEXT, by TEXT, at TEXT,
  state TEXT DEFAULT '열림', answer TEXT, answered_by TEXT, batch TEXT);
CREATE INDEX IF NOT EXISTS doubt_t ON doubt(target);
CREATE TABLE IF NOT EXISTS decision(id INTEGER PRIMARY KEY, at TEXT, by TEXT, row TEXT, target TEXT, what TEXT,
  before TEXT, after TEXT, basis TEXT, memo TEXT, batch TEXT);
CREATE INDEX IF NOT EXISTS decision_t ON decision(target);
CREATE TABLE IF NOT EXISTS batch(id TEXT PRIMARY KEY, at TEXT, by TEXT, file TEXT, sha TEXT, counts TEXT);
CREATE TABLE IF NOT EXISTS claim(scene TEXT PRIMARY KEY, by TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS seen(target TEXT, by TEXT, at TEXT, PRIMARY KEY(target, by));
CREATE TABLE IF NOT EXISTS archive(id INTEGER PRIMARY KEY, what TEXT, name TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS trans(passage TEXT PRIMARY KEY, kind TEXT, punct TEXT, text TEXT, notes TEXT, doubts TEXT,
  edge TEXT, model TEXT, ctx TEXT, made TEXT, by TEXT, src TEXT);
CREATE TABLE IF NOT EXISTS clash(id INTEGER PRIMARY KEY, a INTEGER, b INTEGER, kind TEXT, state TEXT DEFAULT '열림', memo TEXT,
  by TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY, at TEXT, by TEXT, page TEXT, text TEXT, state TEXT DEFAULT '열림');
CREATE TABLE IF NOT EXISTS hint(target TEXT, row TEXT, kind TEXT NOT NULL DEFAULT '답', answer TEXT, why TEXT, evidence TEXT,
  by TEXT, batch TEXT, PRIMARY KEY(target, row, kind));
CREATE TABLE IF NOT EXISTS paper(id TEXT PRIMARY KEY, author TEXT, year TEXT, title TEXT, venue TEXT, pages TEXT, url TEXT,
  gist TEXT, extra TEXT, by TEXT, batch TEXT);
CREATE TABLE IF NOT EXISTS second(id INTEGER PRIMARY KEY, target TEXT, value TEXT, fix TEXT, why TEXT, by TEXT, at TEXT,
  digest TEXT, extra TEXT);
CREATE INDEX IF NOT EXISTS second_t ON second(target, id);
"""
SECOND_ROW = "2차"

HINT_COLS = ("target", "row", "answer", "why", "evidence", "by", "batch")

VERSION = 1

NODE_STATES = ("초안", "정식", "제안", "합쳐짐", "버림")
STMT_STATES = ("초안", "확인", "거부")
APPROVAL = ("승인 대기", "승인", "거부")


def db_path() -> Path:
    v = os.environ.get("TRIC_DB")
    if v:
        return Path(v)
    p = (config().get("site") or {}).get("db") or "var/tric.db"
    p = Path(p)
    return p if p.is_absolute() else ROOT / p


def dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False, sort_keys=True)


def loads(s, default=None):
    if s in (None, ""):
        return default
    try:
        return json.loads(s)
    except ValueError:
        return default


class Store:

    _wlock = threading.Lock()

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path else db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self._wlock:
            self.conn().executescript(SCHEMA_SQL)
        self._migrate_hint()
        with self.tx() as c:
            c.execute("INSERT OR IGNORE INTO meta(k, v) VALUES('version', ?)", (str(VERSION),))

    def _migrate_hint(self) -> int:
        def cols(c) -> list[str]:
            return [r[1] for r in c.execute("PRAGMA table_info(hint)").fetchall()]

        if "kind" in cols(self.conn()):
            return 0
        with self.tx(bump=False) as c:
            have = cols(c)
            if "kind" in have:
                return 0
            c.execute("DROP TABLE IF EXISTS hint_d0095")
            c.execute("CREATE TABLE hint_d0095(target TEXT, row TEXT, kind TEXT NOT NULL DEFAULT '답', answer TEXT, why TEXT, "
                      "evidence TEXT, by TEXT, batch TEXT, PRIMARY KEY(target, row, kind))")
            keep = [k for k in HINT_COLS if k in have]
            c.execute(f"INSERT INTO hint_d0095({', '.join(keep)}, kind) SELECT {', '.join(keep)}, '답' FROM hint")
            n = c.execute("SELECT COUNT(*) FROM hint_d0095").fetchone()[0]
            c.execute("DROP TABLE hint")
            c.execute("ALTER TABLE hint_d0095 RENAME TO hint")
        return n

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=OFF")
            self._local.c = c
        return c

    @contextlib.contextmanager
    def tx(self, bump: bool = True):
        if getattr(self._local, "inside", False):
            c = self.conn()
            c.execute("SAVEPOINT inner_tx")
            try:
                yield c
            except BaseException:
                c.execute("ROLLBACK TO inner_tx")
                c.execute("RELEASE inner_tx")
                raise
            c.execute("RELEASE inner_tx")
            return
        with self._wlock:
            c = self.conn()
            c.execute("BEGIN IMMEDIATE")
            self._local.base = c.total_changes
            try:
                yield c
                if bump:
                    c.execute("INSERT INTO meta(k, v) VALUES('rev', '1') "
                              "ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + 1")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
            finally:
                self._local.base = None

    def dirty(self) -> bool:
        base = getattr(self._local, "base", None)
        return base is not None and self.conn().total_changes != base

    @contextlib.contextmanager
    def atomic(self):
        was = getattr(self._local, "inside", False)
        with self.tx() as c:
            self._local.inside = True
            try:
                yield c
            finally:
                self._local.inside = was


    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.conn().execute(sql, args).fetchall()

    def one(self, sql: str, *args):
        return self.conn().execute(sql, args).fetchone()

    def val(self, sql: str, *args, default=None):
        r = self.one(sql, *args)
        return default if r is None else r[0]

    def rev(self) -> int:
        return int(self.val("SELECT v FROM meta WHERE k = 'rev'", default=0) or 0)

    def meta(self, k: str, default: str = "") -> str:
        return self.val("SELECT v FROM meta WHERE k = ?", k, default=default) or default


    @staticmethod
    def log(c: sqlite3.Connection, by: str, row: str, target: str, what: str, before=None, after=None,
            basis: str = "", memo: str = "", batch: str = "") -> int:
        cur = c.execute("INSERT INTO decision(at, by, row, target, what, before, after, basis, memo, batch) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (now(), by, row, target, what, None if before is None else dumps(before),
                         None if after is None else dumps(after), basis or "", memo or "", batch or ""))
        return cur.lastrowid

    @staticmethod
    def new_id(c: sqlite3.Connection, tab: str) -> int:
        if tab not in ("stmt", "doubt"):
            raise ValueError(tab)
        n = c.execute(f"SELECT MAX(id) FROM {tab}").fetchone()[0] or 0
        last = c.execute("SELECT v FROM meta WHERE k = ?", (f"last_{tab}",)).fetchone()
        n = max(n, int(last[0]) if last and str(last[0]).isdigit() else 0)
        k = len(tab) + 2
        for t in ("decision", "second", "hint", "seen") + (("doubt",) if tab == "stmt" else ()):
            n = max(n, c.execute(f"SELECT MAX(CAST(SUBSTR(target, {k}) AS INTEGER)) FROM {t} WHERE target LIKE '{tab}:%'").fetchone()[0] or 0)
        if tab == "stmt":
            n = max(n, c.execute("SELECT MAX(MAX(a), COALESCE(MAX(b), 0)) FROM clash").fetchone()[0] or 0,
                    c.execute("SELECT MAX(stmt) FROM stmt_ev").fetchone()[0] or 0)
        c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (f"last_{tab}", str(n + 1)))
        return n + 1

    def set_meta(self, k: str, v: str) -> None:
        with self.tx() as c:
            c.execute("INSERT OR REPLACE INTO meta(k, v) VALUES(?, ?)", (k, v))


_STORE: Store | None = None
_SLOCK = threading.Lock()


def get() -> Store:
    global _STORE
    with _SLOCK:
        if _STORE is None or _STORE.path != db_path():
            _STORE = Store()
        return _STORE


def is_human(r) -> bool:
    by = r["by"] or ""
    return bool(by) and not (r["batch"] or "") and not by.startswith("에이전트") and by != "기계"


def is_second(r) -> bool:
    return (r["row"] or "") == SECOND_ROW


def row_dict(r) -> dict:
    return {k: r[k] for k in r.keys()} if r is not None else {}
