"""접근 키와 세션."""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from pipeline.common import KST, ROOT

SESSION_SECONDS = 3 * 3600
FAIL_DELAY = 1.0
MAX_KEY_LEN = 200
ALIAS_RE = re.compile(r"[\w.-]{1,40}")
KEY_RE = re.compile(r"tric_[A-Za-z0-9_-]{43}")


def var_dir() -> Path:
    v = os.environ.get("TRIC_VAR")
    return Path(v) if v else ROOT / "var"


def keys_file(var: Path | None = None) -> Path:
    return Path(var or var_dir()) / "auth" / "keys.json"


def new_key() -> str:
    return "tric_" + secrets.token_urlsafe(32)


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def iso(t: float) -> str:
    return dt.datetime.fromtimestamp(t, KST).isoformat(timespec="seconds")


def check_alias(alias: str) -> str:
    alias = (alias or "").strip()
    if not ALIAS_RE.fullmatch(alias) or alias.startswith("-"):
        raise ValueError("별칭은 빈칸 없이 40자까지(한글 · 영문 · 숫자 · _ . -), '-'로 시작하지 않는다")
    return alias


class AliasExists(Exception):
    pass


class KeyStore:

    def __init__(self, path: Path):
        self.path = Path(path)
        self._cache: tuple = (None, {})

    def keys(self) -> dict:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return {}
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
        if self._cache[0] != sig:
            self._cache = (sig, self._read())
        return self._cache[1]

    def _read(self) -> dict:
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except FileNotFoundError:
            return {}
        keys = d.get("keys", {}) if isinstance(d, dict) else {}
        return keys if isinstance(keys, dict) else {}

    def lookup(self, key: str) -> str | None:
        h = key_hash(key)
        found = None
        for alias, ent in self.keys().items():
            if same(h, (ent or {}).get("sha256", "")):
                found = alias
        return found

    def has(self, alias: str, h: str) -> bool:
        ent = self.keys().get(alias)
        return bool(ent) and same(h, ent.get("sha256", ""))

    def entries(self) -> list[tuple[str, str]]:
        return sorted((a, (e or {}).get("created_at", "")) for a, e in self._read().items())

    def mode_ok(self) -> bool:
        try:
            return (self.path.stat().st_mode & 0o077) == 0
        except FileNotFoundError:
            return True

    @contextlib.contextmanager
    def _locked(self):
        d = self.path.parent
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        fd = os.open(d / ".keys.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _save(self, keys: dict) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump({"version": 1, "note": "키의 sha256과 별칭만 둔다. 키 자체는 없다(tric key로 발급)",
                       "keys": keys}, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)
        os.chmod(self.path, 0o600)

    def add(self, alias: str, h: str, replace: bool = False, now: float | None = None) -> bool:
        alias = check_alias(alias)
        with self._locked():
            keys = self._read()
            existed = alias in keys
            if existed and not replace:
                raise AliasExists(alias)
            keys[alias] = {"sha256": h, "created_at": iso(time.time() if now is None else now)}
            self._save(keys)
        return existed

    def revoke(self, alias: str) -> bool:
        with self._locked():
            keys = self._read()
            if alias not in keys:
                return False
            del keys[alias]
            self._save(keys)
        return True


@dataclass
class Session:
    sid: str
    alias: str
    key_hash: str
    started: float
    expires: float
    csrf: str
    flash: tuple | None = None
    guest: bool = False


