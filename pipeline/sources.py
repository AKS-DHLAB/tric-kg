"""근거목록: 근거로 쓴 자료마다 한 줄."""
from __future__ import annotations

import hashlib
import re
import threading
import time
import urllib.parse
from pathlib import Path

from . import edtf
from .common import ROOT, append_jsonl, now, read_jsonl, var_dir

COLS = ["키", "이름", "DB", "AKS", "주소", "이용_조건", "자료_종류", "기록물", "시기", "사료_키", "쓰인_진술", "메모"]
LEVELS = ("원자료", "2차 자료")
SCOPE = "종류_덧붙임"
SCOPES = ()
RIGHTS = ("수집", "링크만", "제외")
EDITABLE = ("이용_조건", "자료_종류", "기록물", "시기", "메모")

AKS_HOSTS = ("aks.ac.kr", "grandculture.net", "okpedia.kr")
DB_NAMES = {
    "민백": "한국민족문화대백과사전", "실록사전": "조선왕조실록사전", "인문위키": "디지털 인문학 위키(dh.aks.ac.kr)",
    "장서각": "디지털장서각", "장서각센터": "장서각한국학자료센터", "KDP": "한국학자료통합플랫폼",
    "자료포털": "한국학자료포털", "고문서": "한국고문서자료관", "향토": "한국향토문화전자대전", "한민족": "세계한민족문화대전",
    "성과포털": "한국학진흥사업 성과포털", "AKS": "한국학중앙연구원(그 밖의 사이트)",
    "실록": "조선왕조실록(국사편찬위원회)", "밖": "AKS 밖", "입력": "올린 입력", "사료": "사료 기준의 사료", "노드": "노드",
}
AKS_DBS = {"민백", "실록사전", "인문위키", "장서각", "장서각센터", "KDP", "자료포털", "고문서", "향토", "한민족", "성과포털", "AKS"}


def _host(u: urllib.parse.SplitResult) -> str:
    return (u.hostname or "").lower().rstrip(".")


def is_aks_host(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in AKS_HOSTS)


def _q(u: urllib.parse.SplitResult, *names: str) -> str:
    qs = urllib.parse.parse_qs(u.query, keep_blank_values=False)
    for n in names:
        for k, v in qs.items():
            if k.lower() == n.lower() and v and v[0].strip():
                return v[0].strip()
    return ""


def _sha8(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:8]


def _jsg_id(x: str) -> str:
    x = urllib.parse.unquote(x).strip()
    return x if x.startswith("JSG_") else ("JSG_" + x if re.match(r"^[A-Z]\d?-", x) else x)


_SILLOK_IDS: dict[str, str] | None = None


def sillok_id(title: str) -> str:
    global _SILLOK_IDS
    if _SILLOK_IDS is None:
        _SILLOK_IDS = {}
        f = ROOT / "dumps" / "sillokwiki" / "pages.jsonl"
        if f.is_file():
            for r in read_jsonl(f):
                if r.get("title") and re.fullmatch(r"\d{8}", str(r.get("contents_id") or "")):
                    _SILLOK_IDS.setdefault(r["title"], r["contents_id"])
    return _SILLOK_IDS.get(title, "")


