"""4단계 근거 후보(스크립트): 노드마다 AKS 레코드 후보를 찾아 주소를 열어 보고 표제어를 확인한다.

밤샘의 기본값(설계 명세 10절): 파이썬이 민백과 조선왕조실록사전에 직접 요청한다. 막히면 주소를 비워 두고 넘어간다.
URL은 LLM이 기억으로 쓰지 않는다. 검색해서 나온 것을 열어(HTTP 200) 표제어가 노드 이름과 같은 것만 후보로 둔다.
레코드 내용이 요소와 맞는지는 사람이 본다(검수).

먼저 쓰는 것: 근거 입력 E5(주소 목록) · E4(글). E4 본문에 노드 이름이 나오면 그 출처 주소를 관계의 근거 후보로 둔다.

출력: data/<id>/04_evidence.json, out/aks_cache.json(검색 · 열람 결과를 모든 컷이 함께 씀)
"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .common import DATA, OUT, config, cut_dir, norm_name, now, read_json, registry, write_json

UA = "tric-kg-pipeline/0.1 (research prototype)"
CACHE_FILE = OUT / "aks_cache.json"

DB_NAMES = {
    "encykorea.aks.ac.kr": "한국민족문화대백과사전",
    "dh.aks.ac.kr/sillokwiki": "조선왕조실록사전",
    "waks.aks.ac.kr/rsh": "조선왕조실록사전(한국학진흥사업성과포털)",
    "jsg.aks.ac.kr": "디지털장서각",
    "kostma.aks.ac.kr": "한국학자료센터",
    "royal.aks.ac.kr": "장서각기록유산DB",
    "grandculture.net": "한국향토문화전자대전",
    "kdp.aks.ac.kr": "한국학자료통합플랫폼",
}


def db_name(url: str) -> str:
    """주소에서 AKS DB의 이름을 뽑는다(어느 DB를 참조하나를 질의로 묻기 위해)."""
    if not url:
        return ""
    u = re.sub(r"^https?://", "", url)
    for k, v in DB_NAMES.items():
        if u.startswith(k):
            return v
    return u.split("/")[0]


# 설계안 5절: 하위 클래스마다 먼저 볼 DB(이 판에서 검색을 짓은 것은 민백과 실록사전 둘)
DB_ORDER = {
    "인물": ["encykorea"], "단체": ["sillok", "encykorea"], "개념(신분)": ["sillok", "encykorea"],
    "복장": ["encykorea", "sillok"], "복식": ["encykorea", "sillok"], "물품": ["encykorea", "sillok"],
    "장소": ["encykorea"], "개념(의례)": ["encykorea", "sillok"], "사건": ["sillok", "encykorea"],
    "행사": ["encykorea"], "의궤": ["encykorea"], "문헌": ["encykorea"], "회화": ["encykorea"],
}


# 본문까지 받아 두는 곳(AKS의 DB들). 그 밖의 바깥 주소(근거 입력의 출처 등)는 열리는지와 제목만 남긴다
TRUSTED_HOSTS = ("aks.ac.kr", "grandculture.net")


def trusted(host: str) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in TRUSTED_HOSTS)


def public_url(url: str) -> str | None:
    """서버가 열어도 되는 주소인가. 안 되면 까닭. http(s) · 기본 포트(80 · 443)만, 이름을 풀어 나온 주소가 모두
    공개 주소여야 한다(127.0.0.1 · 내부망 · 링크로컬 등을 서버가 열지 않게. 올린 사람이 주소를 넣을 수 있어서)."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return "주소 꼴이 맞지 않음"
    if u.scheme not in ("http", "https") or not u.hostname:
        return "http(s) 주소가 아님"
    if port not in (None, 80, 443):
        return "기본 포트(80 · 443)가 아님"
    try:
        infos = socket.getaddrinfo(u.hostname, port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        return "이름을 풀지 못함"
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            return "공개 주소가 아님(루프백 · 내부망 등)"
    return None


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
    """넘김(3xx)마다 같은 검사를 한다(공개 주소에서 내부 주소로 넘기는 길을 막음)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        why = public_url(newurl)
        if why:
            raise urllib.error.URLError(f"넘김 주소를 막음({why})")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_CheckedRedirect)


class Web:
    def __init__(self):
        c = config()["evidence"]
        self.delay = float(c.get("delay_sec", 0.4))
        self.timeout = float(c.get("timeout_sec", 15))
        self.cache = read_json(CACHE_FILE) or {"get": {}}
        self.blocked: set[str] = set()
        self.dirty = False

    @classmethod
    def fresh(cls) -> "Web":
        """받아 둔 것(out/aks_cache.json)을 읽지 않는 것. 서버가 주소 하나를 열어 볼 때 쓴다(파일이 커서 요청마다 읽지 않고,
        작업이 쓰는 파일을 서버가 함께 쓰지 않게 save도 하지 않는다)."""
        w = cls.__new__(cls)
        c = config()["evidence"]
        w.delay, w.timeout = 0.0, float(c.get("timeout_sec", 15))
        w.cache, w.blocked, w.dirty = {"get": {}}, set(), False
        return w

    def get(self, url: str, want_text: bool = True) -> tuple[int, str]:
        url = ascii_url(url)
        if url in self.cache["get"]:
            c = self.cache["get"][url]
            return c["status"], c.get("text", "")
        host = urllib.parse.urlsplit(url).netloc
        if host in self.blocked:
            return 0, ""
        why = public_url(url)
        if why:
            print(f"  열지 않음({host}): {why}", file=sys.stderr)
            return 0, ""
        time.sleep(self.delay)
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with _OPENER.open(req, timeout=self.timeout) as r:
                status = r.status
                body = r.read(800_000).decode("utf-8", errors="replace") if want_text else ""
                if not trusted(urllib.parse.urlsplit(r.geturl()).hostname or ""):
                    m = re.search(r"<title>.*?</title>", body, flags=re.S | re.I)  # AKS 밖은 제목만 남긴다
                    body = m.group(0)[:500] if m else ""
        except urllib.error.HTTPError as e:
            status, body = e.code, ""
        except Exception as e:  # 막히면 넘어간다
            print(f"  요청 실패({host}): {e}", file=sys.stderr)
            self.blocked.add(host)
            return 0, ""
        self.cache["get"][url] = {"status": status, "text": body if status == 200 else "", "at": now()}
        self.dirty = True
        return status, body

    def save(self):
        if self.dirty:
            write_json(CACHE_FILE, self.cache)
            self.dirty = False


def _title(page: str) -> str:
    m = re.search(r"<title>(.*?)</title>", page, flags=re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def search_encykorea(web: Web, name: str) -> list[dict]:
    q = urllib.parse.quote(name)
    st, body = web.get(f"https://encykorea.aks.ac.kr/autocomplete?query={q}")
    if st != 200:
        return []
    try:
        items = json.loads(body)
    except json.JSONDecodeError:
        return []
    out = []
    for it in items:
        out.append({"db": "한국민족문화대백과사전", "headword": it.get("headword", ""),
                    "hanja": it.get("origin", "") or "", "excerpt": it.get("definition", "") or "",
                    "url": f"https://encykorea.aks.ac.kr/Article/{it.get('eid')}", "field": it.get("field", "")})
    return out


def search_sillok(web: Web, name: str) -> list[dict]:
    q = urllib.parse.urlencode({"action": "opensearch", "search": name, "format": "json", "limit": 10})
    st, body = web.get(f"https://dh.aks.ac.kr/sillokwiki/api.php?{q}")
    if st != 200:
        return []
    try:
        _, titles, _, urls = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return []
    out = []
    for t, u in zip(titles, urls):
        m = re.match(r"^(.*?)\((.*?)\)$", t)
        head, hanja = (m.group(1), m.group(2)) if m else (t, "")
        out.append({"db": "조선왕조실록사전", "headword": head, "hanja": hanja, "excerpt": "",
                    "url": u.replace("http://", "https://", 1), "page_title": t})
    return out


def sillok_excerpt(web: Web, page_title: str) -> str:
    q = urllib.parse.urlencode({"action": "parse", "page": page_title, "prop": "wikitext", "format": "json"})
    st, body = web.get(f"https://dh.aks.ac.kr/sillokwiki/api.php?{q}")
    if st != 200:
        return ""
    try:
        wt = json.loads(body)["parse"]["wikitext"]["*"]
    except (KeyError, json.JSONDecodeError):
        return ""
    m = re.search(r"=+\s*정의\s*=+\s*(.+?)(?:\n=|$)", wt, flags=re.S)
    text = m.group(1) if m else wt
    text = re.sub(r"\{\{.*?\}\}|\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|<[^>]+>", lambda x: x.group(1) or "", text, flags=re.S)
    return " ".join(text.split())[:300]


def verify(web: Web, cand: dict) -> dict:
    """주소를 열어 HTTP 응답과 페이지 제목을 확인한다."""
    st, page = web.get(cand["url"])
    cand["http_status"] = st
    cand["page_title"] = _title(page) if page else cand.get("page_title", "")
    cand["checked_at"] = now()
    cand["opened"] = st == 200
    return cand


# 사람이 주소를 붙여 넣어 근거로 붙일 수 있는 곳(결정 41): AKS의 DB들. 찾아볼 때 쓰는 바깥 검색 화면의 주소도 여기에 둔다
OUTSIDE_SEARCH = [("한국민족문화대백과사전", "https://encykorea.aks.ac.kr/Article/Search?query={q}"),
                  ("조선왕조실록사전", "https://dh.aks.ac.kr/sillokwiki/index.php?search={q}")]


def attach_db(url: str) -> str | None:
    """붙일 수 있는 AKS 레코드 주소면 그 DB의 이름, 아니면 None."""
    try:
        u = urllib.parse.urlsplit(url or "")
    except ValueError:
        return None
    host = (u.hostname or "").lower().rstrip(".")
    if u.scheme not in ("http", "https") or not host:
        return None
    for k, v in DB_NAMES.items():
        kh, _, kp = k.partition("/")
        if (host == kh or host.endswith("." + kh)) and u.path.startswith("/" + kp):
            return v
    return None


def _meta(page: str, name: str) -> str:
    m = re.search(rf"<meta[^>]+(?:name|property)=[\"']{re.escape(name)}[\"'][^>]*>", page or "", flags=re.I)
    c = re.search(r"content=[\"'](.*?)[\"']", m.group(0), flags=re.S) if m else None
    return " ".join(html.unescape(c.group(1)).split()) if c else ""


def ascii_url(url: str) -> str:
    """사람이 붙여 넣은 읽기 쉬운 주소(…/index.php/납채(納采))의 한글 · 한자 · 빈칸만 %로 바꾼다(v0.10.4).
    이미 %로 바꾼 것과 ASCII 글자는 그대로 둔다."""
    return urllib.parse.quote((url or "").strip(), safe="".join(chr(c) for c in range(33, 127)))


def fetch_record(web: Web, url: str) -> dict:
    """사람이 붙이려는 AKS 레코드 주소를 실제로 열어 표제어 · 한자 · 정의의 앞부분을 읽는다(결정 41, LLM 없음).
    돌려주는 것: url · db · opened · http_status · page_title · headword · hanja · excerpt, 못 열면 error."""
    url = ascii_url(url)
    db = attach_db(url)
    if not db:
        return {"url": url, "opened": False, "error": "AKS 사이트의 레코드 주소만 붙일 수 있습니다(" + ", ".join(DB_NAMES) + ")."}
    st, page = web.get(url)
    rec = {"url": url, "db": db, "http_status": st, "opened": st == 200, "page_title": _title(page) if page else "",
           "headword": "", "hanja": "", "excerpt": "", "checked_at": now()}
    if st != 200:
        rec["error"] = f"주소가 열리지 않습니다(HTTP {st or '응답 없음'})."
        return rec
    head = re.split(r"\s+[-|]\s+|\s+::\s+", _meta(page, "og:title") or rec["page_title"])[0].strip()
    m = re.match(r"^(.*?)\s*[\(（](.*?)[\)）]$", head)
    rec["headword"], rec["hanja"] = (m.group(1).strip(), m.group(2).strip()) if m else (head, "")
    excerpt = _meta(page, "og:description") or _meta(page, "description")
    if not excerpt and "/sillokwiki/" in url and "/index.php/" in url:
        excerpt = sillok_excerpt(web, urllib.parse.unquote(url.split("/index.php/", 1)[1]))
    rec["excerpt"] = excerpt[:400]
    if not rec["headword"]:
        rec["opened"], rec["error"] = False, "열리기는 했으나 표제어를 읽지 못했습니다(레코드 화면의 주소인지 확인하세요)."
    return rec


def evidence_inputs() -> tuple[list[dict], list[dict]]:
    """등록된 근거 입력 E5(주소) · E4(글)."""
    urls, texts = [], []
    for p in sorted(DATA.glob("*/01_register.json")):
        r = read_json(p)
        if r.get("kind") == "E5":
            for u in r.get("urls", []):
                urls.append({**u, "input": r["input_id"]})
        elif r.get("kind") == "E4":
            body = "\n".join(t["body"] for t in r.get("texts", []))
            src = r.get("source", {})
            texts.append({"input": r["input_id"], "title": r.get("title", ""), "url": src.get("url", ""),
                          "db": src.get("db", ""), "body": body, "related": r.get("related_elements", [])})
    return urls, texts


def _snippet(body: str, name: str, width: int = 70) -> str:
    i = body.find(name)
    if i < 0:
        return ""
    s = body[max(0, i - width): i + len(name) + width]
    return "…" + " ".join(s.split()) + "…"


def find_for_node(web: Web, node: dict, e5: list[dict], e4: list[dict]) -> dict:
    names = [node["name"]] + [a for a in node.get("aliases", []) if a]
    nn = {norm_name(x) for x in names}
    cands: list[dict] = []
    # 0) 3단계가 후보(덤프 표제어 · 실록사전)에서 고른 노드는 그 주소를 먼저(결정 20: 덤프 -> API).
    #    민백 · 실록사전 주소만 열어 본다(향토 · 장서각 주소는 열지 않음, 결정 35).
    src = node.get("source") or {}
    if src.get("url") and src.get("db") != "근거 입력" and (
            "encykorea.aks.ac.kr" in src["url"] or "dh.aks.ac.kr/sillokwiki" in src["url"]):
        c = verify(web, {"db": db_name(src["url"]), "headword": src.get("name", ""), "hanja": src.get("hanja", ""),
                         "excerpt": src.get("gloss", ""), "url": src["url"],
                         "via": f"3단계 선택({src.get('db_label', '')} {src.get('db_id', '')})"})
        c["headword_ok"] = norm_name(src.get("name", "")) == norm_name(node["name"])
        cands.append(c)
    picked = bool(cands and cands[0].get("opened"))
    # 1) E5: 주소 목록에 같은 이름
    for u in e5:
        if norm_name(u["name"]) in nn and u.get("url"):
            c = verify(web, {"db": db_name(u["url"]), "headword": u["name"], "hanja": "", "excerpt": "",
                             "url": u["url"], "via": f"근거 입력 {u['input']}"})
            c["headword_ok"] = norm_name(u["name"]) in norm_name(c.get("page_title", ""))
            cands.append(c)
    # 2) 검색: 설계안 5절의 DB 순서로, 표제어가 이름과 같은 것만
    for db in ([] if picked else DB_ORDER.get(node["subclass"], ["encykorea"])):
        for nm in names[:3]:
            found = search_encykorea(web, nm) if db == "encykorea" else search_sillok(web, nm)
            for f in found:
                if norm_name(f["headword"]) != norm_name(nm):
                    continue
                if any(c["url"] == f["url"] for c in cands):
                    continue
                if node.get("hanja") and f.get("hanja") and node["hanja"] not in f["hanja"] \
                        and f["hanja"] not in node["hanja"]:
                    f["hanja_differs"] = True
                if db == "sillok" and f.get("page_title"):
                    f["excerpt"] = sillok_excerpt(web, f["page_title"])
                f["via"] = "자동 검색" if nm == node["name"] else f"자동 검색(다른 이름 '{nm}')"
                cands.append(verify(web, f))
    # 열리고, 한자가 다른 동음이의어가 아닌 것만. 근거 입력(E5)과 이름 그대로 찾은 것을 앞에
    ok = [c for c in cands if c.get("opened") and not c.get("hanja_differs")]
    ok.sort(key=lambda c: (not c.get("via", "").startswith("3단계 선택"), not c.get("via", "").startswith("근거 입력"),
                           "다른 이름" in c.get("via", "")))
    same_head = [c for c in ok if ok and c["db"] == ok[0]["db"] and norm_name(c["headword"]) == norm_name(ok[0]["headword"])
                 and c["url"] != ok[0]["url"]]
    # 3) E4: 본문에 이름이 나오면 그 출처를 글 근거로
    texts = []
    for t in e4:
        hit = next((nm for nm in names if nm and (nm in t["body"] or nm in t["related"])), None)
        if hit:
            st = verify(web, {"url": t["url"]}) if t["url"] else {}
            texts.append({"input": t["input"], "title": t["title"], "url": t["url"], "db": db_name(t["url"]) or t["db"],
                          "snippet": _snippet(t["body"], hit), "opened": bool(st.get("opened")),
                          "http_status": st.get("http_status")})
    return {"node": node["id"], "name": node["name"], "subclass": node["subclass"],
            "candidates": cands, "aks_url": ok[0]["url"] if ok else "",
            "aks_db": db_name(ok[0]["url"]) if ok else "", "texts": texts,
            "ambiguous": bool(same_head),
            "status": "후보 있음" if ok else ("글 근거만" if texts else "근거 후보 없음")}


def verify_evidence_input(iid: str, reg: dict) -> dict:
    """근거 입력의 주소(출처 주소, E5의 주소 목록)를 열어 보고, E5는 표제어를 확인한다(지원 입력 형태 2절 E5).
    화면에는 열린 주소만 링크로 싣는다(시연 계획 3절)."""
    web = Web()
    rows = []
    src = (reg.get("source") or {}).get("url", "")
    if src:
        c = verify(web, {"url": src})
        rows.append({"role": "출처", "name": reg.get("title", ""), "url": src, "opened": c["opened"],
                     "http_status": c["http_status"], "page_title": c["page_title"]})
    for u in reg.get("urls", []):
        if not u.get("url"):
            continue
        c = verify(web, {"url": u["url"]})
        rows.append({"role": "주소 목록", "name": u["name"], "url": u["url"], "opened": c["opened"],
                     "http_status": c["http_status"], "page_title": c["page_title"],
                     "headword_ok": norm_name(u["name"]) in norm_name(c["page_title"])})
    web.save()
    out = {"input_id": iid, "at": now(), "urls": rows}
    write_json(cut_dir(iid) / "04_verify.json", out)
    print(f"[4 주소 확인] {iid}: 주소 {len(rows)}개 가운데 열림 {sum(r['opened'] for r in rows)}"
          + (f" · 표제어 맞음 {sum(1 for r in rows if r.get('headword_ok'))}" if reg.get("urls") else ""))
    return out


def run(iid: str) -> dict:
    d = cut_dir(iid)
    m = read_json(d / "03_match.json")
    if m is None:
        reg = read_json(d / "01_register.json") or {}
        if not reg.get("graph"):
            return verify_evidence_input(iid, reg)
        raise SystemExit(f"3단계가 먼저입니다: {iid}")
    cons = registry()["concepts"]
    node_ids = m.get("node_ids") or sorted({e["node_id"] for e in m["elements"]} |
                                           {r["source"] for r in m["relations"]} | {r["target"] for r in m["relations"]})
    e5, e4 = evidence_inputs()
    enabled = config()["evidence"].get("enabled", True)
    web = Web()
    results = {}
    shared = read_json(OUT / "evidence_nodes.json") or {}
    # 근거 입력(E5 주소 · E4 글)이 바뀌면 다시 찾는다(열쇠에 그 지문을 넣음). 바깥 요청은 aks_cache.json이 받아 둔 것을 쓴다
    fp = hashlib.sha1(json.dumps([e5, e4], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:10]
    for nid in node_ids:
        node = cons[nid]
        key = f"{nid}|{node['name']}|{','.join(node.get('aliases', []))}|{(node.get('source') or {}).get('url', '')}|{fp}"
        if key in shared:
            results[nid] = shared[key]
            continue
        if not enabled:
            results[nid] = {"node": nid, "name": node["name"], "subclass": node["subclass"], "candidates": [],
                            "aks_url": "", "aks_db": "", "texts": [], "status": "찾지 않음(설정)"}
            continue
        try:
            results[nid] = find_for_node(web, node, e5, e4)
        finally:
            web.save()
        shared[key] = results[nid]
    write_json(OUT / "evidence_nodes.json", shared)
    web.save()
    out = {"input_id": iid, "at": now(), "method": "민백 자동완성 · 실록사전 opensearch(파이썬 직접 요청) + 근거 입력 E5 · E4. "
           "표제어가 이름과 같고 열리는(HTTP 200) 주소만. LLM은 쓰지 않음(밤샘 기본값).",
           "nodes": results}
    write_json(d / "04_evidence.json", out)
    n_ok = sum(1 for r in results.values() if r["aks_url"])
    print(f"[4 근거 후보] {iid}: 노드 {len(results)} 가운데 AKS 주소 {n_ok}")
    return out


if __name__ == "__main__":
    run(sys.argv[1])