class Auth:
    def __init__(self, store: KeyStore, clock=time.time, ttl: int = SESSION_SECONDS,
                 fail_delay: float = FAIL_DELAY, sleep=time.sleep):
        self.store, self.clock, self.ttl = store, clock, ttl
        self.fail_delay, self.sleep = fail_delay, sleep
        self._sessions: dict[str, Session] = {}
        self._lock = threading.Lock()

    def login(self, key: str) -> Session | None:
        key = (key or "").strip()
        alias = self.store.lookup(key) if 0 < len(key) <= MAX_KEY_LEN else None
        if alias is None:
            self.sleep(self.fail_delay)
            return None
        now = self.clock()
        s = Session(sid=secrets.token_urlsafe(32), alias=alias, key_hash=key_hash(key), started=now,
                    expires=now + self.ttl, csrf=secrets.token_urlsafe(32))
        with self._lock:
            for sid in [k for k, v in self._sessions.items() if v.expires <= now]:
                del self._sessions[sid]
            self._sessions[s.sid] = s
        return s

    def guest(self, alias: str) -> Session:
        now = self.clock()
        s = Session(sid=secrets.token_urlsafe(32), alias=alias, key_hash="", started=now, expires=now + self.ttl,
                    csrf=secrets.token_urlsafe(32), guest=True)
        with self._lock:
            for sid in [k for k, v in self._sessions.items() if v.expires <= now]:
                del self._sessions[sid]
            self._sessions[s.sid] = s
        return s

    def get(self, sid: str) -> Session | None:
        if not sid:
            return None
        with self._lock:
            s = self._sessions.get(sid)
            if s is None:
                return None
            if self.clock() >= s.expires or (not s.guest and not self.store.has(s.alias, s.key_hash)):
                del self._sessions[sid]
                return None
            return s

    def new_csrf(self) -> None:
        with self._lock:
            for x in self._sessions.values():
                x.csrf = secrets.token_urlsafe(32)

    def logout(self, sid: str) -> None:
        with self._lock:
            self._sessions.pop(sid, None)

    def left(self, s: Session) -> int:
        return max(0, int(s.expires - self.clock()))

    def extend(self, s: Session) -> int:
        with self._lock:
            now = self.clock()
            if s.expires > now:
                s.expires = max(s.expires, now + self.ttl)
        return self.left(s)

    @staticmethod
    def csrf_ok(s: Session, token: str) -> bool:
        return bool(token) and same(s.csrf, token)


def cli_key(name: str | None, replace: bool = False, list_: bool = False, revoke: str | None = None) -> int:
    store = KeyStore(keys_file())
    if list_:
        rows = store.entries()
        if not rows:
            print(f"키가 없다({store.path})")
            return 0
        w = max(len(a) for a, _ in rows)
        print(f"{'별칭':{w}}  만든 때")
        for a, t in rows:
            print(f"{a:{w}}  {t}")
        return 0
    if revoke:
        if store.revoke(revoke.strip()):
            print(f"'{revoke.strip()}'의 키를 없앴다. 이 키로 연 세션도 다음 요청에서 끝난다.")
            return 0
        print(f"없는 별칭이다: {revoke.strip()}", file=sys.stderr)
        return 1
    if not name:
        print("받는 사람의 이름이 필요하다: uv run tric key <이름>  (목록 --list, 폐기 --revoke <이름>)", file=sys.stderr)
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("tric key: 키 발급은 터미널에서만 한다(표준 입력과 표준 출력이 모두 터미널이어야 한다). "
              "파이프 · 리다이렉트 · 에이전트에서는 돌지 않는다.", file=sys.stderr)
        return 2
    try:
        alias = check_alias(name)
    except ValueError as e:
        print(f"tric key: {e}", file=sys.stderr)
        return 2
    key = new_key()
    try:
        replaced = store.add(alias, key_hash(key), replace=replace)
    except AliasExists:
        print(f"tric key: 이미 있는 별칭이다: {alias}. 새 키로 바꾸려면 --replace(옛 키는 무효가 된다)", file=sys.stderr)
        return 1
    print(f"별칭 '{alias}'의 키를 만들었다" + ("(옛 키는 이제 쓰지 못한다)." if replaced else "."))
    print("아래 키는 지금 한 번만 보인다. 서버에는 해시만 남아 다시 볼 수 없다.\n")
    print(f"    {key}\n")
    print("받는 사람은 로그인 화면의 '접근 키' 칸에 이 키를 넣고, 브라우저가 저장할지 물으면 저장한다.")
    print("건넨 뒤에는 터미널 화면을 지운다(clear).")
    return 0
