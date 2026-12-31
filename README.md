# artex-cli

이미 구축된 [Artex](https://github.com/jiwoochris/artex-global) 서버에 연결해, 모의해킹 작업과 취약점을 브라우저 없이 다루는 CLI다.

> [!IMPORTANT]
> **Artex 서버가 먼저 설치되어 돌고 있어야 한다.**
> 이 도구는 Artex에 연결만 한다. Artex를 설치해 주거나 대신하지 않으며, 서버가 없으면 아무것도 할 수 없다.
>
> - 서버가 없으면 [Artex 저장소](https://github.com/jiwoochris/artex-global)의 안내대로 먼저 구축한다.
> - 서버가 있으면 이 PC에서 접속되는 **Artex 주소**와 **비밀번호**를 준비한다.

두 가지 방법으로 쓸 수 있다.

| 방법 | 이렇게 쓴다 | 준비 |
| --- | --- | --- |
| [1. AI 에이전트에서 쓰기](#1-ai-에이전트에서-쓰기) | Claude Code, Codex, Antigravity에 "artex 취약점 알려줘"라고 말한다 | 스킬 설치, 로그인 |
| [2. CLI로 쓰기](#2-cli로-쓰기) | 터미널에서 `artex finding list`를 실행한다 | `artex` 설치, 로그인 |

AI 에이전트도 안에서는 같은 `artex` 명령을 실행한다. 로그인 정보도 함께 쓰므로 한 번만 로그인하면 된다.

Artex `0.3.15-global.1`에 맞춰 만들었다. 지금까지 macOS(Apple Silicon)에서만 확인했고, Linux와 Windows에서는 아직 실행해 보지 않았다.

---

## 1. AI 에이전트에서 쓰기

### 스킬 설치

쓰는 도구의 명령만 실행한다. 이 저장소가 마켓플레이스라서 저장소를 따로 받지 않아도 된다.

**Claude Code**

```bash
claude plugin marketplace add damho1104/artex-cli
claude plugin install artex@artex-cli
```

**Codex**

```bash
codex plugin marketplace add damho1104/artex-cli
codex plugin add artex@artex-cli
```

**Antigravity**

```bash
agy plugin install https://github.com/damho1104/artex-cli
```

### 처음 쓸 때

1. 새 세션을 열고 "artex 취약점 알려줘"라고 말한다.
2. `artex` 명령이 없으면 에이전트가 [uv](https://docs.astral.sh/uv/)와 `artex`를 묻지 않고 설치한다.
3. 터미널을 새로 열어 `artex login`을 직접 실행하고 Artex 주소와 비밀번호를 입력한다. 비밀번호는 채팅에 적지 않는다. 자세한 내용은 [로그인](#로그인)에 있다.
4. 에이전트에게 로그인했다고 말하면 이어서 조회한다.

### 요청 예시

| 이렇게 말하면 | 하는 일 |
| --- | --- |
| "artex 취약점 정리해줘" | 전체 건수와 심각한 취약점을 알려 준다 |
| "artex 34번 취약점 자세히 보여줘" | 요약, 증거, 보고서를 읽고 설명한다 |
| "artex 보고서 뽑아줘" | 보고서를 파일로 저장한다 |
| "artex 34번 오탐으로 바꿔줘" | 취약점 상태를 바꾼다 |
| "artex 34번 재검증해줘" | 대상에 **실제 공격 트래픽**을 보내 다시 확인한다 |
| "https://test.example.com artex로 테스트해줘" | 대상에 **실제 공격 트래픽**을 보내 새 테스트를 시작한다 |

테스트와 재검증은 테스트할 권한이 있는 대상에만 요청한다.

### 명령 승인

- `artex` 전체를 "항상 허용"으로 두지 않는다. 실제 공격 트래픽을 보내는 명령까지 묻지 않고 실행된다. `artex finding list`처럼 조회 명령만 허용한다.
- Codex는 기본 설정에서 명령을 네트워크가 막힌 샌드박스 안에서 실행한다. 그 안에서는 설치와 조회가 모두 실패하므로, 샌드박스 밖에서 실행해도 되는지 물으면 승인한다.

### 스킬 업데이트

업데이트한 뒤에는 새 세션을 연다.

| 도구 | 명령 |
| --- | --- |
| Claude Code | `claude plugin marketplace update artex-cli && claude plugin update artex@artex-cli` |
| Codex | `codex plugin marketplace upgrade artex-cli` |
| Antigravity | 설치 명령을 다시 실행한다 |

스킬과 `artex` 명령은 따로 업데이트된다. 명령은 `uv tool upgrade artex-cli`로 업데이트한다.

---

## 2. CLI로 쓰기

### 설치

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

#### uv 없이 설치(Apple Silicon Mac)

uv를 쓸 수 없으면 [Releases](https://github.com/damho1104/artex-cli/releases)의 실행 파일을 받는다. Python도 필요 없다. 위의 uv 설치와 둘 중 하나만 쓴다.

```bash
mkdir -p ~/.local/bin
curl -fL -o ~/.local/bin/artex https://github.com/damho1104/artex-cli/releases/latest/download/artex-macos-arm64
chmod +x ~/.local/bin/artex
~/.local/bin/artex --version
```

- `artex`만 쳐서 찾을 수 없다고 나오면 `~/.zshrc`에 `export PATH="$HOME/.local/bin:$PATH"`를 추가하고 터미널을 새로 연다.
- 업데이트할 때는 같은 명령을 다시 실행한다.
- Apple에 등록한 서명이 없는 파일이라 브라우저로 받으면 macOS가 막을 수 있다. 위처럼 `curl`로 받는다.

### 로그인

```bash
artex login
```

1. Artex 주소를 입력한다. `http`와 `https`를 모두 쓸 수 있고, 브라우저에서 복사한 주소를 그대로 붙여도 된다. 다시 로그인할 때는 Enter만 누르면 저장된 주소를 쓴다.
2. Artex 비밀번호를 입력한다. 화면에는 보이지 않는다.

한 번 로그인하면 토큰이 만료돼도 저장된 비밀번호로 알아서 다시 로그인한다. 서버의 비밀번호가 바뀌었을 때만 `artex login`을 다시 실행한다.

```bash
artex status    # 주소, 버전, 로그인 상태, 발견 수
artex logout    # 저장된 로그인 정보 삭제
```

- **저장 위치:** 주소, 비밀번호, 토큰은 `~/.config/artex/credentials.json`에 저장된다. Windows에서는 `%APPDATA%\artex\credentials.json`이다. 폴더를 바꾸려면 환경 변수 `ARTEX_CONFIG_DIR`을 쓴다.
- **보안:** 이 파일은 **암호화하지 않은 평문**이다. 본인만 읽고 쓸 수 있게 파일 권한을 설정한다.
- **로그인 제한:** 5번 틀리면 서버가 같은 IP의 로그인을 30초에서 10분까지 막는다.
- **스크립트:** `artex login --url 주소 --password-stdin`은 비밀번호를 표준입력에서 읽는다.

### 취약점

```bash
artex finding list                                  # 심각도순 50건
artex finding list --severity critical,high --all
artex finding list --task 12 --status pending --json
artex finding list -q "sql" --sort time --limit 10
artex finding show 34                               # 요약, 증거, 보고서
artex finding stats                                 # 심각도별 건수
artex finding export --format csv                   # 파일로 저장
artex finding export --format md-single --task 12 -o findings.md
artex finding set-status 34 false_positive          # 상태 변경
```

- 심각도: `critical`, `high`, `medium`, `low`
- 상태: `pending`, `in_progress`, `confirmed`, `resolved`, `fixed`, `false_positive`, `ignored`, `duplicate`, `risk_accepted`

### 작업과 회사

```bash
artex task list --status running
artex task show 12
artex task coverage 12                              # 자산 중 테스트한 비율
artex task report 12 -o report.md
artex task pause 12
artex company list                                  # Artex에 등록한 테스트 대상 회사
```

### 테스트와 재검증

아래 명령은 대상 시스템에 **실제 공격 트래픽**을 보낸다. 테스트할 권한이 있는 대상에만 쓴다.

```bash
artex task create --target https://test.example.com --description "로그인과 회원 API만 테스트"
artex task resume 12
artex finding retest 34 --notes "패치 배포 후 확인"
artex finding retests 34                            # 재검증 결과 조회(트래픽을 보내지 않음)
```

- `task create`는 만들자마자 테스트를 시작한다.
- 실행 전에 확인을 묻는다. 터미널이 아닌 곳에서는 `--yes`를 붙여야 실행된다.
- 시간 초과로 실패했으면 이미 처리됐을 수 있다. 다시 실행하기 전에 `task list`나 `finding retests`로 확인한다.

### 출력과 종료 코드

- 전체 옵션은 `artex --help`와 각 명령의 `--help`에 있다.
- 조회 명령에 `--json`을 붙이면 JSON으로 나온다. `task report`와 `finding export`에는 없다.
- 표의 시각은 이 PC의 시간대이고, JSON의 시각은 서버가 보낸 그대로다.
- `-o`는 이미 있는 파일을 덮어쓰지 않는다.

| 종료 코드 | 뜻 |
| --- | --- |
| 0 | 성공 |
| 1 | 실패(서버 오류, 네트워크 오류, 없는 ID, 취소) |
| 2 | 사용법 오류 또는 `--yes` 없음 |
| 3 | 로그인 필요 |
| 130 | Ctrl+C로 중단 |

---

## 개발

```bash
git clone https://github.com/damho1104/artex-cli.git
cd artex-cli
uv sync
uv run artex --help
uv run pytest
uv run ruff check
uv run ruff format --check
```

실행할 때는 Python 표준 라이브러리만 쓴다. 테스트는 가짜 서버를 쓰며 실제 Artex에 접속하지 않는다.

### 버전 올리기

CLI나 스킬을 고쳐 푸시할 때는 버전을 올리고 **반드시 태그를 붙인다**. 번호가 그대로면 Claude Code가 플러그인을 업데이트하지 않는다.

1. 번호를 올린다. `plugin/.claude-plugin/plugin.json`의 `version`도 같은 번호로 고친다. 두 번호가 다르면 테스트가 실패한다.

   ```bash
   uv version --bump patch
   ```

2. 테스트를 통과하면 커밋하고 `v버전` 태그를 붙여 함께 푸시한다.

   ```bash
   git tag "v$(uv version --short)"
   git push origin main "v$(uv version --short)"
   ```

3. 아래처럼 Mac용 파일을 새로 빌드해 같은 태그의 Release에 `artex-macos-arm64`라는 이름으로 올린다. 이름이 다르면 README의 설치 명령이 동작하지 않는다.

### 실행 파일 만들기

Releases에 올리는 파일은 PyInstaller로 만든다.

```bash
uv run pyinstaller --noconfirm --clean artex.spec
```

`dist/artex`(Windows는 `dist\artex.exe`)가 만들어진다. 빌드한 OS와 CPU에서만 동작하므로 플랫폼마다 따로 빌드한다.
