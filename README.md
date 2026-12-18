# mao-qa

MAO 프로젝트 모두가 함께 쓰는 외부 QA 저장소입니다. QA 세션은 회귀·통합·보안 테스트를 프로젝트 저장소가 아니라
여기에 둡니다. 테스트는 프로젝트를 자기 Docker 컨테이너에서 서버로 띄우고, 컨테이너 밖에서 **HTTP 요청으로만**
확인합니다. 프로젝트 코드를 import하지 않습니다.

MAO 서버는 `.github/workflows/qa.yml`을 `workflow_dispatch`로 시작해 한 프로젝트의 한 커밋을 검사합니다.

## 구조

| 위치 | 내용 |
|---|---|
| `pyproject.toml` | QA 의존성(pytest, httpx, hypothesis, schemathesis, 버전 고정)과 한도(`[tool.mao-qa]`) |
| `conftest.py` | 모든 프로젝트에 공통인 설정과 fixture(`project`, `server`, `client`, `anonymous_client`) |
| `lib/server.py` | `project.toml`을 읽고, `image`의 컨테이너에 프로젝트를 한 번 설치하고(결과는 로컬 이미지로 둠), 그 이미지의 컨테이너로 띄우고, 준비될 때까지 기다리고, 끝나면 컨테이너와 이미지를 지움 |
| `lib/client.py` | httpx 도우미: 기본 URL 클라이언트, 프로젝트의 인증 헤더, 여러 요청 동시에 보내기 |
| `lib/data.py` | 테스트 데이터: 겹치지 않는 이름, 특이한 입력(빈 값, 아주 긴 값, 특이한 유니코드)의 hypothesis 전략 |
| `lib/result.py` | qa.yml이 올리는 `qa-result.json` 만들기 |
| `lib/openapi.py` | 실행 중인 서버의 OpenAPI 문서에 있는 모든 동작을 schemathesis로 훑기. 지금은 서버 오류(5xx)만 실패 |
| `projects/<프로젝트 id>/` | `project.toml`, `conftest.py`, 테스트 |
| `tests/` | `lib/`의 단위 테스트(Docker와 `python:3.13-slim` 이미지를 씀) |
| `test.sh` | 이 저장소의 `test` 검사: `lib/` 단위 테스트와 모든 프로젝트 테스트의 수집(`--collect-only`). 프로젝트를 띄우지 않음 |
| `.github/workflows/qa.yml` | 한 프로젝트의 한 커밋에 QA 테스트 실행 |

한도는 작게 시작합니다. hypothesis는 기본 프로필 `mao-qa`에서 테스트마다 예제 25개, schemathesis는 동작마다 예제
10개입니다. 둘 다 같은 커밋에 늘 같은 입력을 만들어(결정적) 판정을 다시 만들 수 있습니다.

## 프로젝트 더하기

1. `projects/<프로젝트 id>/project.toml`을 씁니다. id는 MAO 서버의 프로젝트 id와 같습니다.

   ```toml
   repo = "devjhwan/mao-lab"                       # owner/name
   image = "python:3.13-slim"                      # 프로젝트가 도는 컨테이너의 이미지
   install = "python -m pip install -q ."          # 컨테이너의 프로젝트 checkout(/project)에서 [env]로 한 번 실행
   run = "python -m lab"                           # 설치된 이미지의 새 컨테이너에서 [env]로 실행
   port = 18003                                    # 다른 프로젝트와 겹치지 않게. 컨테이너의 같은 포트를 공개
   ready_path = "/health"                          # 2xx로 답하면 준비됨
   openapi_path = "/openapi.json"                  # 또는 문서를 출력하는 openapi_command

   [env]                                           # 설치·실행 환경 변수. 테스트 값만, 진짜 비밀은 넣지 않음
   LAB_ADMIN_TOKEN = "qa-lab-admin-token"
   LAB_HOST = "0.0.0.0"                            # 컨테이너의 모든 인터페이스. 127.0.0.1이면 밖에서 닿지 않음
   LAB_DB_PATH = "{tmp}/lab.db"                    # {port}, {tmp}(실행마다 빈 디렉터리)를 채움

   [auth.headers]                                  # 테스트가 보낼 인증 헤더
   Authorization = "Bearer qa-lab-admin-token"
   ```

   프로젝트는 컨테이너에서 돕니다. 프로젝트 checkout은 `/project`에 연결되고 명령은 거기서 실행됩니다. `install`은
   QA 실행마다 한 번 돌고, 그 결과를 로컬 이미지로 두어 프로젝트의 모든 인스턴스가 그 이미지의 컨테이너로 뜹니다.
   `{tmp}`는 컨테이너의 `/qa-tmp`이고 인스턴스마다 빈 디렉터리입니다. 포트는 러너의 `127.0.0.1:<port>`에만
   공개되므로, 프로젝트는 컨테이너 안에서 `127.0.0.1`이 아니라 `0.0.0.0`에 bind해야 합니다. 컨테이너와 이미지는
   실패해도 끝에 지웁니다.

   명령은 이미지의 `PATH`, QA 환경의 `HOME`, `LANG`, `LC_ALL`, `TMPDIR`과 `[env]`만 받습니다. QA 환경의 다른
   변수(토큰, 프록시)는 넘어가지 않습니다. OpenAPI 문서를 내놓지 않는 프로젝트는 `openapi_path` 대신
   `openapi_command`(문서 JSON을 표준 출력에 쓰는 명령, 실행 중인 컨테이너에서 실행)를 씁니다. 변수가 다른 인스턴스를
   더 띄우는 테스트는 `lib.server.start`에 `running_project.installation`을 넘깁니다(다시 설치하지 않음).

   이미지를 가져오거나(pull) 설치하거나 띄우지 못하면 `ProjectError`이고, `qa-result.json`의 `setup_error`가 됩니다.
