"""받아 둔 덤프를 새 웹의 저장에 넣는다."""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from . import edtf
from .common import ROOT
from .sources import default_level, key_of_url
from .store import Store, dumps

ORIGIN = "AKS 표지"
SECONDARY = ""
NO_OPEN = "개방 표시 없음(저작권 표시만)"
DB_TITLES = {
    "장서각센터": "장서각한국학자료센터",
    "KDP": "한국학자료통합플랫폼 용어사전",
    "민백": "한국민족문화대백과사전",
    "실록사전": "조선왕조실록사전",
    "반차도": "한국학중앙연구원 장서각 소장 의궤 반차도의 직책과 복식(공공데이터포털에서 받음)",
    "자료포털": "한국학자료포털 의궤 해제",
}
LEVEL_DEFAULT = {"장서각센터": "", "KDP": SECONDARY, "민백": SECONDARY, "실록사전": SECONDARY, "반차도": SECONDARY,
                 "자료포털": SECONDARY}
DS_MINBAEK = "3059498"
DS_MINBAEK_TEXT = "15148089"
DS_BANCHA = {"wear": "15049061", "office_dict": "15049062", "office": "15049063", "dress_dict": "15049064",
             "dress": "15049065"}

RE_MARK = re.compile(r"^<(\d+[ab])>$")
RE_WS = re.compile(r"\s+")
RE_PREFIX = re.compile(r"^JSK_[A-Z]+_")


def sillok_titles(dumps_dir: Path) -> list[dict]:
    t = _jsonl(dumps_dir / "sillokwiki" / "titles.jsonl")
    if t:
        return t
    path = dumps_dir / "sillokwiki" / "pages.jsonl"
    out = []
    if not path.is_file():
        return out
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not isinstance(r, dict):
                continue
            fl = r.get("fields") if isinstance(r.get("fields"), dict) else {}
            out.append({"pageid": r.get("pageid"), "contents_id": r.get("contents_id"), "title": r.get("title"),
                        "template": r.get("template"), "ko": fl.get("한글표제"), "hanja": fl.get("한자표제"),
                        "def": (fl.get("정의") or "")[:200] if isinstance(fl.get("정의"), str) else ""})
    return out


def _jsonl(path: Path) -> list[dict]:
    out = []
    if not path.is_file():
        return out
    for line in path.read_bytes().decode("utf-8", errors="replace").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict):
            out.append(r)
    return out


def _decode(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    lines = []
    for b in raw.split(b"\n"):
        for enc in ("utf-8-sig", "cp949"):
            try:
                lines.append(b.decode(enc))
                break
            except UnicodeDecodeError:
                pass
        else:
            lines.append(b.decode("cp949", errors="replace"))
    return "\n".join(lines)


def _csv(folder: Path) -> list[list[str]]:
    files = sorted(folder.glob("*.csv")) if folder.is_dir() else []
    if not files:
        return []
    txt = _decode(files[0].read_bytes())
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(txt)) if r]


def _rows(folder: Path, id_rx: str) -> list[list[str]]:
    rx = re.compile(id_rx)
    return [r for r in _csv(folder) if rx.fullmatch(r[0])]


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _strip_blank(lines: list[str]) -> str:
    a, b = 0, len(lines)
    while a < b and not lines[a].strip():
        a += 1
    while b > a and not lines[b - 1].strip():
        b -= 1
    return "\n".join(lines[a:b])


def split_pages(text: str) -> list[tuple[str, str]]:
    out: list[tuple[str, list[str]]] = [("0", [])]
    for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        m = RE_MARK.match(line.strip())
        if m:
            out.append((m.group(1), []))
        else:
            out[-1][1].append(line)
    pages = [(p, _strip_blank(ls)) for p, ls in out]
    if not pages[0][1].strip():
        pages = pages[1:]
    return pages


def short_id(article_id: str) -> str:
    return RE_PREFIX.sub("", article_id)


def article_passages(art: dict) -> list[dict]:
    sid = short_id(art["article_id"])
    seen: Counter = Counter()
    out = []
    for i, (page, text) in enumerate(split_pages(art.get("text") or ""), 1):
        seen[page] += 1
        pid = f"{sid}:{page}" + (f"-{seen[page]}" if seen[page] > 1 else "")
        out.append({"id": pid, "record": art["record_id"], "article": art["article_id"],
                    "section": _s(art.get("title")), "page": page, "ord": i, "text": text})
    return out


