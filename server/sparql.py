"""SPARQL 질의: out/kg.ttl에 조회만. 고치는 질의 · 바깥을 부르는 질의(SERVICE, FROM)는 막고, 시간과 행 수에 한도를 둔다.

질의는 따로 된 프로세스에서 돌리고 한도 시간이 지나면 끝낸다(rdflib에는 시간 한도가 없어서).
"""
from __future__ import annotations

import multiprocessing as mp
import re
import threading

from pipeline.common import OUT, config
from pipeline.rdf import BASE, PREFIXES, SPARQL_PREFIXES

FORBIDDEN = re.compile(
    r"(?<![?$\w:])\b(SERVICE|FROM|LOAD|INSERT|DELETE|CLEAR|DROP|CREATE|COPY|MOVE|ADD|WITH|USING)\b",
    re.IGNORECASE)


def _strip_literals(q: str) -> str:
    q = re.sub(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'', '""', q)
    q = re.sub(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'', '""', q)
    q = re.sub(r"<[^>\s]*>", "<>", q)
    q = re.sub(r"#[^\n]*", "", q)
    return q


def check(query: str) -> str | None:
    """막을 질의면 까닭을, 받을 질의면 None을 돌려준다."""
    if not query.strip():
        return "질의가 비어 있습니다"
    if len(query) > 20_000:
        return "질의가 너무 깁니다(2만 자까지)"
    m = FORBIDDEN.search(_strip_literals(query))
    if m:
        return f"조회 질의만 받습니다. 쓸 수 없는 키워드: {m.group(1).upper()}(데이터를 고치거나 외부 그래프를 부르는 질의는 막습니다)"
    return None


# 붙여 넣은 질의에 섞여 드는 눈에 안 보이는 글자(BOM · 폭 없는 공백 · 줄 바꿈 없는 공백)
_INVISIBLE = {"\ufeff": "", "\u200b": "", "\u200c": "", "\u200d": "", "\u2060": "", "\u00a0": " "}
_SLOTS = threading.BoundedSemaphore(2)  # 한 번에 도는 질의 수(무거운 질의가 겹쳐 메모리를 다 쓰지 않게)


def clean(query: str) -> str:
    for k, v in _INVISIBLE.items():
        query = query.replace(k, v)
    return query


def _has_service(node) -> bool:
    """파싱한 대수에 SERVICE가 있나. 글자 검사는 \\u 이스케이프 · 주석 속 따옴표로 비켜 갈 수 있어, 대수로 다시 본다."""
    seen, stack = set(), [node]
    while stack:
        x = stack.pop()
        if id(x) in seen:
            continue
        seen.add(id(x))
        if getattr(x, "name", None) == "ServiceGraphPattern":
            return True
        if isinstance(x, dict):
            stack.extend(x.values())
        elif isinstance(x, (list, tuple, set)):
            stack.extend(x)
    return False


def _no_service(*_a, **_k):
    raise ValueError("SERVICE(외부를 부르는 질의)는 막습니다")


def _worker(query: str, max_rows: int, conn) -> None:
    try:  # 질의 프로세스 하나가 쓰는 메모리의 한도(조인을 빠뜨린 질의가 서버 메모리를 다 쓰지 않게. 리눅스에서 듣는다)
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    except Exception:  # noqa: BLE001
        pass
    try:
        import rdflib
        import rdflib.plugins.sparql as sp
        import rdflib.plugins.sparql.evaluate as sp_eval
        from rdflib.plugins.sparql import prepareQuery

        sp.SPARQL_LOAD_GRAPHS = False  # FROM 등으로 바깥 그래프를 받아 오지 않게
        sp_eval.evalServiceQuery = _no_service  # 대수 검사를 비켜 가도 SERVICE는 돌지 않게
        q = prepareQuery(query, initNs=dict(PREFIXES))
        name = q.algebra.name
        if name not in ("SelectQuery", "AskQuery", "ConstructQuery", "DescribeQuery"):
            conn.send({"error": f"조회 질의만 받습니다({name})"})
            return
        if _has_service(q.algebra):
            conn.send({"error": "조회 질의만 받습니다. 쓸 수 없는 낱말: SERVICE(바깥을 부르는 질의는 막습니다)"})
            return
        if q.algebra.get("datasetClause"):
            conn.send({"error": "조회 질의만 받습니다. 쓸 수 없는 낱말: FROM(바깥 그래프를 부르는 질의는 막습니다)"})
            return
        g = rdflib.Graph()
        # 그림의 상대 주소(images/…, v0.6.0)는 웹 주소에 붙여 푼다: 웹이 그 주소로 그림을 보인다(서버의 파일 경로가 드러나지 않게)
        g.parse(OUT / "kg.ttl", format="turtle", publicID=BASE + "/")
        res = g.query(q)
        if name == "AskQuery":
            conn.send({"type": "ask", "boolean": bool(res.askAnswer)})
            return
        if name in ("ConstructQuery", "DescribeQuery"):
            out = rdflib.Graph()
            for k, v in PREFIXES.items():
                out.bind(k, v)
            truncated = False
            for i, t in enumerate(res):
                if i >= max_rows:
                    truncated = True
                    break
                out.add(t)
            conn.send({"type": "graph", "turtle": out.serialize(format="turtle"), "triples": len(out),
                       "truncated": truncated})
            return
        vars_ = [str(v) for v in res.vars]
        rows, truncated = [], False
        for i, row in enumerate(res):
            if i >= max_rows:
                truncated = True
                break
            rows.append([_term(x) for x in row])
        conn.send({"type": "select", "vars": vars_, "rows": rows, "truncated": truncated})
    except MemoryError:
        conn.send({"error": "메모리 한도를 넘어 멈췄습니다. 결과가 너무 크니 조인 변수를 확인하거나 LIMIT을 두세요."})
    except Exception as e:  # noqa: BLE001 - 질의 오류를 그대로 보인다(질의를 고치는 데 쓴다)
        conn.send({"error": f"{type(e).__name__}: {str(e).replace(str(OUT), 'out')}"})
    finally:
        conn.close()


