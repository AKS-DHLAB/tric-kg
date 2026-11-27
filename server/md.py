"""사용법 글(server/사용법.md)을 화면에 옮기는 작은 마크다운 변환. 쓰는 것만 안다:
제목(# ## ###) · 문단 · 목록(- · 1. · 한 단 들여쓰기) · 표(| |) · `코드` · **굵게** · ==형광펜==(판단할 곳) · [글](주소),
접이(`>>> 제목` 줄부터 `<<<` 줄까지. 제목 끝의 {코드} · {설명}은 표지가 된다) · 코드 블록(``` 줄 사이, 글자 그대로).
그 밖의 HTML은 모두 이스케이프한다."""
from __future__ import annotations

import html
import re


def _inline(t: str, link) -> str:
    t = html.escape(t, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"==([^=\n]+)==", r"<mark>\1</mark>", t)

    def lk(m: re.Match) -> str:
        label, href = m.group(1), html.unescape(m.group(2))
        if href.startswith("/"):
            return f"<a href='{html.escape(link(href))}'>{label}</a>"
        if re.match(r"https?://", href):
            return f"<a href='{html.escape(href)}' target='_blank' rel='noopener noreferrer'>{label}</a>"
        return label
    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", lk, t)


_LI = re.compile(r"(\s*)([-*]|\d+\.) (.*)")


def _list(items: list[tuple[int, bool, str]], link) -> str:
    """items: (들여쓰기, 번호 목록인가, 글). 들여쓴 것은 바로 앞 항목 아래의 목록으로."""
    out, i = [], 0
    tag = "ol" if items[0][1] else "ul"
    base = items[0][0]
    while i < len(items):
        ind, _, text = items[i]
        j = i + 1
        while j < len(items) and items[j][0] > base:
            j += 1
        sub = _list(items[i + 1:j], link) if j > i + 1 else ""
        out.append(f"<li>{_inline(text, link)}{sub}</li>")
        i = j
    return f"<{tag}>{''.join(out)}</{tag}>"


FOLD_MARK = {"{코드}": "<span class='badge b-meta' title='화면을 그릴 때 코드에서 읽어 온 것이라 코드와 늘 같다'>코드에서 읽어 옴</span>",
             "{설명}": "<span class='badge' title='사람이 쓴 설명이다. 수는 대강 적었다'>사람이 쓴 설명</span>"}


def render(text: str, link=lambda p: p, top: bool = True) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    toc: list[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1
            continue
        if ln.strip().startswith("```"):  # 코드 블록: 닫는 줄까지 글자 그대로
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                j += 1
            out.append("<pre class='llm'>" + html.escape("\n".join(lines[i + 1:j]), quote=False) + "</pre>")
            i = j + 1
            continue
        if ln.startswith(">>> "):  # 접이: <<< 줄까지
            j = i + 1
            while j < len(lines) and lines[j].strip() != "<<<":
                j += 1
            title = _inline(ln[4:].strip(), link)
            for k, v in FOLD_MARK.items():
                title = title.replace(k, v)
            out.append(f"<details class='fold sub'><summary>{title}</summary>{render(chr(10).join(lines[i + 1:j]), link, top=False)}</details>")
            i = j + 1
            continue
        m = re.match(r"(#{1,3}) (.*)", ln)
        if m:
            n = len(m.group(1))
            if n == 2:
                sid = f"s{len(toc) + 1}"
                toc.append((sid, m.group(2)))
                out.append(f"<h2 id='{sid}'>{_inline(m.group(2), link)}</h2>")
            else:
                out.append(f"<h{n}>{_inline(m.group(2), link)}</h{n}>")
            i += 1
            continue
        if ln.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            body = [r for r in rows[1:] if not all(re.fullmatch(r":?-{2,}:?", c) for c in r)]
            out.append("<table><tr>" + "".join(f"<th>{_inline(c, link)}</th>" for c in rows[0]) + "</tr>"
                       + "".join("<tr>" + "".join(f"<td>{_inline(c, link)}</td>" for c in r) + "</tr>" for r in body) + "</table>")
            continue
        if _LI.match(ln):
            items = []
            while i < len(lines) and lines[i].strip():
                m = _LI.match(lines[i])
                if m:
                    items.append((len(m.group(1)), m.group(2)[0].isdigit(), m.group(3)))
                elif items:  # 이어지는 줄
                    items[-1] = (items[-1][0], items[-1][1], items[-1][2] + " " + lines[i].strip())
                i += 1
            out.append(_list(items, link))
            continue
        para = []
        while i < len(lines) and lines[i].strip() and not re.match(r"#{1,3} ", lines[i]) and not lines[i].lstrip().startswith("|") \
                and not _LI.match(lines[i]) and not lines[i].startswith(">>> ") and not lines[i].strip().startswith("```"):
            para.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_inline(' '.join(para), link)}</p>")
    if top and len(toc) > 2:  # 첫 제목(h1) 바로 뒤에 차례
        k = next((n for n, x in enumerate(out) if x.startswith("<h1>")), -1) + 1
        out.insert(k, "<p class='small'>차례: " + " · ".join(f"<a href='#{sid}'>{html.escape(t, quote=False)}</a>" for sid, t in toc) + "</p>")
    return "".join(out)
