"""명령 하나로 돈다(설계 명세 4절의 넷째 원칙). 차후에 웹의 실행 버튼은 `tric run`을 부르기만 한다.

  uv run tric run 표준입력/S1-01      입력 폴더 하나를 1~5단계 끝까지
  uv run tric run 올린입력/S1-09 --keep   사람 칸 · 쓰임만 고친 때: 앞서 식별한 요소를 그대로(LLM 없음)
  uv run tric all                     표준입력/ · 올린입력/의 모든 입력(근거 입력 먼저, 장면은 2단계를 나란히)
  uv run tric stage 3 S1-01           한 단계만 다시(1 2 3 4 5, E3의 OCR은 2)
  uv run tric status                  입력마다 어느 단계까지 했나
  uv run tric norm [E4-01]            근거에서 규범 관계(반차도 덤프 + E4 글). 그다음 tric stage 5
  uv run tric scout 3                 영상에서 씬 찾기(결정 45): 웹에서 넣은 찾기 3번을 돌린다
  uv run tric scout --url <유튜브 주소> --topic "사가 혼례"   명령줄에서 새로 찾기(--start · --end · --hint)
  uv run tric serve                   로컬 서버(127.0.0.1)
  uv run tric key <이름>              접근 키 발급(터미널에서만, 키는 한 번만 보임) · --list · --revoke <이름>
  uv run tric index                   덤프 검색 색인 짓기(index/search.sqlite)
  uv run tric search 화관 --limit 3   덤프 표제어 + 기존 노드 찾기
  uv run tric search-server           덤프 검색 HTTP API(127.0.0.1:8762, 읽기만)
  uv run tric exemplar add <글.json> --by Claude    모범 예시 넣기(승인 대기, v0.5.0) · list · show M1-01
  uv run tric exemplar link S1-04 M1-01 --conf 추정 재현 장면을 모범 예시에 잇기(--remove로 떼기). 그다음 tric stage 5
  uv run tric node add --name 문정전 --sub 전각 --url <AKS 주소> --within L30 --type L04   사람이 노드 만들기
  uv run tric node promote L05 --url <AKS 주소>     제안 노드를 근거를 골라 정식 노드로(--input E4-01 · --exemplar M1-01 --no 1)
  uv run tric seed places <씨앗.json> [--dry]       공간 씨앗 넣기(주소를 열어 표제어 확인) · seed rituals <씨앗.json>
  uv run tric migrate v050 [--dry]                  등록부를 스키마 판 3으로(신분 -> 역할, 월대 -> 장소 유형, 칸 이름)
  uv run tric backup [--why 까닭] · backup list     전체 백업(보관/백업/, v0.7.0) · 백업 목록
  uv run tric reset --yes                           전체 초기화(먼저 백업). 서버가 떠 있으면 웹의 현황 > 데이터에서 한다
  uv run tric restore <백업 파일 이름> --yes          백업으로 되돌리기(지금 것을 먼저 백업). 그다음 tric stage 5
"""
from __future__ import annotations

import argparse
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .common import DATA, INPUTS, ROOT, cut_dir, read_json

STAGES: dict = {}


def _load_stages() -> None:
    """단계 모듈은 단계를 돌릴 때만 읽는다(key · search · status가 단계 모듈의 상태에 기대지 않게)."""
    global s1_register, s2_identify, s3_match, s4_evidence, s5_output, s6_norm
    from . import s1_register, s2_identify, s3_match, s4_evidence, s5_output, s6_norm
    STAGES.update({1: s1_register.run, 2: s2_identify.run, 3: s3_match.run, 4: s4_evidence.run})


def _resolve_input(arg: str) -> Path:
    p = Path(arg)
    if not p.is_absolute():
        p = (Path.cwd() / p) if (Path.cwd() / p).exists() else ROOT / arg
    if not (p / "meta.json").exists() and (INPUTS / arg / "meta.json").exists():
        p = INPUTS / arg
    if not (p / "meta.json").exists():
        raise SystemExit(f"입력 폴더가 아니다(meta.json 없음): {arg}")
    return p


