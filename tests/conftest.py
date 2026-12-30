import getpass
import io
import json
import socket
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fake_artex import FakeArtex

from artex_cli import commands, store
from artex_cli.cli import main

LOOPBACK = ("127.0.0.1", "::1", "localhost")


class Stdin(io.TextIOWrapper):
    """터미널이 아닌 표준 입력. sys.stdin.buffer도 쓸 수 있다."""

    tty = False

    def __init__(self, text: str | bytes = "") -> None:
        data = text.encode() if isinstance(text, str) else text
        super().__init__(io.BytesIO(data), encoding="utf-8")

    def isatty(self) -> bool:
        return self.tty


@dataclass
class Result:
    code: int
    out: str
    err: str

    @property
    def json(self) -> Any:
        return json.loads(self.out)

    @property
    def text(self) -> str:
        return self.out + self.err


@dataclass
class Terminal:
    """사람이 터미널에서 입력하는 상황. 준비한 답이 없는데 물으면 시험이 실패한다."""

    answers: list[str] = field(default_factory=list)
    passwords: list[str] = field(default_factory=list)

    def input(self, prompt: str = "") -> str:
        print(prompt, end="")
        assert self.answers, f"예상하지 못한 질문: {prompt}"
        return self.answers.pop(0)

    def getpass(self, prompt: str = "Password: ", *_: Any, **__: Any) -> str:
        assert self.passwords, f"예상하지 못한 비밀번호 질문: {prompt}"
        return self.passwords.pop(0)


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """사용자의 실제 설정 폴더, 프록시, 표준 입력에 닿지 않게 한다."""
    folder = tmp_path / "config"
    monkeypatch.setenv("ARTEX_CONFIG_DIR", str(folder))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("XDG_CONFIG_HOME", "APPDATA", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("no_proxy", ",".join(LOOPBACK))
    monkeypatch.setattr(sys, "stdin", Stdin())
    if hasattr(time, "tzset"):
        monkeypatch.setenv("TZ", "Asia/Seoul")
        time.tzset()
    return folder


@pytest.fixture(autouse=True)
def refused_hosts(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """이 컴퓨터 밖으로 나가는 연결을 막고, 연결하려던 호스트를 기록한다."""
    refused: list[str] = []
    real = socket.getaddrinfo

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in LOOPBACK:
            refused.append(host)
            raise socket.gaierror(socket.EAI_NONAME, "blocked by tests")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return refused


@pytest.fixture
def server() -> Iterator[FakeArtex]:
    with FakeArtex() as artex:
        yield artex


@pytest.fixture
def artex(server: FakeArtex) -> FakeArtex:
    """로그인이 끝난 상태의 서버."""
    store.save(store.Credentials(server.url, server.password, server.token()))
    return server


@pytest.fixture
def run(capsys: pytest.CaptureFixture[str]) -> Callable[..., Result]:
    def run_cli(*argv: str) -> Result:
        capsys.readouterr()
        try:
            code = main(list(argv))
        except SystemExit as stop:  # argparse가 직접 끝내는 경우
            code = stop.code if isinstance(stop.code, int) else int(stop.code is not None)
        out, err = capsys.readouterr()
        return Result(code, out, err)

    return run_cli


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Terminal:
    person = Terminal()
    monkeypatch.setattr(sys.stdin, "tty", True)
    # pytest가 준비 단계와 본문에서 다른 출력 객체를 쓰므로 객체가 아니라 클래스를 바꾼다.
    monkeypatch.setattr(type(sys.stdout), "isatty", lambda _: True)
    monkeypatch.setattr("builtins.input", person.input)
    monkeypatch.setattr(getpass, "getpass", person.getpass)
    # `from getpass import getpass`로 가져다 쓴 경우에도 실제 터미널을 읽지 않게 한다.
    if callable(getattr(commands, "getpass", None)):
        monkeypatch.setattr(commands, "getpass", person.getpass)
    return person
