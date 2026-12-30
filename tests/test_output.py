import io
import re
import sys
from importlib.metadata import version

import pytest
from fake_artex import json_reply
from helpers import control_characters, line_with, rows, width

from artex_cli.cli import main

HOSTILE = "\x1b]0;제목\x07\x1b[31m빨강\x1b[0m \x9b2J\x7f\r\x00끝"
COMMANDS = [
    ["login"],
    ["logout"],
    ["status"],
    ["task", "list"],
    ["task", "show"],
    ["task", "coverage"],
    ["task", "report"],
    ["task", "create"],
    ["task", "pause"],
    ["task", "resume"],
    ["finding", "list"],
    ["finding", "show"],
    ["finding", "stats"],
    ["finding", "export"],
    ["finding", "set-status"],
    ["finding", "retest"],
    ["finding", "retests"],
    ["company", "list"],
]


@pytest.fixture
def hostile(artex):
    """공격한 시스템에서 온 문자열에 터미널 제어 문자가 섞인 상태."""
    artex.add_task(7, name=HOSTILE, description=HOSTILE, goal=HOSTILE)
    ts = "2026-12-30T12:00:00+09:00"
    artex.goals["7"] = [{"id": "71", "text": HOSTILE, "state": "open", "ts": ts}]
    artex.constraints["7"] = [{"id": "72", "kind": "deny", "text": HOSTILE, "origin": HOSTILE}]
    artex.coverage["7"] = {"by_type": [{"type": HOSTILE, "total": 1, "tested": 0}]}
    artex.reports["7"] = f"# {HOSTILE}\n\n\t본문\n".encode()
    artex.add_finding(
        3,
        name=HOSTILE,
        vulnclass=HOSTILE,
        severity=HOSTILE,
        summary=HOSTILE,
        evidence=f"첫 줄 {HOSTILE}\n\t둘째 줄",
        report=HOSTILE,
        assets=[{"id": "1", "type": "service", "label": HOSTILE}],
    )
    artex.add_retest(41, 3, verdict=HOSTILE, notes=HOSTILE, summary=HOSTILE, error=HOSTILE)
    scope = [{"id": 1, "company_id": 1, "kind": "keyword", "value": HOSTILE, "raw": HOSTILE}]
    artex.add_company(1, HOSTILE, scope=scope)
    return artex


# --- 제어 문자


@pytest.mark.parametrize(
    "argv",
    [
        ["task", "list"],
        ["task", "show", "7"],
        ["task", "coverage", "7"],
        ["task", "report", "7"],
        ["finding", "list"],
        ["finding", "show", "3"],
        ["finding", "stats"],
        ["finding", "retests", "3"],
        ["company", "list"],
    ],
    ids=" ".join,
)
def test_text_output_has_no_control_characters(hostile, run, argv):
    result = run(*argv)
    assert result.code == 0
    assert result.out
    assert control_characters(result.text) == set()


def test_line_breaks_and_tabs_survive(hostile, run):
    assert "\n\t둘째 줄" in run("finding", "show", "3").out
    assert "\n\n\t본문\n" in run("task", "report", "7").out


def test_json_keeps_the_data(hostile, run):
    result = run("finding", "show", "3", "--json")
    assert result.json["name"] == HOSTILE
    assert control_characters(result.out) == set()  # 값은 그대로 두고 \u009b처럼 적는다
    assert run("finding", "list", "--json").json["items"][0]["name"] == HOSTILE
    assert rows(run("company", "list", "--json").json, "companies")[0]["name"] == HOSTILE


def test_error_text_is_cleaned(artex, run):
    artex.replies["GET", "/api/tasks"] = json_reply({"error": HOSTILE}, 500)
    result = run("task", "list")
    assert result.code == 1
    assert "빨강" in result.err
    assert control_characters(result.err) == set()


# --- 표


def test_cells_are_one_short_line(artex, run):
    artex.add_finding(3, name="첫 줄\n  둘째\t줄 " + "아주 긴 이름 " * 60 + "마지막")
    artex.add_task(7, name="긴 작업 " * 80 + "마지막")
    for argv, start in ((["finding", "list"], "첫 줄 둘째 줄"), (["task", "list"], "긴 작업")):
        out = run(*argv).out
        row = line_with(out, start)
        assert "…" in row
        assert "마지막" not in out


