# mao-qa

MAO 프로젝트 모두가 함께 쓰는 외부 QA 저장소입니다. QA 세션은 회귀·통합·보안 테스트를 프로젝트 저장소가 아니라
여기에 둡니다. 테스트는 프로젝트를 자기 Docker 컨테이너에서 서버로 띄우고, 컨테이너 밖에서 **HTTP 요청으로만**
확인합니다. 프로젝트 코드를 import하지 않습니다. 테스트는 두 종류입니다. pytest 테스트(`test_*.py`)와 브라우저로
화면을 보는 Playwright Test 스펙(TypeScript, `*.spec.ts`)이고, 한 프로젝트가 둘 다 가질 수 있습니다. 지금은 모든
프로젝트에 스펙만 있습니다. OpenAPI 문서가
있는 프로젝트는 그 밖에 Schemathesis CLI로 문서의 모든 동작을 훑습니다(OpenAPI sweep). Python은 이 CLI를 돌리는
데만 쓰고, 새 테스트 코드는 TypeScript로 씁니다.

MAO 서버는 `.github/workflows/qa.yml`을 `workflow_dispatch`로 시작해 한 프로젝트의 한 커밋을 검사합니다.

## 구조

| 위치 | 내용 |
|---|---|
| `pyproject.toml` | QA 의존성(pytest, httpx, hypothesis, 버전 고정)과 한도(`[tool.mao-qa]`) |
| `conftest.py` | 모든 프로젝트에 공통인 설정과 fixture(`project`, `server`, `client`, `anonymous_client`) |
| `lib/server.py` | `project.toml`을 읽고, `image`의 컨테이너에 프로젝트를 한 번 설치하고(결과는 로컬 이미지로 둠), 그 이미지의 컨테이너로 띄우고, 준비될 때까지 기다리고, 끝나면 컨테이너와 이미지를 지움 |
| `lib/client.py` | httpx 도우미: 기본 URL 클라이언트, 프로젝트의 인증 헤더, 여러 요청 동시에 보내기 |
| `lib/data.py` | 테스트 데이터: 겹치지 않는 이름, 특이한 입력(빈 값, 아주 긴 값, 특이한 유니코드)의 hypothesis 전략 |
| `lib/result.py` | qa.yml이 올리는 `qa-result.json` 만들기, pytest·Playwright·Schemathesis 결과 합치기 |
| `lib/serve.py` | pytest 없이 프로젝트를 띄우고 그 컨테이너에 명령(Playwright, OpenAPI sweep)을 실행. `QA_PROJECT`, `QA_BASE_URL`, `QA_CONTAINER`와 추가 인스턴스마다 `QA_BASE_URL_<이름>`을 넘김 |
| `lib/sweep.py` | OpenAPI sweep: 실행 중인 프로젝트의 OpenAPI 문서를 파일로 받아 Schemathesis CLI(`uvx schemathesis@<버전> run`)로 모든 동작을 훑고, JUnit XML 보고서를 결과 조각 `schemathesis`로 바꿈. 지금은 서버 오류(5xx)만 실패 |
| `projects/<프로젝트 id>/` | `project.toml`, Playwright 스펙(`**/*.spec.ts`). pytest 테스트가 있으면 그것과 `conftest.py` |
| `package.json`, `package-lock.json` | TypeScript 의존성(`@playwright/test`, `typescript`, `@types/node`, 버전 고정) |
| `playwright.config.ts` | Playwright 설정: 프로젝트 `phone`(390×844, 모바일, 터치)과 `desktop`(1280×800), 보고서, 스크린샷·trace·video |
| `tsconfig.json` | 타입 검사 설정(`tsc`만 쓰고 파일을 만들지 않음) |
| `shared/` | 모든 프로젝트의 스펙이 함께 쓰는 TypeScript 코드. 지금은 결과 reporter(`reporter.ts`)와 그 단위 테스트 |
| `tests/` | `lib/`의 단위 테스트(Docker와 `python:3.13-slim` 이미지를 씀) |
| `test.sh` | 이 저장소의 `test` 검사(아래 개발). 프로젝트를 띄우지 않음 |
| `.github/workflows/qa.yml` | 한 프로젝트의 한 커밋에 QA 테스트 실행 |

한도는 작게 시작합니다. hypothesis는 기본 프로필 `mao-qa`에서 테스트마다 예제 25개, Schemathesis는 동작마다 예제
10개(`schemathesis-max-examples`)입니다. 둘 다 같은 커밋에 늘 같은 입력을 만들어(결정적) 판정을 다시 만들 수 있습니다.
Schemathesis CLI의 버전은 qa.yml의 `uvx schemathesis@<버전>`에 고정합니다.