def key_of_url(url: str) -> str | None:
    url = (url or "").strip()
    if not re.match(r"^https?://", url):
        return None
    u = urllib.parse.urlsplit(url)
    h = _host(u)
    path = urllib.parse.unquote(u.path)
    if h.endswith("encykorea.aks.ac.kr"):
        m = re.search(r"/Article/(E\d+)", path)
        if m:
            return f"민백:{m.group(1)}"
    if h == "dh.aks.ac.kr":
        m = re.match(r"^/sillokwiki/index\.php/(.+)$", path)
        t = m.group(1) if m else (_q(u, "title") if path.startswith("/sillokwiki/") else "")
        if t:
            t = t.replace('_', ' ')
            return f"실록사전:{sillok_id(t) or t}"
        m = re.match(r"^/(?:(\w+)/)?wiki/index\.php/(.+)$", path)
        if m:
            return f"인문위키:{(m.group(1) + '/') if m.group(1) else ''}{m.group(2).replace('_', ' ')}"
    if h == "encysillok.aks.ac.kr":
        x = _q(u, "Contents_id", "contents_id")
        if x:
            return f"실록사전:{x}"
    if h == "jsg.aks.ac.kr":
        d = _q(u, "dataId")
        if d:
            return f"장서각:{_jsg_id(d)}"
    if h == "royal.aks.ac.kr":
        x = _q(u, "idx") or _q(u, "book") or _q(u, "item") or _q(u, "did")
        if x:
            return f"장서각센터:{x}"
    if h == "kdp.aks.ac.kr":
        x = _q(u, "id", "pid", "dataId")
        if x:
            return f"KDP:{x}"
    if h == "kostma.aks.ac.kr":
        x = _q(u, "dataUCI", "uci", "dataId")
        if x:
            return f"자료포털:{x}"
    if h == "archive.aks.ac.kr":
        x = _q(u, "dataId", "uci")
        if x:
            return f"고문서:{x}"
    if h.endswith("grandculture.net"):
        m = re.search(r"/(GC\d+)", path)
        if m:
            return f"향토:{m.group(1)}"
    if h.endswith("okpedia.kr"):
        m = re.search(r"/(?:Contents/ContentsView|toc)/?.*?(\d{4,})", path + "?" + u.query)
        if m:
            return f"한민족:{m.group(1)}"
    if h == "waks.aks.ac.kr":
        x = _q(u, "dataID", "itemId", "rshID")
        if x:
            return f"성과포털:{x}"
    if h == "sillok.history.go.kr":
        m = re.search(r"/id/(\w+)", path)
        if m:
            return f"실록:{m.group(1)}"
    if is_aks_host(h):
        return f"AKS:{h}:{_sha8(url)}"
    return f"밖:{h}:{_sha8(url)}"


def db_of(key: str) -> str:
    return (key or "").split(":", 1)[0]


def is_aks_key(key: str) -> bool:
    return db_of(key) in AKS_DBS


def default_level(key: str, title: str = "") -> str:
    return ""


def scope_of(level: str, extra: dict | None) -> str:
    return ""


class Edits:

    _lock = threading.Lock()

    def __init__(self, file: Path | str | None = None, clock=time.time):
        self.file = Path(file) if file else var_dir() / "sources" / "events.jsonl"
        self.clock = clock

    def events(self) -> list[dict]:
        return [e for e in read_jsonl(self.file) if isinstance(e, dict) and e.get("key") and e.get("field") in EDITABLE]

    def current(self) -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for e in self.events():
            out.setdefault(e["key"], {})[e["field"]] = e.get("value") or ""
        return out

    def set(self, by: str, key: str, field: str, value: str) -> dict:
        if field not in EDITABLE:
            raise ValueError(f"고칠 수 없는 칸입니다: {field}")
        value = " ".join(str(value or "").split())[:500]
        if field == "자료_종류" and value and value not in LEVELS:
            raise ValueError(f"자료_종류는 {' · '.join(LEVELS)} 가운데 하나입니다")
        if field == "이용_조건" and value and value not in RIGHTS:
            raise ValueError(f"이용_조건은 {' · '.join(RIGHTS)} 가운데 하나입니다")
        if field == "시기":
            value = edtf.normalize(value)
            if value and not edtf.valid(value):
                raise ValueError("시기는 EDTF 꼴로 적습니다(1866 · 1866-05-05 · 1721/1724 · 1866? · [1636,1637] · 18XX)")
        with self._lock:
            n = len(read_jsonl(self.file)) + 1
            row = {"n": n, "t": now(), "by": by, "key": key, "field": field, "value": value}
            append_jsonl(self.file, row)
        return row


