"""접속 정보 파일."""

import contextlib
import errno
import json
import os
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path

from artex_cli.errors import CliError

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

# 로그인 요청 하나의 시간 제한(60초)보다 길어야 한다.
LOCK_TIMEOUT = 70


@dataclass(frozen=True)
class Credentials:
    url: str
    password: str | None = field(default=None, repr=False)
    token: str | None = field(default=None, repr=False)


def path() -> Path:
    if own := os.environ.get("ARTEX_CONFIG_DIR"):
        directory = Path(own)
    elif sys.platform == "win32" and (appdata := os.environ.get("APPDATA")):
        directory = Path(appdata) / "artex"
    elif xdg := os.environ.get("XDG_CONFIG_HOME"):
        directory = Path(xdg) / "artex"
    else:
        directory = Path.home() / ".config" / "artex"
    return directory / "credentials.json"


def load() -> Credentials | None:
    file = path()
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
        credentials = Credentials(data["url"], data.get("password"), data.get("token"))
        if not credentials.url.startswith(("http://", "https://")):
            raise ValueError
        if not all(isinstance(v, str | None) for v in (credentials.password, credentials.token)):
            raise ValueError
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        # 원래 예외에는 파일 내용(비밀번호)이 들어 있을 수 있어 잇지 않는다.
        raise CliError(
            f"로그인 정보 파일을 읽을 수 없습니다: {file}\n다시 로그인하세요: artex login"
        ) from None
    return credentials


def save(c: Credentials) -> None:
    file = path()
    try:
        file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # mkstemp는 처음부터 0600으로 만든다.
        fd, temp = tempfile.mkstemp(dir=file.parent, prefix=".credentials-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(asdict(c), f)
            os.replace(temp, file)
        except BaseException:
            os.unlink(temp)
            raise
    except OSError as e:
        raise CliError(f"로그인 정보를 저장할 수 없습니다: {file} ({e.strerror})") from e


def clear() -> bool:
    file = path()
    try:
        file.unlink()
    except FileNotFoundError:
        return False
    except OSError as e:
        raise CliError(f"로그인 정보를 지울 수 없습니다: {file} ({e.strerror})") from e
    return True


@contextlib.contextmanager
def lock() -> Iterator[None]:
    """접속 정보를 바꾸는 일을 한 번에 한 프로세스만 하게 한다."""
    try:
        fd = os.open(path().with_name(".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    except OSError:
        yield  # 폴더가 없거나 쓸 수 없으면 지킬 파일도 없다.
        return
    try:
        _wait_for_lock(fd)
        yield
    finally:
        os.close(fd)  # 잠금도 함께 풀린다. 프로세스가 죽어도 운영체제가 푼다.


def _wait_for_lock(fd: int) -> None:
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        try:
            if sys.platform == "win32":
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EAGAIN):
                return  # 잠금을 지원하지 않는 드라이브에서는 잠그지 않고 진행한다.
        if time.monotonic() >= deadline:
            raise CliError(
                "다른 artex 명령이 로그인하는 중이라 기다리다 멈췄습니다. 잠시 뒤 다시 실행하세요."
            )
        time.sleep(0.05)
