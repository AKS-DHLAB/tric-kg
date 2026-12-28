# tric-kg

사료와 한국학중앙연구원(AKS) 자료에 근거해 전통문화 지식그래프를 만드는 웹 시스템입니다. LLM 에이전트가 의궤 원문을 읽고 사람, 물건, 장소, 의례와 그 관계를 미리 적어 두면, 사람이 원문과 비교해 하나씩 정합니다. 서로 다른 두 사람이 확인을 마친 장면만 골든 셋(기준으로 삼는 정답 자료)이 됩니다.

전통문화유산 애니메이션 제작에 쓸 지식그래프를 만드는 TRIC 과제에서 개발했습니다.

- 지금 판: v0.17.4 (2026-12-28)
- 개발 기간: 2026년 11월부터
- 바뀐 것: [CHANGELOG.md](CHANGELOG.md)

## 하는 일

| 기능 | 내용 |
|---|---|
| 할 일 | 사람이 정할 항목을 일하는 차례대로 한 표에 둠. 먼저 정할 것이 남은 항목은 잠김 |
| 결정 화면 | 물음 하나마다 원문, 근거, 국역을 한 화면에 보임. LLM의 답은 눌러야 열리는 힌트에 있음 |
| 두 사람 승인 | 사료 기준과 씬은 서로 다른 두 사람이 따로 승인해야 받아들여짐. 내용이 바뀌면 승인이 풀림 |
| 2차 판정 | 1차 판정을 다른 사람이 카드로 하나씩 다시 봄 |
| 근거 등급 | 진술마다 근거 등급을 적는 칸. 계산하는 규칙은 싣지 않음 |
| 내보내기 | 골든 셋을 CSV, RDF(Turtle), 온톨로지(OWL), 인터넷 없이 열리는 시각화 HTML로 내려받음 |
| 질의 | 웹에서 SPARQL로 지식그래프에 물음 |

## 만든 방법

- Python 3.12, 표준 라이브러리의 HTTP 서버, SQLite, rdflib. 웹 프레임워크와 외부 데이터베이스를 쓰지 않습니다.
- 클래스와 관계의 이름은 한국학중앙연구원의 EKC 데이터 모델 EKC 2025 [v2025.1.17](DOI 10.5281/zenodo.19737358, `ekc:` = `http://dh.aks.ac.kr/ontologies/ekc#`)을 따릅니다.
- 판정 규칙은 이윤서가 방향과 주요 규칙을 정하고 이시헌과 함께 설계한 「TRIC 판정 기준표」를 따릅니다.
- 새 웹 안에서는 LLM을 부르지 않습니다. 에이전트가 미리 만든 초안을 묶음 파일로 넣고, 정하는 것은 사람입니다.

| 폴더 | 내용 |
|---|---|
| `pipeline/` | 자료 적재, 판정 기록, 내보내기. 등급을 매기는 자리는 `grade.py` |
| `server/` | 웹 화면과 안내 글. 새 웹은 `site.py`, 앞선 웹은 `app.py` |
| `schema/` | 스키마, 판정 항목의 이름, 온톨로지 |

## 실행

[uv](https://docs.astral.sh/uv/)가 있어야 합니다.

```sh
uv sync
cp config.example.toml config.toml
uv run tric key <이름>            # 접근 키 발급(터미널에서만)
uv run tric site --port 8762      # http://127.0.0.1:8762/
```

자료가 없으면 빈 웹이 뜹니다. 의궤 원문과 사전 덤프는 `uv run tric load`로, 에이전트의 초안 묶음은 `uv run tric batch`로 넣습니다.

영상 장면을 사료와 비교하는 앞선 웹(v0.13.0까지)도 들어 있고, `uv run tric serve`로 띄웁니다. 이 웹에서 LLM을 부르는 방법은 `config.toml`의 `[llm] route`로 고릅니다. `subscription`은 `claude -p`를 부르고, `key`는 저장소 맨 위의 `key` 파일에서 API 키를 읽습니다.

RDF 이름(IRI)은 `http://localhost:<port>/` 아래에 만듭니다. 다른 주소를 쓰려면 `[server] site`에 적으세요.

## 들어 있지 않은 것

이 저장소는 개발 저장소에서 공개할 수 있는 코드만 걸러 보관하는 곳입니다. 개발 저장소에는 과제 자료와 작업 기록처럼 공개하기 어려운 파일이 많아 그대로 공유할 수 없습니다. 그래서 v0.17.4의 코드만 있습니다.

의궤 원문 자료, 국역, AKS 사전 덤프, 골든 셋을 비롯한 결과물은 이 저장소에 없습니다. 앞선 웹의 시연 영상, 따라 하기 자료, 도움말 그림도 뺐습니다.

판정 기준표와 그 규칙도 싣지 않았습니다. 규칙이 있던 자리(`pipeline/grade.py`, `pull.py`, `clash.py`, `golden.py`)는 비어 있어 모든 진술의 근거 등급이 "해당 없음"으로 나오고, 층과 장면 칸, 자료 종류의 이름은 `층1`, `칸1` 같은 자리표시입니다. 자기 규칙과 이름을 넣어 쓸 수 있습니다.

## 인용

이 소프트웨어를 쓰거나 언급할 때에는 아래와 같이 인용해 주세요. 같은 내용이 [CITATION.cff](CITATION.cff)에 있습니다.

> Lee, S., Lee, Y., & Jeon, Y. (2026). *TRIC-KG: A Human-in-the-Loop Web System for Building Source-Grounded Knowledge Graphs of Korean Cultural Heritage* (Version 0.17.4) [Computer software]. https://github.com/AKS-DHLAB/tric-kg

```bibtex
@software{lee_lee_jeon_tric_kg_2026,
  author  = {Lee, Siheon and Lee, Yunseo and Jeon, Yunu},
  title   = {{TRIC-KG: A Human-in-the-Loop Web System for Building Source-Grounded Knowledge Graphs of Korean Cultural Heritage}},
  version = {0.17.4},
  year    = {2026},
  url     = {https://github.com/AKS-DHLAB/tric-kg}
}
```

## 연구진

한국학중앙연구원 디지털인문학연구소. 과제: 전통문화유산 애니메이션 활용을 위한 한국 전통문화유산 데이터 조사·정리(2026)

| 이름 | 역할 | 맡은 일 |
|---|---|---|
| 김병준 (Byungjun Kim) | 연구책임자 | 연구 방향 설정, 학술적 검토와 품질 관리 |
| 김바로 (Ba-ro Kim) | 공동연구원 | 연구 방향 설정, 학술적 검토와 품질 관리 |
| 이윤서 (Yunseo Lee) | 박사과정 연구보조원 | 실무 총괄, 판정 기준표의 방향 설정과 주요 규칙 결정, 지식그래프 설계, 화면 개선 제안, 자료 판정 |
| 이시헌 (Siheon Lee) | 석사과정 연구보조원 | 웹 시스템 설계와 개발 책임, 판정 기준표와 지식그래프 설계, 자료 판정 |
| 전윤우 (Yunu Jeon) | 석사과정 연구보조원 | 한국학중앙연구원 데이터베이스 조사, 수집 및 정제, 자료 판정, 화면 개선 제안 |

설계와 결정은 연구진이 했고, 코드는 AI 코딩 도구 Claude Code(Anthropic)를 써서 작성했습니다.

## 라이선스

라이선스는 정하는 중이며, 그때까지 모든 권리를 보유합니다.