def _term(x):
    if x is None:
        return None
    from rdflib import Literal, URIRef
    if isinstance(x, URIRef):
        s = str(x)
        for k, v in PREFIXES.items():
            if s.startswith(str(v)) and k in ("id",):
                return {"type": "uri", "value": s, "short": s[len(str(v)):]}
        return {"type": "uri", "value": s}
    if isinstance(x, Literal):
        return {"type": "literal", "value": str(x)}
    return {"type": "bnode", "value": str(x)}


def run(query: str) -> dict:
    query = clean(query)
    why = check(query)
    if why:
        return {"error": why}
    if not (OUT / "kg.ttl").exists():
        return {"error": "그래프가 아직 없습니다. 장면을 하나 분석하면 생깁니다."}
    c = config()["server"]
    timeout = float(c.get("sparql_timeout_sec", 10))
    if not _SLOTS.acquire(timeout=timeout):
        return {"error": "다른 질의가 진행 중이라 받지 못했습니다. 잠시 뒤 다시 하세요."}
    try:
        return _run(query, c, timeout)
    finally:
        _SLOTS.release()


def _run(query: str, c: dict, timeout: float) -> dict:
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    p = ctx.Process(target=_worker, args=(query, int(c.get("sparql_max_rows", 2000)), child), daemon=True)
    p.start()
    child.close()
    if parent.poll(timeout):
        try:
            res = parent.recv()
        except EOFError:
            res = {"error": "질의가 답 없이 끝났습니다"}
    else:
        res = {"error": f"시간 한도({timeout:g}초)를 넘어 멈췄습니다"}
    if p.is_alive():
        p.kill()
    p.join(1)
    return res


# ---------- 물음 단추(결정 44) ----------
# 화면의 단추 하나가 물음 하나다. template의 {{T}}는 물음의 대상(신분 · 의례 · 요소의 이름)이 들어갈 자리이고,
# 화면에서 고르면 그 줄만 바뀐다. rels는 그 물음이 건너는 관계(단추에 표지로 보인다):
#   EKC 2025의 관계(묘사 depicts · 입음 wears · 참여 participatesIn · 다음 차례 isNextInSequenceTo · 함께 놓임 goesWith · 안에 있음 isLocatedIn)와
#   매체 구조(저작 > 씬 > 프레임의 dcterms:hasPart), 우리 덧칸(입은 신분 · 색 · 누락 · 판정).
GROUPS = [("exemplar", "사료 기준으로 그릴 때"), ("draw", "장면을 그릴 때"), ("check", "고증을 확인할 때"), ("graph", "그래프 살펴보기")]
REL_LABEL = {"depicts": "묘사 depicts", "wears": "입음 wears", "participatesIn": "참여 participatesIn",
             "isNextInSequenceTo": "다음 차례 isNextInSequenceTo", "goesWith": "함께 놓임 goesWith", "hasPart": "부분 hasPart",
             "reenacts": "재현 reenacts", "isLocatedIn": "안에 있음 isLocatedIn", "happenedAt": "일어난 곳 happenedAt", "type": "유형 type",
             "isKindOf": "상위 유형 isKindOf", "documents": "기록 documents", "isHeldAt": "열린 곳 isHeldAt",
             "isWornIn": "입는 의례 isWornIn"}

