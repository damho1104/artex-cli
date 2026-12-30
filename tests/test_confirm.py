"""실제 대상에 공격 요청을 보내는 세 명령은 확인 없이 아무 요청도 보내지 않는다."""

import sys

import pytest

CREATE = ["task", "create", "--target", "https://t.example.com", "--description", "점검"]
RESUME = ["task", "resume", "8"]
RETEST = ["finding", "retest", "3"]
QUESTION = "실제 대상에 테스트 요청을 보냅니다"

pytestmark = pytest.mark.parametrize("argv", [CREATE, RESUME, RETEST], ids=lambda a: a[1])


@pytest.fixture(autouse=True)
def data(artex):
    artex.add_task(8, status="paused")
    artex.add_finding(3)


def changes(artex):
    return [request for request in artex.requests if request.method != "GET"]


def test_needs_yes_outside_a_terminal(artex, run, argv):
    result = run(*argv)
    assert result.code == 2
    assert "--yes" in result.err
    assert result.out == ""
    assert artex.requests == []


@pytest.mark.parametrize("piped", ["stdin", "stdout"])
def test_needs_yes_when_one_side_is_piped(artex, run, terminal, monkeypatch, piped, argv):
    monkeypatch.setattr(getattr(sys, piped), "isatty", lambda: False)
    result = run(*argv)  # 물으면 준비한 답이 없어 실패한다
    assert result.code == 2
    assert "--yes" in result.err
    assert artex.requests == []


def test_yes_skips_the_question(artex, run, argv):
    result = run(*argv, "--yes")
    assert result.code == 0
    assert "[y/N]" not in result.text
    assert len(changes(artex)) == 1


@pytest.mark.parametrize("answer", ["y", "yes"])
def test_agreeing_in_a_terminal(artex, run, terminal, argv, answer):
    terminal.answers = [answer]
    result = run(*argv)
    assert result.code == 0
    assert QUESTION in result.text
    assert "계속할까요? [y/N]" in result.text
    assert len(changes(artex)) == 1


@pytest.mark.parametrize("answer", ["", "n", "no", "yep", "네"])
def test_anything_else_cancels(artex, run, terminal, argv, answer):
    terminal.answers = [answer]
    result = run(*argv)
    assert result.code == 1
    assert "취소했습니다" in result.text
    assert artex.requests == []


def test_ctrl_c_at_the_question(artex, run, terminal, monkeypatch, argv):
    def interrupt(*_args):
        raise KeyboardInterrupt

    monkeypatch.setattr("builtins.input", interrupt)
    assert run(*argv).code == 130
    assert artex.requests == []


def test_ctrl_d_at_the_question(artex, run, terminal, monkeypatch, argv):
    def end(_prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", end)
    result = run(*argv)
    assert result.code == 1
    assert "취소" in result.err
    assert [r for r in artex.requests if r.method == "POST"] == []