def locate(passages: list[dict], entities: list[dict]) -> tuple[list[dict], list[dict]]:
    chars: list[str] = []
    where: list[tuple[int, int]] = []
    for pi, p in enumerate(passages):
        for ci, ch in enumerate(p["text"]):
            if not ch.isspace():
                chars.append(ch)
                where.append((pi, ci))
    flat = "".join(chars)
    found, lost = [], []
    cur = 0
    for e in entities:
        if not isinstance(e, dict):
            continue
        text, cls = _s(e.get("text")), _s(e.get("class"))
        key = RE_WS.sub("", text)
        if not key:
            lost.append({"text": text, "cls": cls})
            continue
        pos = flat.find(key, cur)
        if pos < 0:
            pos = flat.rfind(key, 0, cur + len(key) - 1)
        if pos < 0:
            lost.append({"text": text, "cls": cls})
            continue
        cur = max(cur, pos + len(key))
        pi, start = where[pos]
        pj, last = where[pos + len(key) - 1]
        end = last + 1 if pj == pi else len(passages[pi]["text"])
        found.append({"passage": passages[pi]["id"], "start": start, "end": end, "text": text, "cls": cls})
    return found, lost


def _src(key: str, db: str, title: str, url: str = "", level: str = "", period: str = "", record: str = "",
         extra: dict | None = None) -> tuple:
    return (key, db, title, url, level, period, record, 1, dumps(extra or {}))


def _year(date) -> str:
    d = _s(date)
    return edtf.normalize(d) if re.fullmatch(r"\d{4}", d) and d != "0000" else ""


def royal_rows(records: list[dict], articles: list[dict]) -> list[tuple]:
    rows, rec_by = [], {}
    for r in records:
        rid = _s(r.get("id"))
        if not rid:
            continue
        title = _s(r.get("title"))
        key = f"장서각센터:{rid}"
        per = _year(r.get("date"))
        rec_by[rid] = {"title": title, "period": per}
        rows.append(_src(key, "장서각센터", title, _s(r.get("url")), default_level(key, title), per, "",
                         {"type": _s(r.get("type")), "definition": _s(r.get("definition"))}))
    for a in articles:
        aid, rid = _s(a.get("article_id")), _s(a.get("record_id"))
        if not aid:
            continue
        rec = rec_by.get(rid, {})
        title = " ".join(x for x in (rec.get("title", ""), _s(a.get("title"))) if x)
        key = f"장서각센터:{aid}"
        rows.append(_src(key, "장서각센터", title, _s(a.get("url")), default_level(key, title), rec.get("period", ""),
                         f"장서각센터:{rid}" if rid else "", {"section": _s(a.get("title"))}))
    return rows


def kdp_rows(entries: list[dict]) -> tuple[list[tuple], int]:
    rows, skipped = [], 0
    for e in entries:
        eid, head = _s(e.get("id")), _s(e.get("headword"))
        if not eid or not head:
            skipped += 1
            continue
        url = _s(e.get("url"))
        url = url if url.startswith(("https://kdp.aks.ac.kr/", "http://kdp.aks.ac.kr/")) else ""
        rows.append(_src(f"KDP:{eid}", "KDP", head, url, SECONDARY, "", "", {
            "dict": _s(e.get("dict")), "path": _s(e.get("path")), "ko": _s(e.get("headword_ko")),
            "hanja": _s(e.get("headword_hanja")), "cat1": _s(e.get("cat1")), "cat2": _s(e.get("cat2")),
            "cat3": _s(e.get("cat3")), "definition": _s(e.get("definition"))[:300]}))
    return rows, skipped


def _minbaek_url(eid: str) -> str:
    return f"https://encykorea.aks.ac.kr/Article/{eid}"


