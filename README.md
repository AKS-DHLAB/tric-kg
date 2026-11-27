# tric-kg

영상 장면에 보이는 전통문화 요소를 지식그래프(CSV · RDF)로 만들고 사람이 검수하는 파이프라인과 웹.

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

LLM을 부르는 길은 `config.toml`의 `[llm] route`로 고른다. `subscription`은 `claude -p`를 부르고, `key`는 저장소 맨 위의 `key` 파일에서 API 키를 읽는다.

RDF 이름은 `http://localhost:<port>/` 아래로 짓는다. 다른 주소를 쓰려면 `[server] site`에 적는다.

들어 있지 않은 것: 입력 자료, AKS 사전 덤프와 그 검색 색인, 만들어진 결과물.