## 프로젝트 더하기

1. `projects/<프로젝트 id>/project.toml`을 씁니다. id는 MAO 서버의 프로젝트 id와 같습니다.

   ```toml
   repo = "devjhwan/mao-lab"                       # owner/name
   image = "python:3.13-slim"                      # 프로젝트가 도는 컨테이너의 이미지
   install = "python -m pip install -q ."          # 컨테이너의 프로젝트 checkout(/project)에서 [env]로 한 번 실행
   run = "python -m lab"                           # 설치된 이미지의 새 컨테이너에서 [env]로 실행
   port = 18003                                    # 다른 프로젝트와 겹치지 않게. 컨테이너의 같은 포트를 공개
   ready_path = "/health"                          # 2xx로 답하면 준비됨
   openapi_path = "/openapi.json"                  # 또는 문서를 출력하는 openapi_command. 문서가 없으면 둘 다 뺌

   [env]                                           # 설치·실행 환경 변수. 테스트 값만, 진짜 비밀은 넣지 않음
   LAB_ADMIN_TOKEN = "qa-lab-admin-token"
   LAB_HOST = "0.0.0.0"                            # 컨테이너의 모든 인터페이스. 127.0.0.1이면 밖에서 닿지 않음
   LAB_DB_PATH = "{tmp}/lab.db"                    # {port}, {tmp}(실행마다 빈 디렉터리)를 채움

   [auth.headers]                                  # 테스트가 보낼 인증 헤더
   Authorization = "Bearer qa-lab-admin-token"

   [instances.demo]                                # 선택: 같은 설치로 옆에 하나 더 띄울 인스턴스. 이름은 소문자, 숫자, _
   port = 18013                                    # 필수. 다른 포트와 겹치지 않게

   [instances.demo.env]                            # [env]에 덮어쓸 변수
   LAB_DEMO = "1"
   ```

   프로젝트는 컨테이너에서 돕니다. 프로젝트 checkout은 `/project`에 연결되고 명령은 거기서 실행됩니다. `install`은
   QA 실행마다 한 번 돌고, 그 결과를 로컬 이미지로 두어 프로젝트의 모든 인스턴스가 그 이미지의 컨테이너로 뜹니다.
   `{tmp}`는 컨테이너의 `/qa-tmp`이고 인스턴스마다 빈 디렉터리입니다. 포트는 러너의 `127.0.0.1:<port>`에만
   공개되므로, 프로젝트는 컨테이너 안에서 `127.0.0.1`이 아니라 `0.0.0.0`에 bind해야 합니다. 컨테이너와 이미지는
   실패해도 끝에 지웁니다.

   명령은 이미지의 `PATH`, QA 환경의 `HOME`, `LANG`, `LC_ALL`, `TMPDIR`과 `[env]`만 받습니다. QA 환경의 다른
   변수(토큰, 프록시)는 넘어가지 않습니다. OpenAPI 문서를 내놓지 않는 프로젝트는 `openapi_path` 대신
   `openapi_command`(문서 JSON을 표준 출력에 쓰는 명령, 실행 중인 컨테이너에서 실행)를 씁니다. 둘 중 하나가 있으면
   qa.yml이 OpenAPI sweep을 돌립니다. 훑을 API가 없는 프로젝트(예: `devjhwan-studio`)는 둘 다 쓰지 않고, 그러면
   sweep도 없습니다. 둘 다 쓰면 `ProjectError`입니다.

   변수가 다른 인스턴스가 필요한 스펙은 `[instances.<이름>]`에 선언합니다. `lib/serve.py`가 기본 인스턴스 옆에
   띄우고(다시 설치하지 않음) 주소를 `QA_BASE_URL_<이름>`(대문자, 예: `QA_BASE_URL_DEMO`)으로 넘깁니다. pytest
   테스트는 `lib.server.start`에 `running_project.installation`을 넘겨 띄웁니다.

   이미지를 가져오거나(pull) 설치하거나 띄우지 못하면 `ProjectError`이고, `qa-result.json`의 `setup_error`가 됩니다.
2. pytest 테스트가 있으면 `conftest.py`에 fixture `running_project`를 둡니다.

   ```python
   from pathlib import Path

   from lib.server import load_project, project_fixture

   running_project = project_fixture(load_project(Path(__file__).parent))
   ```