def test_columns_line_up_with_wide_characters(artex, run):
    artex.add_company(1, "가나다회사", asset_count=4242)
    artex.add_company(2, "Acme", asset_count=7373)
    out = run("company", "list").out
    starts = {width(line_with(out, count).split(count)[0]) for count in ("4242", "7373")}
    assert len(starts) == 1


def test_character_missing_from_the_console_encoding(artex, monkeypatch):
    class Console(io.TextIOWrapper):
        def isatty(self):
            return True

    artex.add_task(7, name="야간 점검 😀")
    screen = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", Console(screen, encoding="cp949"))
    assert main(["task", "list"]) == 0
    assert "야간 점검 \\U0001f600" in screen.getvalue().decode("cp949")


# --- 파일 쓰기


WRITERS = [
    (["task", "report", "7"], "/api/report"),
    (["finding", "export", "--format", "json"], "/api/exploration/findings/export"),
]


@pytest.mark.parametrize(("argv", "path"), WRITERS)
def test_existing_file_is_not_overwritten(artex, run, tmp_path, argv, path):
    artex.add_task(7)
    file = tmp_path / "keep"
    file.write_text("소중한 내용")
    result = run(*argv, "-o", str(file))
    assert result.code == 2
    assert str(file) in result.err
    assert file.read_text() == "소중한 내용"


@pytest.mark.parametrize(("argv", "path"), WRITERS)
def test_file_that_appears_meanwhile_is_not_overwritten(artex, run, tmp_path, argv, path):
    artex.add_task(7)
    file = tmp_path / "keep"
    artex.before["GET", path] = lambda: file.write_text("소중한 내용")
    assert run(*argv, "-o", str(file)).code == 2
    assert file.read_text() == "소중한 내용"


@pytest.mark.parametrize(("argv", "path"), WRITERS)
def test_missing_folder(artex, run, tmp_path, argv, path):
    artex.add_task(7)
    file = tmp_path / "nowhere" / "file"
    result = run(*argv, "-o", str(file))
    assert result.code in (1, 2)
    assert result.err.startswith("오류: ")
    assert "nowhere" in result.err
    assert not file.parent.exists()


@pytest.mark.parametrize(("argv", "path"), WRITERS)
def test_failed_request_leaves_no_file(artex, run, tmp_path, argv, path):
    artex.add_task(7)
    artex.replies["GET", path] = json_reply({"error": "boom"}, 500)
    file = tmp_path / "file"
    assert run(*argv, "-o", str(file)).code == 1
    assert not file.exists()


# --- 명령줄


@pytest.mark.parametrize("argv", [[], ["task"], ["finding"], ["company"]])
def test_no_command_shows_help(run, argv):
    result = run(*argv)
    assert result.code == 2
    assert "artex" in result.text


def test_version(run):
    result = run("--version")
    assert result.code == 0
    assert version("artex-cli") in result.out


@pytest.mark.parametrize("argv", [[], ["task"], ["finding"], ["company"], *COMMANDS], ids=" ".join)
def test_help_is_korean(run, argv):
    result = run(*argv, "--help")
    assert result.code == 0
    assert re.search("[가-힣]", result.out)


@pytest.mark.parametrize(
    "argv",
    [
        ["--vers"],
        ["login", "--password-std"],
        ["status", "--js"],
        ["task", "list", "--stat", "running"],
        ["finding", "list", "--sev", "high"],
        ["finding", "retest", "3", "--ye"],
        ["company", "list", "--js"],
        ["finding", "destroy"],
        ["finding", "list", "--severity", "\udcff"],
    ],
    ids=ascii,
)
def test_unknown_or_shortened_options(artex, run, argv):
    assert run(*argv).code == 2
    assert artex.requests == []


@pytest.mark.parametrize(
    "argv",
    [
        ["status"],
        ["task", "list"],
        ["task", "show", "7"],
        ["task", "coverage", "7"],
        ["task", "report", "7"],
        ["task", "pause", "7"],
        ["finding", "list"],
        ["finding", "show", "3"],
        ["finding", "stats"],
        ["finding", "export", "--format", "csv"],
        ["finding", "set-status", "3", "fixed"],
        ["finding", "retests"],
        ["company", "list"],
    ],
    ids=" ".join,
)
def test_every_command_needs_a_login(run, monkeypatch, tmp_path, argv):
    monkeypatch.chdir(tmp_path)
    result = run(*argv)
    assert result.code == 3
    assert result.err.startswith("오류: ")
    assert "artex login" in result.err
    assert result.out == ""