class Catalog:

    def __init__(self, edits: dict[str, dict[str, str]] | None = None, node_url: dict[str, str] | None = None,
                 input_url: dict[str, str] | None = None):
        self.entries: dict[str, dict] = {}
        self.edits = edits if edits is not None else Edits().current()
        self.node_url = node_url or {}
        self.input_url = input_url or {}
        self.used: dict[str, int] = {}

    def _entry(self, key: str) -> dict:
        e = self.entries.get(key)
        if e is None:
            e = {c: "" for c in COLS}
            e["키"], e["DB"] = key, DB_NAMES.get(db_of(key), db_of(key))
            e["AKS"] = "예" if is_aks_key(key) else "아니오"
            e["_given"] = {}
            self.entries[key] = e
        return e

    def add_url(self, url: str, title: str = "", given: dict | None = None, sakey: str = "") -> str | None:
        key = key_of_url(url)
        if not key:
            return None
        e = self._entry(key)
        e["주소"] = e["주소"] or url.strip()
        if title and not e["이름"]:
            e["이름"] = " ".join(title.split())[:200]
        self._give(e, given)
        if sakey:
            self._sakey(e, sakey)
        return key

    def add_ref(self, key: str, title: str = "", url: str = "", given: dict | None = None, sakey: str = "") -> str:
        e = self._entry(key)
        if url and not e["주소"]:
            e["주소"] = url
        if title and not e["이름"]:
            e["이름"] = " ".join(title.split())[:200]
        self._give(e, given)
        if sakey:
            self._sakey(e, sakey)
        return key

    @staticmethod
    def _give(e: dict, given: dict | None) -> None:
        for k, v in (given or {}).items():
            if k in EDITABLE and v and not e["_given"].get(k):
                e["_given"][k] = v

    @staticmethod
    def _sakey(e: dict, sakey: str) -> None:
        cur = [x for x in e["사료_키"].split(";") if x]
        if sakey not in cur:
            cur.append(sakey)
        e["사료_키"] = ";".join(cur)

    def token(self, tok: str, title: str = "") -> str | None:
        tok = (tok or "").strip()
        if not tok:
            return None
        if re.match(r"^https?://", tok):
            return self.add_url(tok, title)
        if ":" in tok and db_of(tok) in DB_NAMES:
            return self.add_ref(tok, title)
        if re.match(r"^[A-Z]\d?-\d{2,4}$", tok):
            u = self.input_url.get(tok, "")
            return self.add_url(u, title) if u and key_of_url(u) else self.add_ref(f"입력:{tok}", title)
        if re.match(r"^[A-Z]{1,2}\d{2,}", tok):
            u = self.node_url.get(tok, "")
            return self.add_url(u, title) if u else self.add_ref(f"노드:{tok}", title)
        return self.add_ref(f"밖:글:{_sha8(tok)}", tok[:200])

    def split(self, cell: str) -> tuple[str, str]:
        aks, ref = [], []
        for tok in (cell or "").split(";"):
            k = self.token(tok)
            if not k:
                continue
            (aks if is_aks_key(k) else ref).append(k)
        return ";".join(dict.fromkeys(aks)), ";".join(dict.fromkeys(ref))

    def count(self, cell: str) -> None:
        for k in filter(None, (cell or "").split(";")):
            self.used[k] = self.used.get(k, 0) + 1

    def value(self, key: str, field: str) -> str:
        e = self.entries.get(key) or {}
        ed = self.edits.get(key) or {}
        if field in ed:
            return ed[field]
        g = (e.get("_given") or {}).get(field)
        if g:
            return g
        if field == "자료_종류":
            return default_level(key, e.get("이름", ""))
        return e.get(field, "") if field in COLS else ""

    def info(self, key: str) -> dict:
        return {"자료_종류": self.value(key, "자료_종류"), "시기": edtf.normalize(self.value(key, "시기")),
                "AKS": is_aks_key(key)}

    def rows(self) -> list[dict]:
        out = []
        for key in sorted(self.entries):
            e = self.entries[key]
            r = {c: e.get(c, "") for c in COLS}
            for f in EDITABLE:
                r[f] = self.value(key, f)
            r["시기"] = edtf.normalize(r["시기"])
            r["쓰인_진술"] = str(self.used.get(key, 0))
            out.append(r)
        return out