3. `bash test.sh`로 스펙이 목록에 나오는지 보고, 프로젝트 checkout으로 직접 돌려 봅니다(Docker 필요).

   ```
   QA_PROJECT_SOURCE=/path/to/mao-lab pytest projects/mao-lab
   QA_PROJECT_SOURCE=/path/to/mao-lab python -m lib.serve projects/mao-lab -- npx playwright test
   QA_PROJECT_SOURCE=/path/to/mao-lab python -m lib.serve projects/mao-lab -- \
       python -m lib.sweep projects/mao-lab --out sweep.json -- uvx schemathesis@4.35.3 run
   ```

   sweep에는 [uv](https://docs.astral.sh/uv/)가 필요합니다.

## Playwright 스펙 쓰기

스펙은 `projects/<프로젝트 id>/` 아래의 `*.spec.ts`입니다. 한 프로젝트의 QA 실행은 그 프로젝트의 스펙만 돌리고,
모든 스펙은 `phone`과 `desktop` 두 Playwright 프로젝트에서 한 번씩 돕니다. 여러 프로젝트가 함께 쓰는 코드는
`shared/`에 두고 상대 경로로 import합니다.

```ts
import { expect, test } from '@playwright/test';

test('첫 화면이 열린다', async ({ page }) => {
  await page.goto('/');                       // baseURL은 띄운 컨테이너(QA_BASE_URL)
  await expect(page.getByRole('heading')).toBeVisible();
});
```

- `baseURL`은 `lib/serve.py`가 띄운 컨테이너의 주소입니다(`QA_BASE_URL`). 경로만 씁니다.
- 화면마다 크기가 다르니 둘 다에서 통하게 씁니다. 한쪽만 볼 것은 `test.skip(testInfo.project.name === 'phone', ...)`처럼 건너뜁니다.
- 모든 테스트의 끝 화면을 스크린샷으로 남기고, 실패한 테스트는 trace와 video도 남깁니다. 재시도는 없습니다.
- 처음 한 번 `npm ci`와 `npx playwright install chromium`이 필요합니다.

## devjhwan-studio

개인 사이트(Astro, React, Cloudflare adapter)입니다. 스펙은 `/work` 화면만 봅니다. pytest 테스트와 OpenAPI 문서가
없어서 qa.yml은 Playwright만 돌립니다.

- **띄우기**: `node:22.23.5-slim`(저장소 `.nvmrc`의 버전)에서 `npm ci`로 설치하고, `astro build` 뒤
  `astro preview`로 띄웁니다. preview는 Cloudflare adapter를 거쳐 빌드된 Worker를 workerd에서 돌리므로, 요청 때
  그리는 상세 페이지(`/work/jobs/{id}` 등)도 배포된 것처럼 동작합니다. slim 이미지에는 CA 인증서가 없고 workerd는
  그것 없이 시작하지 않아서, install이 Node의 루트 인증서를 `/etc/ssl/certs/ca-certificates.crt`에 씁니다.
- **데이터**: 브라우저는 `/work`의 모든 데이터를 `/api/work/...`에서 읽습니다(사이트의 `src/lib/work/load.ts`).
  스펙은 이 요청을 `page.route()`로 가로채 fixture로 답합니다. MAO 서버도 가짜 서버도 쓰지 않으므로 컨테이너의
  relay(`/api/work`)에는 요청이 닿지 않습니다. 테스트가 주지 않은 `/api/work` 요청(경로와 query가 다른 것)과 콘솔
  오류는 테스트를 실패시킵니다. fixture가 일부러 404·502로 답한 요청의 "Failed to load resource" 오류만 예외입니다.
- **스펙**: 화면(페이지)마다, 그 화면이 보일 수 있는 fixture 상태마다 한 테스트입니다. 상태의 핵심 글이 보이는지와
  가로 스크롤이 없는지(`scrollWidth <= clientWidth`)를 `phone`과 `desktop`에서 봅니다. 자세한 조작 테스트는 없습니다.

| 파일 | 내용 |
|---|---|
| `fixtures/types.ts` | `/api/work`가 답하는 모양. 사이트의 `src/lib/work/board.ts`와 `stats.ts`에서 복사(import하지 않음). 사이트가 바꾸면 같이 고침 |
| `fixtures/build.ts` | 레코드를 만드는 작은 함수(`job`, `jobDetail`, `issue`, `issueDetail`, `run`, `event`, `revision`, `project`, `page`, `weeklyStats`). 테스트가 상관하지 않는 필드를 채움. 시각은 고정(`at`) |
| `fixtures/states.ts` | 상태별 데이터: 모든 job 상태(`JOBS`, 행의 label과 step 글 포함), issue, 프로젝트, 프로젝트의 12주 stats, 본문 버전, 긴 Markdown, 공백 없는 제목 |
| `fixtures/api.ts` | 화면마다 보내는 요청과 답(`boardRoutes`, `jobListRoutes`, `issueListRoutes`, `jobRoutes`, `issueRoutes`, `revisionRoutes`, `projectRoutes`), 모두 실패시키는 `failing`. 사이트의 loader를 따름 |
| `fixtures/screen.ts` | `test`(fixture `work`: `work.answer(routes)`)와 `expectScreen(page, path, texts)` |
| `*.spec.ts` | `/work`(overview), `/work/jobs`와 job 상세(jobs), `/work/issues`·issue 상세·본문 버전(issues), `/work/projects`와 프로젝트 상세(projects), Active jobs의 순서·휴대폰 카드·새로 고침 때 스크롤 위치(active-jobs) |

상태 더하기:

1. 데이터를 `fixtures/states.ts`에 `build.ts`의 함수로 만듭니다. 새 job 상태는 `JOBS`에 label과 step 글을 함께
   넣으면 `/work/jobs/{id}` 테스트가 저절로 생깁니다.
2. 화면이 보내는 요청은 `fixtures/api.ts`의 그 화면 함수로 만듭니다. 사이트의 loader가 요청을 바꾸면(경로, query,
   page size) 그 함수를 고칩니다. 모르는 요청은 실패 메시지(`unexpected /api/work requests`)에 그대로 나옵니다.
3. 그 화면의 스펙에 테스트를 더합니다: `work.answer(...)` 뒤 `expectScreen(page, path, [그 상태의 핵심 글])`.

```
QA_PROJECT_SOURCE=/path/to/devjhwan-studio python -m lib.serve projects/devjhwan-studio -- npx playwright test
```

## mao-server

MAO 서버(FastAPI)입니다. 화면이 없어서 스펙은 브라우저 대신 Playwright의 `request`로 REST API와 MCP(`/mcp`)를
부릅니다. `projects/mao-server/api.ts`가 그 도우미이고, 관리자 토큰은 `project.toml`의 `[auth.headers]`에서 읽습니다.
JavaScript 숫자가 정확히 담지 못하는 정수(2^53보다 큰 id)는 bigint로 쓰고 `exactJson`으로 보냅니다. 스펙들은 기본
인스턴스를 동시에 쓰므로 자기 프로젝트의 데이터만 봅니다. 서버 전체의 목록이 그대로여야 하는 테스트는 인스턴스
`quiet`에서 lock을 잡고 돕니다(`etag.spec.ts`). 인스턴스 `unreachable`은 루틴 토큰이 있고 1초마다 돌지만 루틴 API에
닿지 못합니다. 거절된 세션 시작을 다시 시도하는지 봅니다(`start-retry.spec.ts`).
GitHub와 루틴이 필요한 상태(PR, QA 검사)는 만들 수 없으니 그 동작은 프로젝트의 단위 테스트에 맡깁니다.

## mao-booking

자원 예약 API(FastAPI)입니다. 화면이 없어서 스펙은 `projects/mao-booking/api.ts`로 HTTP API만 부르고, `desktop`에서
한 번만 돕니다(`apiOnly`). 인스턴스는 둘입니다: 기본 인스턴스와 데모 모드(`BOOKING_DEMO=1`)인 `demo`. 인스턴스마다
데이터베이스와 테스트 시계가 하나라서, 기본 인스턴스를 쓰는 테스트는 lock `MAIN_INSTANCE`를 잡습니다.

## qa.yml

MAO 서버가 `workflow_dispatch`로 시작합니다. 입력은 `project`(프로젝트 id)와 `sha`(검사할 커밋, 40자)이고, 실행 이름은
`QA <project> <sha>`입니다.

1. 이 저장소를 시작된 ref로 checkout합니다.
2. 프로젝트 저장소는 입력이 아니라 `projects/<project>/project.toml`의 `repo`에서 읽고, 그 저장소를 `sha`로 checkout합니다.
3. QA 의존성을 설치합니다.
4. 프로젝트에 `test_*.py`가 있으면 `pytest projects/<project>`를 실행합니다(결과 조각 `pytest`).
5. 프로젝트에 `*.spec.ts`가 있으면, pytest가 실패했어도, Node와 Playwright의 chromium을 설치하고
   `python -m lib.serve projects/<project> -- npx playwright test`를 실행합니다(결과 조각 `playwright`). 프로젝트를
   pytest와 따로 한 번 더 띄웁니다.
6. `project.toml`에 `openapi_path`나 `openapi_command`가 있으면, 앞 단계가 실패했어도, uv를 설치하고
   `python -m lib.serve projects/<project> -- python -m lib.sweep projects/<project> --out ... -- uvx schemathesis@<버전> run`
   을 실행합니다(결과 조각 `schemathesis`). 프로젝트를 다시 한 번 띄웁니다. `lib/sweep.py`가 문서를
   `openapi_path`에서 받거나 `openapi_command`의 출력을 파일로 저장하고, CLI를 그 파일과 띄운 프로젝트의 주소(`--url`),
   `[auth.headers]`로 돌립니다. 설정: fuzzing 단계만(`--phases fuzzing`), 올바른 입력과 틀린 입력 모두(`--mode all`),
   결정적(`--generation-deterministic`), 동작마다 예제 `schemathesis-max-examples`개, 검사는 서버 오류만
   (`--checks not_a_server_error`), JUnit XML 보고서.
7. 조각을 합쳐 `qa-result.json`을 씁니다(`python -m lib.result --part pytest=... --part playwright=... --part schemathesis=...`).

`qa-result.json`의 `passed`가 `false`면 실행이 실패합니다. 테스트가 하나라도 실패하거나 프로젝트를 설치·실행하지
못하면 그렇습니다. 제한 시간은 20분, 권한은 읽기만입니다.

실행마다, 실패해도, 결과를 artifact `qa-result`(파일 하나 `qa-result.json`)로 올립니다. MAO 서버는 이 파일을 읽습니다.
Playwright가 돈 실행은 Playwright의 HTML 보고서를 artifact `qa-report`로도 올립니다. 테스트마다 스크린샷이 있고,
실패한 테스트에는 trace와 video가 있습니다. 내려받아 `npx playwright show-report <폴더>`로 엽니다.

```json
{"project": "mao-server", "sha": "<검사한 커밋>", "passed": false,
 "counts": {"passed": 0, "failed": 2, "errors": 0, "skipped": 0},
 "failures": [{"test": "<pytest node id>", "message": "<실패 메시지, 앞 2000자까지>"}],
 "setup_error": null}
```

- 조각은 같은 형식에서 `project`와 `sha`를 뺀 것입니다. pytest 조각은 pytest가 `--qa-result`로 씁니다
  (`lib/result.py`, `conftest.py`). 세는 방법은 pytest의 요약과 같습니다.
- Playwright 조각은 `shared/reporter.ts`가 씁니다(`QA_PLAYWRIGHT_RESULT`). 테스트는 Playwright 프로젝트마다 한 번
  셉니다(통과, 실패, 건너뜀). 테스트 밖의 오류(읽히지 않는 스펙 등)는 `errors`입니다. 실패의 `test`는 스펙 파일과
  제목 경로입니다. 예: `projects/mao-lab/home.spec.ts › phone › 메뉴 › 열린다`.
- Schemathesis 조각은 `lib/sweep.py`가 CLI의 JUnit XML에서 만듭니다. 동작 하나가 테스트 하나입니다. 실패의
  `test`는 `schemathesis › <메서드> <경로>`(예: `schemathesis › POST /bookings`)이고, `message`는 CLI가 쓴 실패
  내용과 재현 명령(`curl ...`)입니다. 문서를 받지 못하거나 CLI가 보고서 없이(또는 실패한 동작 없이 0이 아닌 코드로)
  끝나면 `setup_error`입니다.
- 합칠 때 개수는 더하고 `failures`는 이어 붙입니다. `passed`는 모든 조각이 통과했을 때만 `true`입니다.
- 프로젝트 이미지를 가져오거나 설치·실행하지 못했으면(`ProjectError`) `setup_error`에 이유를 적고, 개수는 모두 0,
  `failures`는 비웁니다. Playwright 쪽은 `lib/serve.py`가 이 조각을 씁니다. 쓰여야 할 조각이 없으면(예: Node 설치
  실패) 그것도 `setup_error`가 됩니다. 여러 조각의 `setup_error`는 줄바꿈으로 잇습니다.
- 테스트까지 가지 못한 실행(잘못된 입력, checkout 실패, QA 의존성 설치 실패, 테스트가 없는 프로젝트)은 qa.yml이
  `python -m lib.result --setup-error`로 `setup_error`만 적은 파일을 씁니다.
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
bash test.sh      # Docker와 Node가 필요함
```

`test.sh`는 CI가 모든 pull request에 돌리는 `test` 검사입니다. 프로젝트를 띄우지 않고 브라우저도 쓰지 않습니다.

1. Python: `lib/` 단위 테스트(`tests/`)
2. TypeScript: `npm ci`, 타입 검사(`tsc`), `shared/` 단위 테스트(`-c shared/unit.config.ts`), 모든 스펙의 목록(`--list`)