def run_one(src: Path, final: bool = True, keep: bool = False) -> str:
    """keep: 사람 칸 · 쓰임만 고친 때. 앞서 지은 2 · 3단계 결과가 있으면 요소를 다시 식별 · 매칭하지 않고(LLM 없음)
    3단계의 사람 칸만 다시 지은 뒤 4 · 5단계. 결과가 없으면(처음 대상이 된 자료) 2단계부터 돈다."""
    _load_stages()
    iid = s1_register.stage_input(src)
    reg = s1_register.run(iid)
    if not reg["graph"]:
        s4_evidence.run(iid)  # 근거 입력의 주소를 열어 확인
        if reg["kind"] == "E3":
            s2_identify.run(iid)
        if reg["kind"] == "E4":  # 글에서 규범 관계(결정 70)
            s6_norm.run(iid)
            if final:
                _final(s5_output.run())
        return iid
    if keep and s3_match.can_keep(iid):
        s3_match.run(iid, keep_elements=True)
        s4_evidence.run(iid)
    else:
        for n in (2, 3, 4):
            STAGES[n](iid)
    if final:
        _final(s5_output.run(iid))
    return iid


def _final(report: dict) -> None:
    """5단계의 막는 점검이 실패하면 끝 코드 2(그래프 파일은 썼다). 웹 작업이 "끝"이 아니라 "실패"로 보이게."""
    if not report.get("ok", True):
        print("막는 점검에 오류가 있다(out/check.txt). 그래프 파일은 썼다.", file=sys.stderr)
        raise SystemExit(2)


def run_all(folders: list[Path], jobs: int) -> int:
    _load_stages()
    srcs = sorted((p.parent for folder in folders for p in folder.glob("*/meta.json")
                   if not p.parent.name.startswith(("_", "."))), key=lambda p: p.name)
    metas = {p: read_json(p / "meta.json") for p in srcs}
    srcs = [p for p in srcs if (metas[p] or {}).get("kind") != "M1"]  # 모범 예시는 분석하지 않는다(5단계가 읽음)
    evid = [p for p in srcs if not s1_register.is_target(metas[p])]
    scenes = [p for p in srcs if s1_register.is_target(metas[p])]
    failed = []
    # 근거 입력: 등록(E4 · E5는 4단계가 쓴다). E3의 OCR은 나란히
    def safe1(fn, x):  # 입력 하나의 등록 실패(meta 꼴 · 이미지 없음)가 나머지를 멈추지 않게. (됨, 값)
        try:
            return True, fn(x)
        except BaseException as e:  # noqa: BLE001
            traceback.print_exc()
            failed.append(f"{getattr(x, 'name', x)}: {getattr(fn, '__module__', '')} - {e}")
            return False, None

    ids = []
    for p in evid:
        ok, iid = safe1(s1_register.stage_input, p)
        if ok and safe1(s1_register.run, iid)[0]:
            ids.append(iid)
            safe1(s4_evidence.run, iid)  # 근거 입력의 주소를 열어 확인
    # 장면: 등록은 차례로(id), 2단계(LLM)는 나란히, 3 · 4단계는 차례로(노드 재사용 때문에)
    sids = []
    for p in scenes:
        ok, iid = safe1(s1_register.stage_input, p)
        if ok and safe1(s1_register.run, iid)[0]:
            sids.append(iid)
    e3 = [i for i in ids if (read_json(cut_dir(i) / "01_register.json") or {}).get("kind") == "E3"]

    def safe(fn, iid):
        try:
            fn(iid)
            return None
        except BaseException as e:  # noqa: BLE001 - 한 입력이 실패해도 나머지는 돈다
            traceback.print_exc()
            return f"{iid}: {fn.__module__} - {e}"

    with ThreadPoolExecutor(max_workers=jobs) as ex:
        for r in ex.map(lambda i: safe(s2_identify.run, i), sids + e3):
            if r:
                failed.append(r)
    bad = {f.split(":")[0] for f in failed}
    for iid in sids:
        if iid in bad:
            continue
        for fn in (s3_match.run, s4_evidence.run):
            r = safe(fn, iid)
            if r:
                failed.append(r)
                break
    # 규범 관계(근거에서, 결정 70): 씬이 노드를 세운 뒤에
    try:
        s6_norm.run()
    except BaseException as e:  # noqa: BLE001
        traceback.print_exc()
        failed.append(f"규범 관계: {e}")
    if not s5_output.run()["ok"]:
        failed.append("5단계: 막는 점검에 오류가 있다(out/check.txt)")
    if failed:
        print("\n실패한 입력:\n" + "\n".join(f"  {f}" for f in failed), file=sys.stderr)
        return 1
    return 0


