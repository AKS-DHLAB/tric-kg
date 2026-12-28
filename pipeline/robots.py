"""주소를 열기 전에 robots.txt를 본다."""
from __future__ import annotations

import re
import time
import urllib.error
import urllib.parse
import urllib.request

AGENTS = ("*", "claudebot", "claude-user", "claude-searchbot", "anthropic-ai")
TTL = 86400
_cache: dict[str, tuple[float, dict | None]] = {}


def parse(text: str) -> dict[str, list[tuple[bool, str]]]:
    groups: dict[str, list[tuple[bool, str]]] = {}
    cur: list[str] = []
    in_rules = False
    for raw in (text or "").splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        k, v = (x.strip() for x in line.split(":", 1))
        k = k.lower()
        if k == "user-agent":
            if in_rules:
                cur, in_rules = [], False
            cur.append(v.lower())
            for a in cur:
                groups.setdefault(a, [])
        elif k in ("allow", "disallow"):
            in_rules = True
            if not v and k == "disallow":
                continue
            for a in cur:
                groups.setdefault(a, []).append((k == "allow", v))
    return groups


def _rx(pattern: str) -> re.Pattern:
    end = pattern.endswith("$")
    body = pattern[:-1] if end else pattern
    return re.compile("^" + ".*".join(re.escape(p) for p in body.split("*")) + ("$" if end else ""))


def allowed(groups: dict[str, list[tuple[bool, str]]], agent: str, path: str) -> bool:
    rules = groups.get(agent.lower())
    if rules is None:
        rules = groups.get("*", [])
    best: tuple[int, bool] | None = None
    for allow, pat in rules:
        if _rx(pat).match(path):
            n = len(pat)
            if best is None or n > best[0] or (n == best[0] and allow):
                best = (n, allow)
    return True if best is None else best[1]


def why_blocked(groups: dict | None, url: str) -> str | None:
    if groups is None:
        return "robots.txt를 읽지 못해 열지 않음"
    u = urllib.parse.urlsplit(url)
    path = (u.path or "/") + (("?" + u.query) if u.query else "")
    who = [a for a in AGENTS if not allowed(groups, a, path)]
    return f"robots.txt가 막은 주소({', '.join(who)})" if who else None


def fetch(host_url: str, opener=None, ua: str = "Mozilla/5.0 (research-check)", timeout: float = 15) -> dict | None:
    req = urllib.request.Request(host_url.rstrip("/") + "/robots.txt", headers={"User-Agent": ua})
    try:
        with (opener or urllib.request.build_opener()).open(req, timeout=timeout) as r:
            ctype = r.headers.get("Content-Type", "")
            body = r.read(500_000).decode("utf-8", errors="replace")
            if "html" in ctype.lower() and "user-agent" not in body.lower():
                return {}
            return parse(body)
    except urllib.error.HTTPError as e:
        return {} if 400 <= e.code < 500 else None
    except Exception:
        return None


def check(url: str, opener=None, ua: str = "Mozilla/5.0 (research-check)") -> str | None:
    u = urllib.parse.urlsplit(url)
    base = f"{u.scheme}://{u.netloc}"
    hit = _cache.get(base)
    if not hit or time.time() - hit[0] > TTL:
        hit = (time.time(), fetch(base, opener, ua))
        _cache[base] = hit
    return why_blocked(hit[1], url)
