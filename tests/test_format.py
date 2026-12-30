"""화면에 보일 글자를 만드는 함수."""

import errno
from pathlib import Path

import pytest

from artex_cli import commands, output
from artex_cli.errors import CliError, UsageError


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (None, ""),
        ("", ""),
        ("2026-12-30T23:30:00Z", "2026-12-31 08:30"),
        ("2026-12-30T12:00:00.123456+09:00", "2026-12-30 12:00"),
        ("2026-12-01 12:34:56.789+00", "2026-12-01 21:34"),  # 회사 목록이 쓰는 형식
        ("모름", "모름"),  # 해석하지 못하면 받은 대로 보여 준다
    ],
)
def test_time(value, shown):
    assert commands._time(value) == shown


def test_severity_counts_are_in_order():
    counts = {"low": 4, "medium": 3, "high": 2, "critical": 1}
    assert commands._severity_counts(counts) == "1/2/3/4"


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("한글\t탭\n줄", "한글\t탭\n줄"),
        ("\x1b[31m빨강\x1b[0m", "[31m빨강[0m"),
        ("덮어\r쓰기\x08\x07", "덮어쓰기"),
        ("\x7f\x80\x9b31m\x9f", "31m"),
    ],
)
def test_clean(text, cleaned):
    assert output.clean(text) == cleaned


@pytest.mark.parametrize(
    ("value", "line"),
    [(None, ""), (0, "0"), ("  여러\n줄\t글  ", "여러 줄 글"), ("a\x1b[2Jb", "a[2Jb")],
)
def test_one_line(value, line):
    assert output.one_line(value) == line


@pytest.mark.parametrize(
    ("text", "width"), [("", 0), ("abc", 3), ("한글", 4), ("e\u0301", 1), ("Ａ", 2)]
)
def test_width_on_screen(text, width):
    assert output._width(text) == width


@pytest.mark.parametrize(
    ("text", "short"),
    [
        ("123456", "123456"),
        ("1234567", "12345…"),
        ("가나다", "가나다"),
        ("가나다라", "가나…"),
        ("1234 67", "1234…"),
        ("e\u0301" * 6, "e\u0301" * 6),
    ],
)
def test_shorten(text, short):
    assert output.shorten(text, 6) == short
    assert output._width(output.shorten(text, 6)) <= 6


def test_table(capsys):
    output.print_table(["ID", "이름"], [[1, "가나"], [23, None]])
    assert capsys.readouterr().out == "ID  이름\n1   가나\n23\n"


def test_empty_table_shows_only_headers(capsys):
    output.print_table(["ID", "이름"], [])
    assert capsys.readouterr().out == "ID  이름\n"


def test_fields(capsys):
    output.print_fields([("ID", 1), ("상태값", "a\nb"), ("비고", None)])
    assert capsys.readouterr().out == "ID      1\n상태값  a b\n비고\n"


def test_warning_goes_to_stderr(capsys):
    output.warn("주의\x1b[2J")
    shown = capsys.readouterr()
    assert (shown.out, shown.err) == ("", "경고: 주의[2J\n")


def test_new_file(tmp_path, capsys):
    target = tmp_path / "report.md"
    output.check_new_file(target)
    output.write_new_file(target, b"abc")
    assert target.read_bytes() == b"abc"
    assert capsys.readouterr().out == f"저장했습니다: {target} (3바이트)\n"
    for attempt in (output.check_new_file, lambda file: output.write_new_file(file, b"new")):
        with pytest.raises(UsageError):
            attempt(target)
    assert target.read_bytes() == b"abc"


def test_file_that_cannot_be_written(tmp_path, monkeypatch):
    def full(*_args):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "open", full)
    with pytest.raises(CliError, match="No space left on device"):
        output.write_new_file(tmp_path / "report.md", b"abc")