def status() -> None:
    files = ["01_register.json", "02_elements.json", "03_match.json", "04_evidence.json", "05_nodes.csv"]
    alt = {"02_elements.json": "02_ocr.json", "04_evidence.json": "04_verify.json"}
    print(f"{'입력':8} {'종류':4} 1 2 3 4 5")
    for d in sorted(p for p in DATA.iterdir() if p.is_dir()) if DATA.exists() else []:
        reg = read_json(d / "01_register.json") or {}
        marks = []
        for f in files:
            if not reg.get("graph", True) and f in alt:
                f = alt[f]
            marks.append("o" if (d / f).exists() else ".")
        print(f"{d.name:8} {reg.get('kind', '?'):4} {' '.join(marks)}")


def _approvers() -> list[str]:
    from .common import config
    a = (config().get("server") or {}).get("exemplar_approvers", [])
    return [str(x) for x in a] if isinstance(a, list) else []


def _basis_from(args) -> dict:
    from .s4_evidence import Web, fetch_record
    if args.url:
        return {"kind": "aks", "rec": fetch_record(Web.fresh(), args.url)}
    if args.input:
        return {"kind": "input", "id": args.input}
    if args.exemplar:
        return {"kind": "exemplar", "id": args.exemplar, "no": args.no}
    raise SystemExit("근거를 준다: --url(AKS 레코드) · --input(근거 자료) · --exemplar와 --no(모범 예시의 사료)")


def v050_cmd(args) -> int:
    """v0.5.0의 명령줄 길: 에이전트가 서버에서 넣는 것(화정 본보기 · 씨앗 · 옮기기)도 이 길로 한다."""
    import json

    from . import exemplar, nodes
    if args.cmd == "migrate" and args.what == "ekc2025":   # v0.10.0(D-0020): EKC 1.1 -> EKC 2025. 쓰기 전에 전체 백업
        from . import migrate_ekc2025
        print("\n".join(migrate_ekc2025.run(dry=args.dry, by=args.by)))
        return 0
    if args.cmd == "migrate":
        try:
            log = nodes.migrate_v050(dry=args.dry)
        except nodes._DryRun as d:
            log = ["(시험: 쓰지 않음)"] + d.log
        print("\n".join(log))
        return 0
    if args.cmd == "seed":
        data = json.loads(Path(args.file).read_text(encoding="utf-8"))
        fn = nodes.seed_places if args.what == "places" else nodes.seed_rituals
        try:
            log = fn(data, by=args.by, dry=args.dry)
        except nodes._DryRun as d:
            log = ["(시험: 쓰지 않음)"] + d.log
        print("\n".join(log))
        return 0
    if args.cmd == "node":
        try:
            if args.what == "add":
                nid, c = nodes.create(args.by, args.name or "", args.sub or "", _basis_from(args), hanja=args.hanja,
                                      within=args.within, type_=args.type, broader=args.broader, period=args.period)
                print(f"만듦: {nodes.summary_line(c)} · 근거 {c['source'].get('url') or c['source'].get('db_label')}")
            elif args.what == "promote":
                if not args.args:
                    raise SystemExit("제안 노드 id를 준다")
                b4, af = nodes.promote_with_basis(args.args[0], args.by, _basis_from(args))
                print(f"정식으로: {nodes.summary_line(af)} · {af['status_note']}")
            else:  # link <노드> <관계> <끝> [--remove]
                if len(args.args) != 3:
                    raise SystemExit("node link <노드 id> <관계: ekc:isLocatedIn · dcterms:type · ekc:isKindOf · dcterms:hasPart> <끝 id>")
                nodes.edit_links(args.args[0], args.args[1], args.args[2], args.by, remove=args.remove)
                print("고침")
        except nodes.NodeError as e:
            raise SystemExit(str(e))
        return 0
    st = exemplar.default()
    try:
        if args.what in ("add", "edit"):
            if not args.args:
                raise SystemExit("글 파일(JSON: 화면의 칸과 같은 꼴)을 준다")
            data = json.loads(Path(args.args[-1]).read_text(encoding="utf-8"))
            exemplar.check_sources(data)
            xid, old, new = st.save(args.by, data, _approvers(), xid=args.args[0] if args.what == "edit" else None)
            print(f"{'고침' if old else '넣음'}: {xid} 「{new['title']}」 · 노드 {new['node_id']} · 판 {new['version']} · {st.state(xid)}")
            bad = [s for s in new["exemplar"]["sources"] if s.get("url") and not (s.get("checked") or {}).get("opened")]
            for s in bad:
                print(f"  사료 {s['no']}의 주소가 열리지 않았다: {s['url']}", file=sys.stderr)
        elif args.what == "list":
            states = st.states()
            for m in st.all():
                print(f"{m['id']} {m.get('node_id', '')} [{states.get(m['id'], exemplar.WAIT)}] {m['exemplar']['genre']} 「{m['title']}」")
        elif args.what == "show":
            m = st.get(args.args[0] if args.args else "")
            if not m:
                raise SystemExit("없는 모범 예시")
            print(json.dumps(m, ensure_ascii=False, indent=2))
            for ev in st.events(m["id"]):
                print(exemplar.history_line(ev))
        else:  # link <장면 입력 id> <모범 예시 id>
            if len(args.args) != 2:
                raise SystemExit("exemplar link <장면 입력 id> <모범 예시 id> [--conf 추정] [--remove]")
            old, new = exemplar.set_link(args.args[0], args.args[1], args.by, args.conf, args.note, remove=args.remove)
            print(("뗌" if args.remove else "이음") + f": {args.args[0]} -> {args.args[1]}. 그래프에 넣으려면 tric stage 5")
    except exemplar.ExemplarError as e:
        raise SystemExit(e.msg)
    return 0


