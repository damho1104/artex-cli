# artex-cli

`artex`는 Artex 서버의 모의해킹 작업과 취약점을 터미널에서 다루는 명령이다. Claude Code, Codex, Antigravity에서 쓰는 스킬도 들어 있다.

[Artex](https://github.com/jiwoochris/artex-global) `0.3.15-global.1`에 맞춰 만들었다. 다른 버전에서는 동작이 다를 수 있다.

## 설치

[uv](https://docs.astral.sh/uv/)로 설치한다. Python은 따로 깔지 않아도 된다. 맞는 버전이 없으면 uv가 받는다.

uv가 없으면 먼저 설치하고 터미널을 새로 연다.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Windows에서는 이 명령을 쓴다.

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

`artex`를 설치한다.

```bash
uv tool install git+https://github.com/damho1104/artex-cli
artex --version
```

`artex` 명령을 찾을 수 없다고 나오면 `uv tool update-shell`을 실행하고 터미널을 새로 연다.

```bash
uv tool upgrade artex-cli      # 업데이트
uv tool uninstall artex-cli    # 삭제
```

지금까지 macOS(Apple Silicon)에서만 확인했고, Linux와 Windows에서는 아직 실행해 보지 않았다.

## 첫 로그인

```bash
artex login
```

1. Artex 주소를 입력한다. 다시 로그인할 때는 Enter만 누르면 대괄호 안의 저장된 주소를 쓴다. `http`와 `https`를 모두 쓸 수 있고, 브라우저에서 복사한 주소를 그대로 붙여도 된다.
2. Artex 비밀번호를 한 번 입력한다. 화면에는 보이지 않는다.

주소, 비밀번호, 토큰은 `~/.config/artex/credentials.json`에 저장된다. **암호화하지 않은 평문**이며, 파일 권한은 본인만 읽고 쓸 수 있게 설정한다. Windows에서는 `%APPDATA%\artex\credentials.json`이다. 폴더를 바꾸려면 환경 변수 `ARTEX_CONFIG_DIR`을 쓴다.

토큰이 만료되면 저장된 비밀번호로 알아서 다시 로그인한다. 서버의 비밀번호가 바뀌었을 때만 `artex login`을 다시 실행한다.

로그인을 5번 틀리면 서버가 같은 IP의 로그인을 30초에서 10분까지 막는다.

```bash
artex status    # 주소, 버전, 로그인 상태, 발견 수
artex logout    # 저장된 로그인 정보 삭제
```

스크립트에서는 `artex login --url 주소 --password-stdin`으로 표준입력에서 비밀번호를 읽을 수 있다.

## 명령 예시

전체 옵션은 `artex --help`와 각 명령의 `--help`에 있다. 조회 명령에 `--json`을 붙이면 JSON으로 나온다(`task report`와 `finding export`는 제외). 표에 나오는 시각은 이 PC의 시간대이고, JSON의 시각은 서버가 보낸 그대로다.

### 취약점

```bash
artex finding list                                  # 심각도순 50건
artex finding list --severity critical,high --all
artex finding list --task 12 --status pending --json
artex finding list -q "sql" --sort time --limit 10
artex finding show 34                               # 요약, 증거, 보고서
artex finding stats
artex finding export --format csv
artex finding export --format md-single --task 12 -o findings.md
artex finding set-status 34 false_positive
```

- 심각도: `critical`, `high`, `medium`, `low`
- 상태: `pending`, `in_progress`, `confirmed`, `resolved`, `fixed`, `false_positive`, `ignored`, `duplicate`, `risk_accepted`

### 작업과 회사

```bash
artex task list --status running
artex task show 12
artex task coverage 12
artex task report 12 -o report.md
artex task pause 12
artex company list
```

`-o`는 이미 있는 파일을 덮어쓰지 않는다.

### 실제 공격 트래픽을 보내는 명령

아래 명령은 대상 시스템에 실제 테스트 요청을 보낸다. **테스트할 권한이 있는 대상에만 쓴다.**

```bash
artex task create --target https://test.example.com --description "로그인과 회원 API만 테스트"
artex task resume 12
artex finding retest 34 --notes "패치 배포 후 확인"
artex finding retests 34                            # 재검증 결과 조회
```

`task create`는 만들자마자 테스트를 시작한다. 위의 세 명령(`task create`, `task resume`, `finding retest`)은 실행 전에 확인을 묻는다. 터미널이 아닌 곳에서는 `--yes`를 붙여야 실행된다.

시간 초과로 실패했으면 이미 처리됐을 수 있다. 다시 실행하기 전에 `task list`나 `finding retests`로 확인한다.

## 스킬 설치

스킬을 넣으면 "artex 취약점 목록", "critical 취약점 뭐 있어", "artex 보고서 뽑아줘"처럼 말로 요청할 수 있다. 이 저장소가 마켓플레이스라서 저장소를 받지 않아도 아래 명령만으로 설치된다.

스킬은 `artex` 명령을 실행한다. 명령이 없으면 에이전트가 처음 쓸 때 uv와 `artex`를 묻지 않고 설치한다. 로그인은 직접 터미널에서 `artex login`으로 한다.

### Claude Code

```bash
claude plugin marketplace add damho1104/artex-cli
claude plugin install artex@artex-cli
```

업데이트한 뒤에는 새 세션을 연다.

```bash
claude plugin marketplace update artex-cli
claude plugin update artex@artex-cli
```

### Codex

```bash
codex plugin marketplace add damho1104/artex-cli
codex plugin add artex@artex-cli
```

업데이트:

```bash
codex plugin marketplace upgrade artex-cli
```

Codex는 기본 설정에서 명령을 네트워크가 막힌 샌드박스 안에서 실행한다. 그 안에서는 설치와 `artex` 실행이 모두 실패하므로, 샌드박스 밖에서 실행해도 되는지 물으면 승인한다.

### Antigravity

마켓플레이스를 따로 추가하지 않고 저장소 주소로 바로 설치한다. 업데이트할 때도 같은 명령을 다시 실행한다.

```bash
agy plugin install https://github.com/damho1104/artex-cli
```

### 설치 확인

`claude plugin list`, `codex plugin list`, `agy plugin list`에 `artex`가 보이면 된 것이다. 이미 열려 있던 세션에는 나타나지 않을 수 있으니 새 세션을 연다.

### 자동 승인 주의

세 도구 모두에서 `artex` 전체를 "항상 허용"으로 두지 않는다. `task create`처럼 실제 공격 트래픽을 보내는 명령까지 묻지 않고 실행된다. `artex finding list`처럼 조회 명령만 허용한다.

## 종료 코드

| 코드 | 뜻 |
| --- | --- |
| 0 | 성공 |
| 1 | 실패(서버 오류, 네트워크 오류, 없는 ID, 취소) |
| 2 | 사용법 오류 또는 `--yes` 없음 |
| 3 | 로그인 필요 |
| 130 | Ctrl+C로 중단 |

## 개발

```bash
uv sync
uv run artex --help
uv run pytest
uv run ruff check
uv run ruff format --check
```

실행할 때는 Python 표준 라이브러리만 쓴다. 테스트는 가짜 서버를 쓰며 실제 Artex에 접속하지 않는다.

### 버전 올리기

CLI나 스킬을 고쳐 푸시할 때는 버전을 올린다. 번호가 그대로면 Claude Code가 플러그인을 업데이트하지 않는다.

```bash
uv version --bump patch
```

`plugin/.claude-plugin/plugin.json`의 `version`도 같은 번호로 고친다. 두 번호가 다르면 테스트가 실패한다.

### 실행 파일 만들기

uv를 쓸 수 없는 PC에는 PyInstaller로 만든 파일 하나를 줄 수 있다.

```bash
uv run pyinstaller --noconfirm --clean artex.spec
```

`dist/artex`(Windows는 `dist\artex.exe`)가 만들어진다. 빌드한 OS와 CPU에서만 동작하므로 플랫폼마다 따로 빌드한다. 서명하지 않은 파일이라 브라우저로 받으면 macOS가 막을 수 있다.