2. `conftest.py`와 `test_api_schema.py`를 다른 프로젝트에서 그대로 복사합니다.
3. `bash test.sh`로 수집되는지 보고, 프로젝트 checkout으로 직접 돌려 봅니다(Docker 필요).

   ```
   QA_PROJECT_SOURCE=/path/to/mao-lab pytest projects/mao-lab
   ```

## qa.yml

MAO 서버가 `workflow_dispatch`로 시작합니다. 입력은 `project`(프로젝트 id)와 `sha`(검사할 커밋, 40자)이고, 실행 이름은
`QA <project> <sha>`입니다.

1. 이 저장소를 시작된 ref로 checkout합니다.
2. 프로젝트 저장소는 입력이 아니라 `projects/<project>/project.toml`의 `repo`에서 읽고, 그 저장소를 `sha`로 checkout합니다.
3. QA 의존성을 설치하고 `pytest projects/<project>`를 실행합니다.

테스트가 하나라도 실패하거나 프로젝트를 설치·실행하지 못하면 실행이 실패합니다. 제한 시간은 20분, 권한은 읽기만입니다.

실행마다, 실패해도, 결과를 artifact `qa-result`(파일 하나 `qa-result.json`)로 올립니다. MAO 서버는 이 파일을 읽습니다.

```json
{"project": "mao-server", "sha": "<검사한 커밋>", "passed": false,
 "counts": {"passed": 0, "failed": 2, "errors": 0, "skipped": 0},
 "failures": [{"test": "<pytest node id>", "message": "<실패 메시지, 앞 2000자까지>"}],
 "setup_error": null}
```

- 보통은 pytest가 `--qa-result`로 씁니다(`lib/result.py`, `conftest.py`). 세는 방법은 pytest의 요약과 같습니다.
- 프로젝트 이미지를 가져오거나 설치·실행하지 못했으면(`ProjectError`) `setup_error`에 이유를 적고, 개수는 모두 0, `failures`는 비웁니다.
- pytest까지 가지 못한 실행(잘못된 입력, checkout 실패, QA 의존성 설치 실패)은 qa.yml이 `python -m lib.result`로
  `setup_error`만 적은 파일을 씁니다.
- `passed`는 실패도 오류도 없고 `setup_error`가 `null`일 때만 `true`입니다.

## 규칙

- QA 세션은 작업마다 브랜치(`qa/job-<id>`)에 push합니다. 작업이 프로젝트의 `staging`에 가면 MAO 서버가 그 브랜치를
  `main`에 병합합니다.
- 기존 테스트는 작업의 요청이 그 동작을 일부러 바꿀 때만 고칩니다. 그때는 QA 판정 댓글에 어느 테스트를 왜 고쳤는지
  적습니다.
- `lib/`와 `conftest.py`의 공통 코드는 자유롭게 고치고 넓힙니다.

## 개발

```
pip install .
bash test.sh      # Docker가 필요함
```