QUESTIONS = [
    {"id": "exemplar-draw", "group": "exemplar", "title": "이 사료 기준을 그리려면", "slot": "사료 기준", "sample": "",
     "ask": "{t}{을/를} 그릴 때 따를 것, 참고할 재현 장면, 쓰면 안 되는 것은?",
     "rels": ["type", "happenedAt", "participatesIn", "reenacts", "depicts"], "extra": ["판정", "확신도"],
     "note": "사료가 말하는 일의 유형, 장소, 사람을 확신도와 함께 보이고, 이어진 재현 장면에서 일치로 판정된 요소(참고할 것)와 "
             "없어야 함이나 차이로 판정된 요소(쓰면 안 되는 것)를 한 표에 모읍니다.",
     "query": """# 사료 기준 -> 사료가 말하는 것 + 이어진 재현(tric:reenacts)의 판정
# 사료 기준 노드의 tric:subclass 값은 옛 이름 "모범 예시"(이름표 tric:subclassName은 "사료 기준")
SELECT ?what ?value ?conf ?scene ?judge (SAMPLE(?f) AS ?frame) WHERE {
  ?ex rdfs:label "{{T}}"@ko ; tric:subclass "모범 예시" .
  {
    ?st tric:subject ?ex ; tric:predicate dcterms:type ; tric:object ?v . BIND ("일의 유형" AS ?what)
    OPTIONAL { ?st tric:confidence ?conf }
  } UNION {
    ?st tric:subject ?ex ; tric:predicate edm:happenedAt ; tric:object ?v . BIND ("장소" AS ?what)
    OPTIONAL { ?st tric:confidence ?conf }
  } UNION {
    ?st tric:object ?ex ; tric:predicate ekc:participatesIn ; tric:subject ?v . BIND ("사람" AS ?what)
    OPTIONAL { ?st tric:confidence ?conf }
  } UNION {
    ?scene tric:reenacts ?ex .
    ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?v ; tric:judgement ?judge .
    FILTER (?judge = "일치") BIND ("참고할 재현 장면(판정 일치)" AS ?what)
    OPTIONAL { ?st tric:evidenceImage ?f }
  } UNION {
    ?scene tric:reenacts ?ex .
    ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?v ; tric:judgement ?judge .
    FILTER (?judge IN ("없어야 함", "차이")) BIND ("쓰면 안 되는 것(없어야 함 · 차이)" AS ?what)
  }
  OPTIONAL { ?v rdfs:label ?vl }
  BIND (COALESCE(?vl, "") AS ?value)
}
GROUP BY ?what ?value ?conf ?scene ?judge
ORDER BY ?what ?value"""},
    {"id": "place-events", "group": "exemplar", "title": "이 곳(아래 포함)에서 있었던 일과 그 재현", "slot": "장소", "sample": "창경궁",
     "ask": "{t}(그 안의 전각 포함)에서 있었던 일(사료 기준)과 그 재현 장면은?", "rels": ["isLocatedIn", "happenedAt", "reenacts"], "extra": ["확신도"],
     "note": "장소 계층(ekc:isLocatedIn)을 따라 아래로 내려가며 그 안에서 있었던 사료 기준을 찾고, 이어진 재현 장면을 붙입니다. "
             "확신도가 추정인 장소 후보도 함께 나옵니다.",
     "query": """# 사료 기준 노드의 tric:subclass 값은 옛 이름 "모범 예시"(이름표 tric:subclassName은 "사료 기준")
SELECT ?place ?conf ?exemplar ?scene WHERE {
  ?top rdfs:label "{{T}}"@ko .
  ?p ekc:isLocatedIn* ?top .
  ?ex edm:happenedAt ?p ; tric:subclass "모범 예시" ; rdfs:label ?exemplar .
  ?p rdfs:label ?place .
  ?st tric:subject ?ex ; tric:predicate edm:happenedAt ; tric:object ?p .
  OPTIONAL { ?st tric:confidence ?conf }
  OPTIONAL { ?scene tric:reenacts ?ex }
}
ORDER BY ?exemplar ?place"""},
    {"id": "should-not", "group": "exemplar", "title": "없어야 함 · 차이로 판정된 것(작품별)", "slot": "", "sample": "",
     "ask": "작품마다 재현에서 없어야 함 · 차이로 판정된 요소는?", "rels": ["depicts", "hasPart"], "extra": ["판정"],
     "note": "사람이 단 판정만 셉니다. 없어야 함은 요소는 맞게 봤으나 그 장면의 시기, 장소, 상황에 맞지 않는 것이고, "
             "차이는 요소가 근거와 다르게 재현된 것입니다.",
     "query": """SELECT ?work ?scene ?item ?judge WHERE {
  ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?i ; tric:judgement ?judge .
  FILTER (?judge IN ("없어야 함", "차이"))
  ?i rdfs:label ?item .
  ?w dcterms:hasPart ?scene ; rdfs:label ?work .
}
ORDER BY ?work ?scene ?judge"""},
    {"id": "period-off", "group": "exemplar", "title": "시기가 어긋난 요소", "slot": "", "sample": "",
     "ask": "장면의 극 중 시기가 요소의 사용 시기 밖인 것은?", "rels": ["depicts"], "extra": ["시기"],
     "note": "장면의 극 중 시기와 요소의 사용 시기를 해 단위로 비교해 겹치는 해가 없는 것을 보여 줍니다. "
             "없어야 함의 후보이며, 판정은 사람이 합니다.",
     "query": """SELECT ?scene ?scenePeriod ?item ?usePeriod WHERE {
  ?scene ekc:depicts ?i ; tric:period ?scenePeriod .
  ?i tric:period ?usePeriod ; rdfs:label ?item .
  BIND (xsd:integer(IF(CONTAINS(?scenePeriod, "-"), STRBEFORE(?scenePeriod, "-"), ?scenePeriod)) AS ?s0)
  BIND (xsd:integer(IF(CONTAINS(?scenePeriod, "-"), STRAFTER(?scenePeriod, "-"), ?scenePeriod)) AS ?s1)
  BIND (xsd:integer(IF(CONTAINS(?usePeriod, "-"), STRBEFORE(?usePeriod, "-"), ?usePeriod)) AS ?u0)
  BIND (xsd:integer(IF(CONTAINS(?usePeriod, "-"), STRAFTER(?usePeriod, "-"), ?usePeriod)) AS ?u1)
  FILTER (?s1 < ?u0 || ?s0 > ?u1)
}
ORDER BY ?scene ?item"""},
    {"id": "three-layers", "group": "draw", "title": "이 의례 유형으로 장면을 만들려면(세 층)", "slot": "의례 유형", "sample": "납비의",
     "ask": "{t}의 절차, 그 유형의 실제 있었던 일, 그 일의 기록과 재현 장면은?",
     "rels": ["isKindOf", "hasPart", "isNextInSequenceTo", "type", "documents", "reenacts", "depicts"], "extra": [],
     "note": "고른 의례 유형(하위 유형 포함)을 세 층으로 모읍니다. 1 의례 유형은 구성 절차와 그 차례 · 앞 절차, 절차 안의 세부 절차, 2 실제 있었던 일은 유형이 이것인 사건 · 행사 · 사료 기준, "
             "3 기록은 그 일을 기록한 의궤 · 회화 · 문헌입니다. 재현 장면 칸은 그 절차나 일을 보여 주거나 재현한 장면이고, 없으면 ‘없음’입니다. "
             "실제 있었던 일이나 기록이 그래프에 하나도 없으면 그 층에 ‘없음’ 한 줄이 나옵니다.",
     "query": """# 의례 유형 하나의 세 층: 1 의례 유형(하위 유형 · 구성 절차) · 2 실제 있었던 일 · 3 기록, 그리고 재현 장면
# 사료 기준 노드의 tric:subclass 값은 옛 이름 "모범 예시"(이름표 tric:subclassName은 "사료 기준")
SELECT ?layer ?order ?kind ?name ?detail (GROUP_CONCAT(DISTINCT ?sl; SEPARATOR=" · ") AS ?reenacted) WHERE {
  ?t (rdfs:label|skos:altLabel) "{{T}}"@ko ; tric:subclass "개념(의례)" .   # 다른 이름(왕실 혼례)으로도
  {
    # 1 의례 유형: 고른 유형 · 하위 유형(ekc:isKindOf) · 구성 절차(dcterms:hasPart)와 그 앞 절차 · 절차 안의 세부 절차
    # ?seq: 차례를 셀 노드(세부 절차는 그것을 품은 절차의 차례를 따른다)
    { ?i ekc:isKindOf* ?t . BIND (IF(?i = ?t, "고른 유형", "하위 유형") AS ?kind) BIND (?i AS ?seq) }
    UNION { ?x ekc:isKindOf* ?t . ?x dcterms:hasPart ?i . BIND ("구성 절차" AS ?kind) BIND (?i AS ?seq) }
    UNION { ?x ekc:isKindOf* ?t . ?x dcterms:hasPart ?seq . ?seq dcterms:hasPart+ ?i . BIND ("세부 절차" AS ?kind) }
    ?i rdfs:label ?name .
    OPTIONAL { ?i edm:isNextInSequenceTo ?prev . ?prev rdfs:label ?pl }
    OPTIONAL { ?seq rdfs:label ?seql . FILTER (?seq != ?i) }
    OPTIONAL { SELECT ?seq (COUNT(DISTINCT ?p0) AS ?before) WHERE { ?seq edm:isNextInSequenceTo+ ?p0 } GROUP BY ?seq }
    BIND (IF(BOUND(?seql), CONCAT(?seql, "의 한 대목"), IF(BOUND(?pl), CONCAT("앞 절차: ", ?pl), "")) AS ?detail)
    OPTIONAL { ?s0 ekc:depicts ?i ; a tric:Scene ; rdfs:label ?s0l }
    BIND (COALESCE(?s0l, "없음") AS ?sl)
    BIND ("1 의례 유형" AS ?layer)
    # 차례: 앞 절차 사슬(edm:isNextInSequenceTo)에 든 절차만, 앞에 있는 절차 수 + 1
    BIND (IF(EXISTS { ?seq edm:isNextInSequenceTo ?q1 } || EXISTS { ?q2 edm:isNextInSequenceTo ?seq }, COALESCE(?before, 0) + 1, ?none) AS ?order)
  } UNION {
    # 2 실제 있었던 일: 유형이 이것(또는 하위 유형)인 사건 · 행사 · 사료 기준, 그 사료 기준을 묶은 사건
    ?x ekc:isKindOf* ?t .
    { ?i dcterms:type ?x ; tric:subclass ?k . FILTER (?k IN ("사건", "행사", "모범 예시")) }
    UNION { ?i dcterms:hasPart ?ex0 ; tric:subclass "사건" . ?ex0 dcterms:type ?x ; tric:subclass "모범 예시" }
    ?i rdfs:label ?name ; tric:subclassName ?kind .
    OPTIONAL { ?i tric:period ?per }
    OPTIONAL { ?i ekc:isHeldAt ?hp . ?hp rdfs:label ?hpl }
    OPTIONAL { ?i tric:approval ?apv }
    BIND (SUBSTR(CONCAT(IF(BOUND(?per), CONCAT(" · 때 ", ?per), ""), IF(BOUND(?hpl), CONCAT(" · 열린 곳 ", ?hpl), ""),
                        IF(BOUND(?apv), CONCAT(" · ", ?apv), "")), 4) AS ?detail)
    OPTIONAL {
      { ?s1 tric:reenacts ?i } UNION { ?s1 ekc:depicts ?i } UNION { ?w1 ekc:documents ?i ; dcterms:hasPart ?s1 }
      ?s1 a tric:Scene ; rdfs:label ?s1l
    }
    BIND (COALESCE(?s1l, "없음") AS ?sl)
    BIND ("2 실제 있었던 일" AS ?layer)
  } UNION {
    # 3 기록: 그 일을 기록한 의궤 · 회화 · 문헌(ekc:documents), 유형을 정한 의례서
    ?x ekc:isKindOf* ?t .
    ?r ekc:documents ?e ; tric:subclass ?rk ; tric:subclassName ?kind ; rdfs:label ?name .
    FILTER (?rk IN ("의궤", "회화", "문헌"))
    FILTER (?e = ?x || EXISTS { ?e dcterms:type ?x } || EXISTS { ?e dcterms:hasPart ?ex1 . ?ex1 dcterms:type ?x })
    ?e rdfs:label ?el .
    BIND (CONCAT("기록한 일: ", ?el) AS ?detail)
    BIND ("" AS ?sl)
    BIND ("3 기록" AS ?layer)
  } UNION {
    # 2 층이 비었으면 '없음' 한 줄
    { SELECT (COUNT(?e2) AS ?n2) WHERE {
        ?t2 (rdfs:label|skos:altLabel) "{{T}}"@ko ; tric:subclass "개념(의례)" . ?x2 ekc:isKindOf* ?t2 .
        { ?e2 dcterms:type ?x2 ; tric:subclass ?k2 . FILTER (?k2 IN ("사건", "행사", "모범 예시")) }
        UNION { ?e2 dcterms:hasPart ?ex2 . ?ex2 dcterms:type ?x2 ; tric:subclass "모범 예시" } } }
    FILTER (?n2 = 0)
    BIND ("2 실제 있었던 일" AS ?layer) BIND ("없음" AS ?name) BIND ("" AS ?kind) BIND ("" AS ?detail) BIND ("" AS ?sl)
  } UNION {
    # 3 층이 비었으면 '없음' 한 줄
    { SELECT (COUNT(?r3) AS ?n3) WHERE {
        ?t3 (rdfs:label|skos:altLabel) "{{T}}"@ko ; tric:subclass "개념(의례)" . ?x3 ekc:isKindOf* ?t3 .
        ?r3 ekc:documents ?e3 ; tric:subclass ?rk3 . FILTER (?rk3 IN ("의궤", "회화", "문헌"))
        FILTER (?e3 = ?x3 || EXISTS { ?e3 dcterms:type ?x3 } || EXISTS { ?e3 dcterms:hasPart ?ex3 . ?ex3 dcterms:type ?x3 }) } }
    FILTER (?n3 = 0)
    BIND ("3 기록" AS ?layer) BIND ("없음" AS ?name) BIND ("" AS ?kind) BIND ("" AS ?detail) BIND ("" AS ?sl)
  }
}
GROUP BY ?layer ?order ?kind ?name ?detail
ORDER BY ?layer ?order ?kind ?name"""},
    {"id": "ritual-wear", "group": "draw", "title": "이 의례에서 누가 무엇을 입나, 그 근거는", "slot": "의례", "sample": "교배례",
     "ask": "{t} 장면에 나온 신분들이 입고 쓰는 것과 그 근거 레코드는?", "rels": ["depicts", "depicts"], "extra": ["입은 신분", "색"],
     "note": "의례 ← 묘사 ← 씬 → 묘사 → 복식 · 물품 → 입은 신분 → 근거 레코드로 관계를 여러 번 건너는 물음입니다.",
     "query": """# 의례 -> 그 의례를 묘사한 씬 -> 그 씬의 복식 · 물품 -> 그것을 입거나 쓴 신분 -> AKS 근거 레코드
SELECT ?scene ?status ?item ?kind (GROUP_CONCAT(DISTINCT ?c; separator=" · ") AS ?colors) ?record (SAMPLE(?f) AS ?frame) WHERE {
  ?ritual rdfs:label "{{T}}"@ko .
  ?scene ekc:depicts ?ritual .
  ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?item ; tric:wornBy ?status .
  ?item tric:subclassName ?kind .
  OPTIONAL { ?item tric:aksUrl ?record }
  OPTIONAL { ?st tric:color ?c0 }
  BIND (COALESCE(?c0, "") AS ?c)
  OPTIONAL { ?st tric:evidenceImage ?f }
}
GROUP BY ?scene ?status ?item ?kind ?record
ORDER BY ?scene ?status ?item"""},
    {"id": "status-wear", "group": "draw", "title": "이 신분은 무엇을 입고 쓰나", "slot": "신분", "sample": "신부",
     "ask": "{t}{이/가} 입고 쓰는 것은?", "rels": ["depicts", "wears"], "extra": ["입은 신분", "색"],
     "note": "장면에서 본 것(‘입은 신분’ 칸)과 근거 자료가 말하는 규범(입음 wears)을 한 표에 나란히 둡니다. "
             "seenInScenes가 0이고 norm만 있으면 근거에는 있지만 아직 장면에서 보지 못한 것입니다.",
     "query": """# 장면에서 본 것(tric:wornBy)과 규범(ekc:wears)을 요소마다 한 줄에
SELECT ?item ?kind (COUNT(DISTINCT ?scene) AS ?seenInScenes) (GROUP_CONCAT(DISTINCT ?c; separator=" · ") AS ?colors)
       (SAMPLE(?nq) AS ?norm) ?record (SAMPLE(?f) AS ?frame) WHERE {
  ?who rdfs:label "{{T}}"@ko .
  {
    ?st a tric:ReviewItem ; tric:wornBy ?who ; tric:object ?item ; tric:subject ?scene .
    OPTIONAL { ?st tric:color ?c0 }
  BIND (COALESCE(?c0, "") AS ?c)
    OPTIONAL { ?st tric:evidenceImage ?f }
  } UNION {
    ?who ekc:wears ?item .
    ?ns tric:subject ?who ; tric:predicate ekc:wears ; tric:object ?item .
    OPTIONAL { ?ns tric:observation ?q }
    BIND (COALESCE(?q, "근거가 말함") AS ?nq)
    BIND ("" AS ?c)
  }
  ?item tric:subclassName ?kind .
  OPTIONAL { ?item tric:aksUrl ?record }
}
GROUP BY ?item ?kind ?record
ORDER BY DESC(?seenInScenes) ?item"""},
    {"id": "ritual-items", "group": "draw", "title": "이 의례 장면에는 무엇이 나오나", "slot": "의례", "sample": "교배례",
     "ask": "{t} 장면에 나오는 것은?", "rels": ["depicts", "depicts"], "extra": ["색"],
     "note": "그 의례를 묘사한 씬들에 함께 나온 사람, 복식, 물품, 장소를 종류별로 모읍니다. 여러 씬에 나올수록 그 의례에 자주 나오는 것입니다.",
     "query": """# 그 의례를 묘사한 씬들이 함께 묘사한 요소
SELECT ?item ?kind (COUNT(DISTINCT ?scene) AS ?scenes) (GROUP_CONCAT(DISTINCT ?c; separator=" · ") AS ?colors) (SAMPLE(?f) AS ?frame) WHERE {
  ?ritual rdfs:label "{{T}}"@ko .
  ?scene ekc:depicts ?ritual .
  ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?item .
  FILTER (?item != ?ritual)
  ?item tric:subclassName ?kind ; tric:class ?class .
  OPTIONAL { ?st tric:color ?c0 }
  BIND (COALESCE(?c0, "") AS ?c)
  OPTIONAL { ?st tric:evidenceImage ?f }
}
GROUP BY ?item ?kind ?class
ORDER BY ?class ?kind DESC(?scenes) ?item"""},
    {"id": "item-look", "group": "draw", "title": "이 물건은 어떤 색으로, 누가, 어느 장면에", "slot": "요소", "sample": "활옷",
     "ask": "{t}의 색, 입거나 쓰는 사람, 나오는 장면은?", "rels": ["depicts", "hasPart"], "extra": ["입은 신분", "색"],
     "note": "요소 하나가 나온 씬마다 색, 입은 신분, LLM이 화면에서 본 것, 프레임을 보여 줍니다.",
     "query": """# 요소 하나가 나온 씬마다: 저작 · 색 · 입은 신분 · 관찰 · 프레임
SELECT ?scene ?work (GROUP_CONCAT(DISTINCT ?c; separator=" · ") AS ?colors) (GROUP_CONCAT(DISTINCT ?wl; separator=" · ") AS ?wornBy)
       ?observation (SAMPLE(?f) AS ?frame) WHERE {
  ?item rdfs:label "{{T}}"@ko .
  ?st a tric:ReviewItem ; tric:object ?item ; tric:subject ?scene .
  ?w dcterms:hasPart ?scene ; rdfs:label ?work .
  OPTIONAL { ?st tric:observation ?observation }
  OPTIONAL { ?st tric:color ?c0 }
  BIND (COALESCE(?c0, "") AS ?c)
  OPTIONAL { ?st tric:wornBy ?wb . OPTIONAL { ?wb rdfs:label ?wn } }
  BIND (COALESCE(?wn, STR(?wb), "") AS ?wl)
  OPTIONAL { ?st tric:evidenceImage ?f }
}
GROUP BY ?scene ?work ?observation
ORDER BY ?work ?scene"""},
    {"id": "find-video", "group": "draw", "title": "참고할 영상 장면 찾기", "slot": "요소", "sample": "활옷",
     "ask": "{t}{이/가} 나오는 영상과 그 시각(몇 분 몇 초)은?", "rels": ["depicts", "hasPart", "hasPart"], "extra": [],
     "note": "요소를 묘사한 씬의 프레임 타임코드와 그 영상의 주소를 보여 줍니다. 유튜브 영상이면 그 시각으로 바로 여는 링크가 됩니다.",
     "query": """# 요소가 보이는 프레임의 타임코드와 그 영상의 주소
SELECT ?work ?video ?timecode ?frame ?scene WHERE {
  ?item rdfs:label "{{T}}"@ko .
  ?st a tric:ReviewItem ; tric:object ?item ; tric:subject ?scene ; tric:evidenceImage ?frame .
  ?frame tric:timecode ?timecode .
  ?w dcterms:hasPart ?scene ; rdfs:label ?work .
  OPTIONAL { ?w tric:url ?video }
}
ORDER BY ?work ?timecode"""},
    {"id": "ritual-dress", "group": "draw", "title": "의례에 입는 옷과 입는 사람(근거)", "slot": "", "sample": "",
     "ask": "의례마다 입는 복장 · 복식과 그것을 입는 사람, 그 근거는?", "rels": ["isWornIn", "wears"], "extra": [], "norm": True,
     "note": "근거 글이 말하거나 사람이 노드 화면에서 이은 규범 관계(입는 의례 isWornIn)입니다. 그 옷을 입는 신분 · 역할(입음 wears)과 "
             "근거 글귀를 함께 보입니다. 장면에서 본 것은 ‘이 의례에서 누가 무엇을 입나, 그 근거는’에 있습니다.",
     "query": """# 규범: 복장 · 복식 -> 입는 의례(ekc:isWornIn), 그 옷을 입는 신분 · 역할(ekc:wears), 근거 글귀와 검증
SELECT ?ritual ?clothing ?kind (GROUP_CONCAT(DISTINCT ?wl; separator=" · ") AS ?wearers) ?quote ?source ?verification WHERE {
  ?st a tric:Statement ; tric:predicate ekc:isWornIn ; tric:subject ?clothing ; tric:object ?ritual .
  ?clothing tric:subclassName ?kind .
  OPTIONAL { ?st tric:observation ?quote }
  OPTIONAL { ?st tric:sourceInput ?source }
  OPTIONAL { ?st tric:verification ?verification }
  OPTIONAL { ?who ekc:wears ?clothing ; rdfs:label ?wl0 }
  BIND (COALESCE(?wl0, "") AS ?wl)
}
GROUP BY ?ritual ?clothing ?kind ?quote ?source ?verification
ORDER BY ?ritual ?clothing"""},
    {"id": "ritual-order", "group": "draw", "title": "의례의 차례와 참여하는 사람", "slot": "", "sample": "",
     "ask": "의례의 차례와 참여하는 사람은?", "rels": ["isNextInSequenceTo", "participatesIn"], "extra": [], "norm": True,
     "note": "근거 자료(글, 반차도)에서 읽어 온 규범 관계입니다. 장면에서는 규범 관계를 만들지 않습니다.",
     "query": """# 다음 차례(edm:isNextInSequenceTo: A가 B 다음) · 참여(ekc:participatesIn)와 그 근거가 된 글귀
SELECT ?a ?relation ?b ?quote ?source WHERE {
  ?st a tric:Statement ; tric:predicate ?relation ; tric:subject ?a ; tric:object ?b .
  FILTER (?relation IN (edm:isNextInSequenceTo, ekc:participatesIn))
  OPTIONAL { ?st tric:observation ?quote }
  OPTIONAL { ?st tric:sourceInput ?source }
}
ORDER BY ?relation ?a"""},
    {"id": "goes-with", "group": "draw", "title": "함께 놓이는 것", "slot": "", "sample": "",
     "ask": "함께 놓이거나 짝을 이루는 것은?", "rels": ["goesWith"], "extra": ["속한 것"], "norm": True,
     "note": "근거가 말하는 짝(함께 놓임 goesWith)과 장면에서 본 ‘속한 것’(예: 초례상에 놓인 것)을 함께 보여 줍니다.",
     "query": """# 규범: ekc:goesWith · 장면에서 본 것: depicts의 '속한 것' 칸(tric:partOfInScene)
SELECT ?a ?how ?b ?quote ?scene WHERE {
  {
    ?st a tric:Statement ; tric:predicate ekc:goesWith ; tric:subject ?a ; tric:object ?b .
    OPTIONAL { ?st tric:observation ?quote }
    BIND ("규범: 함께 놓임" AS ?how)
  } UNION {
    ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?a ; tric:partOfInScene ?b .
    FILTER (isIRI(?b))
    BIND ("장면에서 봄: 속한 것" AS ?how)
  }
}
ORDER BY ?how ?b ?a"""},
    {"id": "evidence", "group": "check", "title": "근거가 있는 요소와 없는 요소", "slot": "", "sample": "",
     "ask": "AKS 근거가 있는 요소와 없는 요소는?", "rels": ["depicts"], "extra": [],
     "note": "근거가 없는 것이 위에 옵니다. evidenceStatus가 ‘사람 확인’이면 사람이 근거를 고르거나 붙인 것입니다.",
     "query": """# 씬이 묘사한 요소마다 AKS 레코드가 있는가(없는 것을 앞에, 여러 씬에 나오는 것을 앞에)
SELECT ?item ?kind ?status (COUNT(DISTINCT ?scene) AS ?scenes) ?db ?record ?evidenceStatus WHERE {
  ?scene ekc:depicts ?item .
  ?item tric:subclassName ?kind ; tric:status ?status .
  OPTIONAL { ?item tric:aksUrl ?record ; tric:aksDb ?db }
  OPTIONAL { ?item tric:evidenceStatus ?evidenceStatus }
}
GROUP BY ?item ?kind ?status ?db ?record ?evidenceStatus
ORDER BY BOUND(?record) DESC(?scenes) ?kind"""},
    {"id": "missing", "group": "check", "title": "재현물이 놓친 것", "slot": "", "sample": "",
     "ask": "의례 장면에 있어야 하는데 보이지 않는 것은?", "rels": ["depicts"], "extra": ["누락"],
     "note": "LLM이 의례를 알아보며 있어야 하는데 화면에 보이지 않는다고 적은 것(누락 칸)입니다. 사람이 검수에서 가립니다.",
     "query": """# 의례를 묘사한 검수 항목에 달린 누락(tric:missing)
SELECT ?scene ?ritual ?missing ?judgement (SAMPLE(?f) AS ?frame) WHERE {
  ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?ritual ; tric:missing ?missing .
  OPTIONAL { ?st tric:judgement ?judgement }
  OPTIONAL { ?st tric:evidenceImage ?f }
}
GROUP BY ?scene ?ritual ?missing ?judgement
ORDER BY ?scene ?ritual"""},
    {"id": "shared", "group": "check", "title": "여러 작품에 공통으로 나오는 요소", "slot": "", "sample": "",
     "ask": "서로 다른 작품에 공통으로 나오는 요소는?", "rels": ["depicts", "hasPart"], "extra": [],
     "note": "재현 행사와 사극처럼 성격이 다른 작품에 함께 나오는 요소일수록 그 주제에 두루 나오는 것입니다.",
     "query": """# 둘 이상의 저작에서 묘사된 정식 노드(저작이 많은 것을 앞에)
SELECT ?item ?kind (COUNT(DISTINCT ?w) AS ?works) (COUNT(DISTINCT ?scene) AS ?scenes)
       (GROUP_CONCAT(DISTINCT STR(?topic); separator=", ") AS ?topics) WHERE {
  ?w dcterms:hasPart ?scene .
  ?scene ekc:depicts ?item .
  OPTIONAL { ?scene tric:topic ?topic }
  ?item tric:subclassName ?kind ; tric:status "정식" .
}
GROUP BY ?item ?kind
HAVING (COUNT(DISTINCT ?w) > 1)
ORDER BY DESC(?works) DESC(?scenes) ?item"""},
    {"id": "verified", "group": "check", "title": "사람이 검수를 마친 것만", "slot": "", "sample": "",
     "ask": "사람이 판정을 마친 항목은?", "rels": ["depicts"], "extra": ["판정"],
     "note": "검증이 인간 확인이나 인간 수정인 검수 항목만 보여 줍니다. 판정은 저장한 뒤 그래프 파일에 반영되면 여기에 나옵니다.",
     "query": """# 사람이 판정한 검수 항목(검증 = 인간 확인 · 인간 수정)과 그 판정 · 근거
SELECT ?scene ?item ?kind ?judgement ?verification ?record (SAMPLE(?f) AS ?frame) WHERE {
  ?st a tric:ReviewItem ; tric:subject ?scene ; tric:object ?item ; tric:verification ?verification ; tric:judgement ?judgement .
  FILTER (?verification IN ("인간 확인", "인간 수정"))
  ?item tric:subclassName ?kind .
  OPTIONAL { ?st tric:evidence ?record }
  OPTIONAL { ?st tric:evidenceImage ?f }
}
GROUP BY ?scene ?item ?kind ?judgement ?verification ?record
ORDER BY ?scene ?item"""},
    {"id": "scene-graph", "group": "graph", "title": "이 장면의 그래프", "slot": "장면", "sample": "W01-K01",
     "ask": "장면 {t}에 포함된 관계와 양쪽 노드는?", "rels": ["hasPart", "depicts"], "extra": ["층", "판정"],
     "note": "그 장면에서 나온 관계와, 규범, 장소 계층, 사료 기준의 관계 가운데 "
             "양쪽 노드가 모두 그 장면에 포함된 것을 보여 줍니다. 관계마다 붙은 tric:inScene으로 거릅니다. 같은 노드가 여러 장면에 포함될 수 있습니다. "
             "시각화에서 장면을 고른 것, 내려받기의 장면별/과 같은 범위입니다.",
     "query": """# 장면 덩어리: tric:inScene이 이 장면인 관계(Statement)와 양쪽 노드
SELECT ?from ?rel ?to ?layer ?judgement ?verification WHERE {
  ?scene tric:id "{{T}}" .
  ?st tric:inScene ?scene ; tric:subject ?from ; tric:predicate ?rel ; tric:object ?to .
  OPTIONAL { ?st tric:layer ?layer }
  OPTIONAL { ?st tric:judgement ?judgement }
  OPTIONAL { ?st tric:verification ?verification }
}
ORDER BY ?layer ?rel ?from ?to"""},
    {"id": "count-kinds", "group": "graph", "title": "종류별 노드 수", "slot": "", "sample": "",
     "ask": "종류별 노드 수는?", "rels": [], "extra": [],
     "note": "저작, 씬, 프레임을 뺀 지식 노드를 상위 클래스와 하위 클래스별로 셉니다. 제안 노드는 따로 셉니다.",
     "query": """SELECT ?class ?subclass (SUM(IF(?status = "정식", 1, 0)) AS ?nodes) (SUM(IF(?status = "제안", 1, 0)) AS ?proposed) WHERE {
  ?n tric:class ?class ; tric:subclass ?code ; tric:subclassName ?subclass ; tric:status ?status .
  FILTER (?code NOT IN ("work", "scene", "frame"))
}
GROUP BY ?class ?subclass
ORDER BY ?class ?subclass"""},
    {"id": "count-db", "group": "graph", "title": "AKS DB별 레코드 수", "slot": "", "sample": "",
     "ask": "AKS DB별로 참조한 레코드 수는?", "rels": [], "extra": [],
     "note": "저작, 씬, 프레임을 뺀 정식 노드가 참조한 AKS DB마다 레코드 수를 셉니다.",
     "query": """SELECT ?db (COUNT(DISTINCT ?record) AS ?records) WHERE {
  ?n tric:aksDb ?db ; tric:aksUrl ?record ; tric:status "정식" ; tric:subclass ?code .
  FILTER (?code NOT IN ("work", "scene", "frame"))
}
GROUP BY ?db
ORDER BY DESC(?records)"""},
    {"id": "proposals", "group": "graph", "title": "제안 노드와 그 까닭", "slot": "", "sample": "",
     "ask": "사전에 없어 새로 제안된 노드는?", "rels": ["depicts"], "extra": [],
     "note": "분석할 때 닫힌 선택지에 맞는 것이 없어 제안으로 들어온 노드와, 그 노드를 묘사한 씬의 수입니다.",
     "query": """SELECT ?item ?kind (COUNT(DISTINCT ?scene) AS ?scenes) ?reason WHERE {
  ?item tric:status "제안" ; tric:subclassName ?kind .
  OPTIONAL { ?item tric:proposalReason ?reason }
  OPTIONAL { ?scene ekc:depicts ?item }
}
GROUP BY ?item ?kind ?reason
ORDER BY DESC(?scenes) ?kind"""},
    {"id": "progress", "group": "graph", "title": "검수 진행", "slot": "", "sample": "",
     "ask": "씬별 검수 진행 상황은?", "rels": ["depicts"], "extra": ["판정"],
     "note": "씬마다 검수 항목 수와 사람이 단 판정 수를 셉니다. 인물, 단체, 사건, 고유 장소의 맞는 대상과 다른 대상은 일치와 차이로 셉니다.",
     "query": """SELECT ?scene (COUNT(?st) AS ?items) (COUNT(?j) AS ?judged)
       (SUM(IF(COALESCE(?j, "") = "일치", 1, 0)) AS ?match) (SUM(IF(COALESCE(?j, "") = "차이", 1, 0)) AS ?differ)
       (SUM(IF(COALESCE(?j, "") = "근거 없음", 1, 0)) AS ?noEvidence)
       (SUM(IF(COALESCE(?j, "") = "요소가 틀림", 1, 0)) AS ?wrongElement) WHERE {
  ?st a tric:ReviewItem ; tric:subject ?scene .
  OPTIONAL { ?st tric:judgement ?j }
}
GROUP BY ?scene
ORDER BY ?scene"""},
    {"id": "by-name", "group": "graph", "title": "이름으로 노드 찾기", "slot": "요소", "sample": "활옷",
     "ask": "{t}{이라는/라는} 이름의 노드는?", "rels": [], "extra": [],
     "note": "이름(rdfs:label)과 다른 이름(skos:altLabel)에는 언어 태그 @ko가 붙어 있습니다. 같은 이름을 찾을 때는 \"활옷\"@ko처럼 쓰거나 "
             "STR(?l)로 비교하세요. 그냥 \"활옷\"이라고 쓰면 결과가 0행입니다.",
     "query": """SELECT ?item ?kind ?status ?record WHERE {
  { ?item rdfs:label "{{T}}"@ko } UNION { ?item skos:altLabel "{{T}}"@ko }
  ?item tric:subclassName ?kind .
  OPTIONAL { ?item tric:status ?status }
  OPTIONAL { ?item tric:aksUrl ?record }
}"""},
    {"id": "pictures", "group": "graph", "title": "그림을 이은 노드", "slot": "", "sample": "",
     "ask": "근거 그림을 이은 노드와 그 그림은?", "rels": [], "extra": [],
     "note": "관리자가 노드 화면에서 이은 근거 그림입니다. foaf:depiction은 꾸러미 안의 그림이고, "
             "tric:imageAt은 재배포가 허락되지 않아 꾸러미에 넣지 않은 그림의 주소입니다. 이용 조건은 그림의 dcterms:rights에 있습니다.",
     "query": """SELECT ?item ?kind ?image ?inBundle ?rights WHERE {
  { ?item foaf:depiction ?image . BIND("실물" AS ?inBundle) }
  UNION { ?item tric:imageAt ?image . BIND("주소만" AS ?inBundle) }
  ?item tric:subclassName ?kind .
  OPTIONAL { ?image dcterms:rights ?rights }
}
ORDER BY ?item"""},
]

SLOT = "{{T}}"


def fill(query: str, value: str) -> str:
    """질의 틀의 대상 자리({{T}})에 이름을 넣는다. 글자 리터럴 안에 들어가므로 따옴표 · 역슬래시를 이스케이프하고 줄 바꿈은 뺀다."""
    v = "".join(ch for ch in (value or "") if ch >= " ")[:100].replace("\\", "\\\\").replace('"', '\\"')
    return query.replace(SLOT, v)


# 시험 · 옛 이름: 대상 자리를 본보기 값으로 채운 질의 목록
EXAMPLES = [{"title": q["title"], "query": fill(q["query"], q["sample"])} for q in QUESTIONS]

PREFIX_TEXT = SPARQL_PREFIXES