def minbaek_list(folder: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in _csv(folder):
        m = re.search(r"/(E\d+)\s*$", r[2]) if len(r) >= 3 else None
        key = key_of_url(_minbaek_url(m.group(1))) if m else None
        if key:
            out[key] = {"title": r[0], "url": _minbaek_url(m.group(1)), "분야": r[1]}
    return out


def minbaek_text(folder: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in _csv(folder):
        if len(r) < 9 or not re.fullmatch(r"E\d+", r[0]):
            continue
        key = key_of_url(_minbaek_url(r[0]))
        if key and key not in out:
            out[key] = {"title": r[3], "url": _minbaek_url(r[0]), "분야": r[5], "ko": r[3], "hanja": r[4],
                        "type": r[6], "era": r[7], "def": r[8][:200]}
    return out


def minbaek_rows(dumps_dir: Path) -> tuple[list[tuple], dict, list[str]]:
    a = minbaek_list(dumps_dir / DS_MINBAEK)
    b = minbaek_text(dumps_dir / DS_MINBAEK_TEXT)
    rows = []
    for key in list(a) + [k for k in b if k not in a]:
        base, more = a.get(key) or b[key], b.get(key)
        extra = {"분야": base["분야"]}
        if more:
            extra.update({k: more[k] for k in ("ko", "hanja", "type", "era", "def")})
        rows.append(_src(key, "민백", base["title"], base["url"], SECONDARY, "", "", extra))
    counts = {DS_MINBAEK: len(a), DS_MINBAEK_TEXT: len(b), "둘 다": len(a.keys() & b.keys())}
    return rows, counts, [ds for ds, d in ((DS_MINBAEK, a), (DS_MINBAEK_TEXT, b)) if d]


def sillok_rows(pages: list[dict]) -> tuple[list[tuple], int]:
    with_id = {_s(p.get("title")) for p in pages if _s(p.get("contents_id"))}
    rows, seen, dup = [], set(), 0
    for p in pages:
        title = _s(p.get("title"))
        cid = _s(p.get("contents_id"))
        if not cid:
            if not title or title in with_id:
                dup += 1
                continue
            cid = title
        if cid in seen:
            dup += 1
            continue
        seen.add(cid)
        url = "https://dh.aks.ac.kr/sillokwiki/index.php/" + title.replace(" ", "_")
        rows.append(_src(f"실록사전:{cid}", "실록사전", title, url, SECONDARY, "", "", {
            "ko": _s(p.get("ko")), "hanja": _s(p.get("hanja")), "template": _s(p.get("template")),
            "def": _s(p.get("def"))}))
    return rows, dup


def _dict_link(r: list[str]) -> dict:
    url = r[4] if len(r) > 4 else ""
    m = re.search(r"contents_id=(\d+)", url, re.IGNORECASE)
    key = f"실록사전:{m.group(1)}" if m else (key_of_url(url) or "")
    return {"key": key, "ko": r[2] if len(r) > 2 else "", "hanja": r[3] if len(r) > 3 else "", "url": url,
            "site": r[6] if len(r) > 6 else ""}


def bancha_rows(dumps_dir: Path) -> tuple[list[tuple], list[str]]:
    used = [ds for ds in DS_BANCHA.values() if (dumps_dir / ds).is_dir()]
    offices = _rows(dumps_dir / DS_BANCHA["office"], r"S\d{3}")
    dresses = _rows(dumps_dir / DS_BANCHA["dress"], r"C\d{3}")
    if not offices and not dresses:
        return [], []
    wears: dict[str, list] = defaultdict(list)
    for r in _rows(dumps_dir / DS_BANCHA["wear"], r"S\d{3}W\d{3}"):
        if len(r) >= 5:
            wears[r[0][:4]].append({"착용": r[0][4:], "복식ID": r[3], "복식명": r[4]})
    links: dict[str, list] = defaultdict(list)
    for ds, rx in ((DS_BANCHA["office_dict"], r"S\d{3}"), (DS_BANCHA["dress_dict"], r"C\d{3}")):
        for r in _rows(dumps_dir / ds, rx):
            links[r[0]].append(_dict_link(r))
    rows = []
    for r in offices:
        sid = r[0]
        rows.append(_src(f"반차도:{sid}", "반차도", r[1] if len(r) > 1 else "", "", SECONDARY, "", "", {
            "kind": "직책", "hanja": r[2] if len(r) > 2 else "", "wears": wears.get(sid, []), "dict": links.get(sid, [])}))
    for r in dresses:
        cid = r[0]
        rows.append(_src(f"반차도:{cid}", "반차도", r[1] if len(r) > 1 else "", "", SECONDARY, "", "", {
            "kind": "복식", "hanja": r[2] if len(r) > 2 else "", "dict": links.get(cid, [])}))
    return rows, used


def _catalog(dumps_dir: Path) -> dict[str, dict]:
    f = dumps_dir / "목록.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, dict] = {}
    if isinstance(d, dict):
        for v in d.values():
            if isinstance(v, dict):
                for k, x in v.items():
                    if isinstance(x, dict) and (x.get("라이선스") or x.get("name")):
                        out[str(k)] = x
    return out


def _license(cat: dict[str, dict], ids: list[str]) -> str:
    vals = list(dict.fromkeys(_s(cat.get(i, {}).get("라이선스")) for i in ids))
    vals = [v for v in vals if v]
    return " / ".join(vals) if vals else "목록에 라이선스 없음"


def rights_of(license: str) -> str:
    return "수집" if ("제한 없음" in license or "출처표시" in license) else "링크만"


def kostma_rows(entries: list[dict]) -> tuple[list[tuple], int]:
    rows, skipped = [], 0
    for r in entries:
        uci = _s(r.get("uci"))
        m = re.search(r"\.K(\d)(\d+)$", uci)
        if not m or "장서각" not in _s(r.get("현소장처")):
            skipped += 1
            continue
        title = _s(r.get("해제_제목")) or _s(r.get("제목"))
        yr = re.search(r"\d{4}", _s(r.get("작성시기")))
        extra = {"해제": _s(r.get("해제")), "청구기호": f"K{m.group(1)}-{m.group(2)}",
                 "분류": _s(r.get("분류_내용")), "형태": " / ".join(x for x in (_s(r.get("크기")), _s(r.get("장정"))) if x)}
        rows.append(_src(f"자료포털:{uci}", "자료포털", f"{title} 해제", _s(r.get("url")), SECONDARY,
                         _year(yr.group(0)) if yr else "", f"장서각센터:JSK_WA_K{m.group(1)}{m.group(2)}", extra))
    return rows, skipped


def load(store: Store, dumps_dir: Path) -> dict:
    t0 = time.time()
    dumps_dir = Path(dumps_dir)
    cat = _catalog(dumps_dir)
    rep: dict = {"dumps": str(dumps_dir)}
    sources: dict[str, list[tuple]] = {}
    licenses: dict[str, str] = {}

    records = _jsonl(dumps_dir / "royal" / "records.jsonl")
    articles = _jsonl(dumps_dir / "royal" / "articles.jsonl")
    passages: list[tuple] = []
    mentions: list[dict] = []
    m_ok: Counter = Counter()
    m_lost: Counter = Counter()
    lost_ex: dict[str, list] = defaultdict(list)
    dup_pages = 0
    if records or articles:
        sources["장서각센터"] = royal_rows(records, articles)
        licenses["장서각센터"] = NO_OPEN
        for a in articles:
            if not _s(a.get("article_id")) or not _s(a.get("record_id")):
                continue
            ps = article_passages(a)
            dup_pages += sum(1 for p in ps if "-" in p["id"].rsplit(":", 1)[1])
            passages.extend((p["id"], p["record"], p["article"], p["section"], p["page"], p["ord"], p["text"]) for p in ps)
            ents = a.get("entities")
            found, lost = locate(ps, ents if isinstance(ents, list) else [])
            mentions.extend(found)
            for x in found:
                m_ok[x["cls"]] += 1
            for x in lost:
                m_lost[x["cls"]] += 1
                if len(lost_ex[x["cls"]]) < 5:
                    lost_ex[x["cls"]].append(f"{short_id(a['article_id'])}:{x['text'] or '(빈 글)'}")

    entries = _jsonl(dumps_dir / "kdp" / "dic_entries.jsonl")
    if entries:
        sources["KDP"], rep["KDP 건너뜀(표제어 없음)"] = kdp_rows(entries)
        licenses["KDP"] = NO_OPEN

    mb, mb_counts, mb_used = minbaek_rows(dumps_dir)
    if mb:
        sources["민백"], rep["민백 파일별 항목"] = mb, mb_counts
        licenses["민백"] = _license(cat, mb_used)

    sw = sillok_titles(dumps_dir)
    if sw:
        sources["실록사전"], rep["실록사전 겹친 쪽"] = sillok_rows(sw)
        licenses["실록사전"] = NO_OPEN

    bc, used = bancha_rows(dumps_dir)
    if bc:
        sources["반차도"] = bc
        licenses["반차도"] = _license(cat, used)

    ko = _jsonl(dumps_dir / "kostma" / "kostma_uigwe.jsonl")
    if ko:
        sources["자료포털"], rep["자료포털 건너뜀(장서각 밖)"] = kostma_rows(ko)
        licenses["자료포털"] = NO_OPEN

    with store.tx() as c:
        kept: dict[tuple, str] = {}
        if articles:
            for r in c.execute("SELECT passage, start, end, text, cls, node FROM mention "
                               "WHERE origin = ? AND node IS NOT NULL AND node != ''", (ORIGIN,)):
                kept[(r[0], r[1], r[2], r[3], r[4])] = r[5]
            c.execute("DELETE FROM mention WHERE origin = ?", (ORIGIN,))
            c.execute("DELETE FROM passage")
            c.executemany("INSERT OR REPLACE INTO passage(id, record, article, section, page, ord, text) "
                          "VALUES(?,?,?,?,?,?,?)", passages)
            c.executemany("INSERT INTO mention(passage, start, end, text, cls, node, origin) VALUES(?,?,?,?,?,?,?)",
                          [(m["passage"], m["start"], m["end"], m["text"], m["cls"],
                            kept.get((m["passage"], m["start"], m["end"], m["text"], m["cls"])), ORIGIN)
                           for m in mentions])
        for db, rows in sources.items():
            human = {r[0]: (json.loads(r[1] or "{}") or {}).get("사람")
                     for r in c.execute("SELECT key, extra FROM source WHERE db = ? AND extra LIKE '%\"사람\"%'", (db,))}
            human = {k: h for k, h in human.items() if h}
            c.execute("DELETE FROM source WHERE db = ? AND COALESCE(extra, '') NOT LIKE '%\"붙인 사람\"%' "
                      "AND COALESCE(extra, '') NOT LIKE '%\"위_자료\"%'", (db,))
            c.executemany("INSERT OR REPLACE INTO source(key, db, title, url, level, period, record, aks, extra) "
                          "VALUES(?,?,?,?,?,?,?,?,?)", rows)
            for k, h in human.items():
                r = c.execute("SELECT level, period, extra FROM source WHERE key = ?", (k,)).fetchone()
                if r is None:
                    continue
                ex = json.loads(r[2] or "{}") or {}
                ex.update({"기계": {"자료_종류": r[0] or "", "시기": r[1] or ""}, "사람": h})
                c.execute("UPDATE source SET level = ?, period = ?, extra = ? WHERE key = ?",
                          (h.get("자료_종류") or r[0], h.get("시기", r[1]), dumps(ex), k))
            if human:
                rep.setdefault("사람이 정한 자료 종류 · 시기 남김", {})[db] = len(human)
            lic = licenses.get(db, "")
            c.execute("INSERT INTO dbinfo(db, title, license, rights_default, level_default) VALUES(?,?,?,?,?) "
                      "ON CONFLICT(db) DO UPDATE SET title = excluded.title, license = excluded.license, "
                      "rights_default = excluded.rights_default, level_default = excluded.level_default",
                      (db, DB_TITLES[db], lic, rights_of(lic), LEVEL_DEFAULT[db]))
        relinked = sum(1 for m in mentions
                       if (m["passage"], m["start"], m["end"], m["text"], m["cls"]) in kept) if kept else 0

    rec_pages: dict[str, int] = Counter()
    for p in passages:
        rec_pages[p[1]] += 1
    n_ok, n_lost = sum(m_ok.values()), sum(m_lost.values())
    rep.update({
        "passages": len(passages),
        "records with passages": len(rec_pages),
        "duplicate page markers": dup_pages,
        "mentions matched": dict(sorted(m_ok.items())),
        "mentions unmatched": dict(sorted(m_lost.items())),
        "mention match rate": round(n_ok / (n_ok + n_lost), 4) if n_ok + n_lost else None,
        "unmatched examples": dict(lost_ex),
        "mentions relinked to nodes": relinked,
        "sources": {db: store.val("SELECT COUNT(*) FROM source WHERE db = ?", db) for db in sources},
        "dbinfo": {db: {"license": licenses[db], "rights_default": rights_of(licenses[db])} for db in sources},
        "seconds": round(time.time() - t0, 2),
    })
    return rep


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="tric load", description="받아 둔 덤프를 저장에 넣는다(글귀 · 언급 · 근거목록 · DB 안내)")
    ap.add_argument("--dumps", default=str(ROOT / "dumps"), help="덤프 폴더(기본: 저장소의 dumps/)")
    ap.add_argument("--db", default="", help="sqlite 파일(기본: TRIC_DB 또는 config [site] db)")
    a = ap.parse_args(argv)
    d = Path(a.dumps)
    if not d.is_dir():
        print(f"덤프 폴더가 없습니다: {d}", file=sys.stderr)
        return 2
    rep = load(Store(a.db or None), d)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