def scout_cmd(args) -> int:
    """영상에서 씬 찾기. 번호만 주면 그 찾기를 돌리고, --url을 주면 살펴본 뒤 어림을 보이고 돌린다."""
    import os

    from . import scout
    store = scout.Store()
    n = args.n
    if args.url:
        vid = scout.video_id(args.url)
        if not vid:
            raise SystemExit("유튜브 영상 주소가 아니다")
        try:
            meta = scout.fetch_meta(vid)
            span = scout.check_span(meta["duration"], args.start, args.end)
        except scout.ScoutError as e:
            raise SystemExit(str(e))
        n = store.create(os.environ.get("TRIC_ALIAS") or "명령줄", vid, meta)
        topic = [t.strip() for t in args.topic.split(",") if t.strip()]
        store.update(n, lambda s: s.update({"span": list(span), "topic": topic, "hint": args.hint.strip()[:300]}))
        e = scout.estimate()
        print(f"{scout.tag(n)} 「{meta['title']}」 {scout.tc(meta['duration'])} · 볼 구간 {scout.tc(span[0])}~{scout.tc(span[1])}")
        print(f"어림: LLM {e['calls_min']}~{e['calls_max']}회 · {e['usd_min']:.2f}~{e['usd_max']:.2f}달러 · {e['remaining_text']}")
        if not e["allowed"]:
            raise SystemExit(e["why"])
    if n is None:
        raise SystemExit("찾기 번호나 --url이 필요하다")
    st = scout.run(n, store)
    for sc in st["scenes"]:
        print(f"K{sc['k']:02d} {scout.tc(sc['start'])}~{scout.tc(sc['end'])} {sc['title']}: "
              + ", ".join(scout.tc(f["t"]) for f in sc["frames"]))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="tric", description="TRIC 지식그래프 파이프라인")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("run", help="입력 폴더 하나를 1~5단계 끝까지")
    a.add_argument("input")
    a.add_argument("--keep", action="store_true",
                   help="사람 칸 · 쓰임만 고친 때: 2 · 3단계 결과가 있으면 요소를 다시 식별하지 않음(LLM 없음)")
    a = sub.add_parser("all", help="폴더 안의 모든 입력(기본: 표준입력/ + 올린입력/)")
    a.add_argument("folder", nargs="?")
    a.add_argument("--jobs", type=int, default=4, help="2단계(LLM)를 나란히 돌릴 수")
    a = sub.add_parser("stage", help="한 단계만")
    a.add_argument("n", type=int, choices=[1, 2, 3, 4, 5])
    a.add_argument("input_id", nargs="?")
    sub.add_parser("status", help="입력마다 어느 단계까지 했나")
    a = sub.add_parser("norm", help="근거에서 규범 관계 짓기(반차도 덤프 + E4 글, 결정 70). 5단계는 따로")
    a.add_argument("input_id", nargs="?", help="E4 입력 하나만")
    a = sub.add_parser("scout", help="영상에서 씬 찾기(결정 45). 번호를 주면 웹에서 넣은 찾기를, --url을 주면 새로")
    a.add_argument("n", nargs="?", type=int)
    a.add_argument("--url")
    a.add_argument("--topic", default="", help="주제(쉼표로 여럿)")
    a.add_argument("--start", default="")
    a.add_argument("--end", default="")
    a.add_argument("--hint", default="", help="짚은 지점 · 메모")
    a = sub.add_parser("serve", help="로컬 서버")
    a.add_argument("--port", type=int)
    a = sub.add_parser("key", help="접근 키 발급(터미널에서만) · 목록 · 폐기")
    a.add_argument("name", nargs="?", help="받는 사람의 이름(시스템 안의 별칭)")
    a.add_argument("--replace", action="store_true", help="같은 별칭이 있으면 새 키로 바꾼다(옛 키는 무효)")
    g = a.add_mutually_exclusive_group()
    g.add_argument("--list", action="store_true", help="별칭과 만든 때만 보인다")
    g.add_argument("--revoke", metavar="이름", help="그 별칭의 키를 없앤다")
    sub.add_parser("index", help="덤프 검색 색인 짓기(index/search.sqlite)")
    a = sub.add_parser("search", help="덤프 표제어 + 기존 노드 찾기")
    a.add_argument("q")
    a.add_argument("--db")
    a.add_argument("--limit", type=int, default=10)
    a.add_argument("--json", action="store_true")
    a = sub.add_parser("search-server", help="덤프 검색 HTTP API(127.0.0.1, 읽기만)")
    a.add_argument("--port", type=int, default=8762)
    a = sub.add_parser("exemplar", help="모범 예시(v0.5.0): add · list · show · link")
    a.add_argument("what", choices=["add", "edit", "list", "show", "link"])
    a.add_argument("args", nargs="*")
    a.add_argument("--by", default="Claude", help="기록에 남는 이름")
    a.add_argument("--conf", default="추정", help="잇기의 확신도")
    a.add_argument("--note", default="")
    a.add_argument("--remove", action="store_true")
    a = sub.add_parser("node", help="사람이 노드 만들기(add) · 제안을 근거로 정식으로(promote) · 잇기(link)")
    a.add_argument("what", choices=["add", "promote", "link"])
    a.add_argument("args", nargs="*")
    a.add_argument("--name")
    a.add_argument("--sub")
    a.add_argument("--hanja", default="")
    a.add_argument("--url", help="AKS 레코드 주소(열어서 표제어를 확인)")
    a.add_argument("--input", help="근거 자료 id")
    a.add_argument("--exemplar", help="모범 예시 id(--no와 함께: 사료 번호)")
    a.add_argument("--no", type=int)
    a.add_argument("--within", default="")
    a.add_argument("--type", default="")
    a.add_argument("--broader", default="")
    a.add_argument("--period", default="")
    a.add_argument("--by", default="Claude")
    a = sub.add_parser("seed", help="씨앗 넣기(공간 · 의례 나무)")
    a.add_argument("what", choices=["places", "rituals"])
    a.add_argument("file")
    a.add_argument("--dry", action="store_true")
    a.add_argument("--by", default="Claude")
    a = sub.add_parser("backup", help="전체 백업(v0.7.0) · backup list")
    a.add_argument("what", nargs="?", choices=["make", "list"], default="make")
    a.add_argument("--why", default="")
    a.add_argument("--by", default="명령줄")
    a = sub.add_parser("reset", help="전체 초기화(먼저 백업, v0.7.0)")
    a.add_argument("--yes", action="store_true")
    a.add_argument("--by", default="명령줄")
    a = sub.add_parser("restore", help="백업으로 되돌리기(지금 것을 먼저 백업, v0.7.0)")
    a.add_argument("name")
    a.add_argument("--yes", action="store_true")
    a.add_argument("--no-backup", action="store_true", help="되살리기 전 백업을 뜨지 않는다(견본의 매일 되살리기, v0.9.2: 지금 것은 버림)")
    a.add_argument("--by", default="명령줄")
    a = sub.add_parser("migrate", help="자료를 새 스키마 꼴로 옮기기")
    a.add_argument("what", choices=["v050", "ekc2025"])
    a.add_argument("--dry", action="store_true")
    a.add_argument("--by", default="명령줄")
    args = ap.parse_args(argv)

    if args.cmd == "run":
        run_one(_resolve_input(args.input), keep=args.keep)
    elif args.cmd == "all":
        folders = [Path(args.folder)] if args.folder else [INPUTS, ROOT / "올린입력"]
        return run_all([f for f in folders if f.exists()], args.jobs)
    elif args.cmd == "stage":
        _load_stages()
        if args.n == 5:
            if not s5_output.run(args.input_id)["ok"]:
                print("막는 점검에 오류가 있다(out/check.txt). 그래프 파일은 썼다.", file=sys.stderr)
                return 2
        else:
            if not args.input_id:
                raise SystemExit("입력 id가 필요하다(예: S1-01)")
            if args.n == 1 and not (cut_dir(args.input_id) / "input").exists():
                s1_register.stage_input(_resolve_input(args.input_id))
            elif args.n != 1 and not (cut_dir(args.input_id) / "01_register.json").exists():
                raise SystemExit(f"등록되지 않은 입력이다: {args.input_id}(먼저 1단계)")
            STAGES[args.n](args.input_id)
    elif args.cmd == "status":
        status()
    elif args.cmd == "norm":
        _load_stages()
        s6_norm.run(args.input_id)
    elif args.cmd == "scout":
        return scout_cmd(args)
    elif args.cmd == "serve":
        if args.port:  # RDF 주소의 바탕(http://localhost:<port>, D-0016)이 띄운 포트를 따르게. 작업의 하위 프로세스도 받는다
            import os
            os.environ["TRIC_PORT"] = str(args.port)
        from server.app import serve
        serve(args.port)
    elif args.cmd == "key":
        from server.auth import cli_key
        return cli_key(args.name, replace=args.replace, list_=args.list, revoke=args.revoke)
    elif args.cmd in ("exemplar", "node", "seed", "migrate"):
        return v050_cmd(args)
    elif args.cmd in ("backup", "reset", "restore"):
        return backup_cmd(args)
    elif args.cmd in ("index", "search", "search-server"):
        from . import search as dsearch
        if args.cmd == "index":
            return dsearch.cli(["index"])
        if args.cmd == "search":
            return dsearch.cli(["search", args.q, "--limit", str(args.limit)]
                               + (["--db", args.db] if args.db else []) + (["--json"] if args.json else []))
        return dsearch.cli(["serve", "--port", str(args.port)])
    return 0


