# tric-kg

사료와 한국학중앙연구원(AKS) 자료에 근거해 전통문화 지식그래프(CSV, RDF)를 만들고, 영상 장면을 그 근거와 비교해 사람이 검수하는 파이프라인과 웹입니다.

## 필요한 것

- Python 3.12 이상과 [uv](https://docs.astral.sh/uv/)
- LLM 단계를 돌리려면 `claude` CLI 또는 Anthropic API 키

## 실행

```sh
uv sync
cp config.example.toml config.toml
uv run tric key <이름>    # 접근 키 발급
uv run tric serve         # http://127.0.0.1:8760/
```

LLM을 부르는 방법은 `config.toml`의 `[llm] route`로 고릅니다. `subscription`은 `claude -p`를 부르고, `key`는 저장소 맨 위의 `key` 파일에서 API 키를 읽습니다.

RDF 이름(IRI)은 `http://localhost:<port>/` 아래에 만듭니다. 다른 주소를 쓰려면 `[server] site`에 적으세요.

클래스와 관계의 이름은 한국학중앙연구원의 EKC 데이터 모델 EKC 2025 [v2025.1.17](DOI 10.5281/zenodo.19737358, `ekc:` = `http://dh.aks.ac.kr/ontologies/ekc#`)을 따릅니다. 앞 판(EKC 1.1)으로 만든 자료는 `uv run tric migrate ekc2025`로 옮깁니다(쓰기 전에 전체 백업을 뜹니다).

입력 자료, AKS 사전 덤프와 검색 색인, 생성된 결과물은 들어 있지 않습니다.
