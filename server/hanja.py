"""화면의 용어와 노드 이름 뒤에 한자를 붙인다."""
from __future__ import annotations

import csv
import html as _html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "schema" / "용어-한자.csv"

RE_HAN = re.compile(r"[㐀-鿿豈-﫿\U00020000-\U0003134f]")
HANGUL = re.compile(r"[가-힣]")
NAME_MARKS = re.compile(r"[\s·・ㆍ,、-]")

PARTICLES = {
    "은", "는", "이", "가", "을", "를", "의", "에", "에서", "에게", "께", "께서", "와", "과", "로", "으로", "도", "만", "까지",
    "부터", "보다", "처럼", "마다", "이나", "나", "이다", "입니다", "이며", "이고", "인", "인지", "이라", "라", "란", "이란",
    "에는", "에도", "에서는", "에서도", "와의", "과의", "으로는", "로는", "으로도", "로도", "만의", "들", "들의", "들이",
    "들은", "들을", "이면", "면", "이요", "예요", "이에요", "이므로", "이니", "에의", "한테", "이에", "에서의", "으로서", "로서",
}
VERB_HEADS = ("하", "한", "할", "함", "했", "해", "되", "된", "될", "됨", "됐")
NODE_STOP = {"집안", "종자", "지게", "고유", "고기"}
SKIP_TAGS = {"textarea", "option", "select", "button", "script", "style", "title", "pre", "code"}
SKIP_CLASS = re.compile(r"""class\s*=\s*['"]([^'"]*)['"]""")
SKIP_CLASSES = {"txt", "nd", "mono", "hj", "tr", "tr-side", "trl", "tr-snip", "snip"}
VOID = {"input", "br", "hr", "img", "meta", "link", "wbr", "source", "area", "col", "base"}
TAG = re.compile(r"(<!--.*?-->|<[^>]+>)", re.S)


def static_terms() -> dict[str, str]:
    if not CSV.is_file():
        return {}
    out = {}
    with CSV.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            k, h = (r.get("한글") or "").strip(), (r.get("한자") or "").strip()
            if k and h:
                out[k] = h
    return out


_STATIC: dict[str, str] | None = None


def static() -> dict[str, str]:
    global _STATIC
    if _STATIC is None:
        _STATIC = static_terms()
    return _STATIC


def node_hanja(name: str, hanja: str, orig: list) -> str:
    if hanja:
        return hanja
    os_ = [o for o in orig or [] if isinstance(o, dict) and o.get("hanja")]
    for o in os_:
        if o.get("name") == name:
            return o["hanja"]
    return os_[0]["hanja"] if os_ else ""


def syllables_match(name: str, hanja: str) -> bool:
    n = len(RE_HAN.findall(hanja))
    return 0 < n == len(HANGUL.findall(name)) and not NAME_MARKS.sub("", RE_HAN.sub("", hanja))


class Gloss:

    def __init__(self, nodes: list[tuple[str, str]] = ()):
        terms = {}
        for name, h in nodes:
            if name and h and len(name) >= 2 and name not in NODE_STOP and syllables_match(name, h):
                terms[name] = h
        terms.update(static())
        self.terms = terms
        alts = sorted(terms, key=len, reverse=True)
        self.rx = re.compile("(?<![가-힣])(" + "|".join(map(re.escape, alts)) + ")") if alts else None

    def _ok_after(self, text: str, j: int) -> bool:
        m = re.match(r"[가-힣]+", text[j:])
        if not m:
            return True
        rest = m.group(0)
        return rest in PARTICLES or rest.startswith(VERB_HEADS)

    def _skip(self, text: str, i: int, j: int, term: str, ahead: str = "") -> bool:
        if j < len(text) and text[j] in "(（":
            return True
        if i > 0 and text[i - 1] in "『「〈《":
            return True
        h = self.terms[term]
        return h in text or h in ahead or not self._ok_after(text, j)

    def inline(self, name: str) -> list[tuple[str, str]]:
        if not self.rx:
            return [(name, "")]
        out, pos = [], 0
        for m in self.rx.finditer(name):
            t = m.group(1)
            if self._skip(name, m.start(), m.end(), t):
                continue
            out.append((name[pos:m.start()], ""))
            out.append((t, self.terms[t]))
            pos = m.end()
        out.append((name[pos:], ""))
        return [(a, b) for a, b in out if a]

    def text(self, text: str, used: set[str], ahead: str = "") -> str:
        if not self.rx or not HANGUL.search(text):
            return text
        out, pos = [], 0
        for m in self.rx.finditer(text):
            t = m.group(1)
            if t in used or self._skip(text, m.start(), m.end(), t, ahead):
                continue
            used.add(t)
            out.append(text[pos:m.end()])
            out.append(f"({_html.escape(self.terms[t])})")
            pos = m.end()
        out.append(text[pos:])
        return "".join(out)

    def html(self, body: str) -> str:
        if not self.rx:
            return body
        used: set[str] = set()
        stack: list[tuple[str, bool]] = []
        out = []
        parts = [x for x in TAG.split(body) if x]
        for n_, part in enumerate(parts):
            if part.startswith("<"):
                out.append(part)
                if part.startswith("<!--") or part.startswith("<!"):
                    continue
                m = re.match(r"<\s*(/)?\s*([a-zA-Z0-9]+)", part)
                if not m:
                    continue
                close, name = m.group(1), m.group(2).lower()
                if close:
                    for k in range(len(stack) - 1, -1, -1):
                        if stack[k][0] == name:
                            del stack[k:]
                            break
                    continue
                if name in VOID or part.rstrip().endswith("/>"):
                    continue
                cm = SKIP_CLASS.search(part)
                cls = set(cm.group(1).split()) if cm else set()
                skip = (stack[-1][1] if stack else False) or name in SKIP_TAGS or bool(cls & SKIP_CLASSES)
                stack.append((name, skip))
                continue
            if stack and stack[-1][1]:
                out.append(part)
            else:
                out.append(self.text(part, used, "".join(parts[n_ + 1:n_ + 8])[:300]))
        return "".join(out)