def backup_cmd(args) -> int:
    """전체 백업 · 초기화 · 되살리기(v0.7.0). 서버가 떠 있을 때의 초기화 · 되살리기는 웹에서 한다(서버가 작업 목록을 들고 있다)."""
    from . import backup as B
    try:
        if args.cmd == "backup" and args.what == "list":
            for r in B.listing():
                print(f"{r['file']}  {r.get('at', '')[:16]}  {r.get('by', '')}  {B.human_size(r.get('bytes', 0))}  "
                      f"{r.get('why', '')}{'  (파일 없음)' if r['missing'] else ''}")
            return 0
        if args.cmd == "backup":
            r = B.make(args.by, args.why)
            print(f"백업: {B.backup_dir() / r['file']} · 파일 {r['files']}개 · {B.human_size(r['bytes'])} · {r['counts']}")
            return 0
        if not args.yes:
            raise SystemExit("되돌릴 수 없는 일이라 --yes를 붙여야 한다(먼저 백업은 한다)")
        import socket
        from .common import config
        port = int(config()["server"].get("port", 8760))
        with socket.socket() as so:
            so.settimeout(1)
            if so.connect_ex(("127.0.0.1", port)) == 0:  # 서버는 작업 목록을 들고 있으므로 명령줄로 바꾸면 어긋난다(v0.7.0 감사 10)
                raise SystemExit(f"서버가 떠 있다(127.0.0.1:{port}). 웹의 현황 > 데이터에서 하거나, 서버를 멈춘 뒤 다시 한다"
                                 "(systemd로 띄웠으면 systemctl --user stop <단위 이름>)")
        from server.changes import Changes
        from .common import var_dir
        if args.cmd == "reset":
            r = B.reset(args.by)
            Changes(var_dir()).add(args.by, "전체 초기화", "", f"백업 {r['file']} · 명령줄 · "
                                   + " · ".join(f"{k} {v}" for k, v in r["counts"].items()))
            print(f"초기화했다. 백업: {B.backup_dir() / r['file']}. 다음: uv run tric stage 5(빈 그래프) · 서버를 다시 띄운다")
        else:
            src, before = B.restore(args.name, args.by, keep_before=not args.no_backup)
            was = f"그 전 것은 백업 {before['file']}" if before else "그 전 것은 백업하지 않음(--no-backup)"
            Changes(var_dir()).add(args.by, "백업 되살림", "", f"{src['file']} · 명령줄 · {was}")
            print(f"되살렸다: {src['file']}({was}). 다음: uv run tric stage 5 · 서버를 다시 띄운다")
        return 0
    except B.BackupError as e:
        print(e.msg, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
