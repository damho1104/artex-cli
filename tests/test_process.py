"""진짜 프로세스로 실행해야 드러나는 동작."""

import os
import subprocess
import sys

import pytest

COMMAND = [sys.executable, "-m", "artex_cli"]


def execute(*argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, **env):
    # 실수로 밖으로 나가는 요청은 닫힌 로컬 포트로 보낸다.
    blocked = {"http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}
    return subprocess.run(  # noqa: S603
        [*COMMAND, *argv],
        stdin=stdin,
        stdout=stdout,
        stderr=subprocess.PIPE,
        env=os.environ | blocked | env,
        timeout=20,
        check=False,
    )


def test_pipes_are_utf8(artex):
    artex.add_task(7, name="야간 점검 😀")
    # Windows의 파이프 기본값인 cp949에는 이모지가 없다.
    result = execute("task", "list", PYTHONIOENCODING="cp949")
    assert result.returncode == 0
    assert "야간 점검 😀" in result.stdout.decode("utf-8")
    assert result.stderr == b""


def test_login_without_a_terminal(server):
    result = execute("login", "--url", server.url)
    assert result.returncode == 2
    assert "artex login" in result.stderr.decode("utf-8")
    assert server.requests == []


def test_attack_without_yes(artex):
    artex.add_finding(3)
    result = execute("finding", "retest", "3")
    assert result.returncode == 2
    assert "--yes" in result.stderr.decode("utf-8")
    assert artex.requests == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX 파이프")
@pytest.mark.parametrize("size", [10, 1_000_000], ids=["buffered", "large"])
def test_closed_pipe_is_quiet(artex, size):
    """`artex ... | head`처럼 읽는 쪽이 먼저 끝난 경우."""
    artex.add_task(7)
    artex.reports["7"] = b"x" * size + b"\n"
    reader, writer = os.pipe()
    os.close(reader)
    try:
        result = execute("task", "report", "7", stdout=writer)
    finally:
        os.close(writer)
    assert result.stderr == b""


@pytest.mark.skipif(os.name == "nt", reason="Windows 인자는 바이트가 아니라 글자다")
def test_broken_bytes_from_the_shell(artex):
    result = execute("finding", "list", "-q", "결제".encode("cp949"))
    assert result.returncode == 2
    assert artex.requests == []
