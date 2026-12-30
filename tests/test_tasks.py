import re

import pytest
from fake_artex import json_reply
from helpers import line_with, rows

CREATE = ["task", "create", "--target", "https://t.example.com/app", "--yes"]


def seed(artex):
    artex.add_task(
        7,
        name="야간 점검",
        description="대상: https://seven.example.com\n상세 설명",
        findings={"critical": 1, "high": 2, "medium": 3, "low": 4},
        goals_total=5,
        goals_met=2,
    )
    artex.add_task(8, description="첫 줄 설명\n둘째 줄 설명", status="paused")
    artex.add_task(9, name="끝난 작업", status="done")
    artex.goals["7"] = [
        {"id": "71", "text": "관리자 권한 획득", "state": "open", "ts": "2026-12-30T12:00:00+09:00"}
    ]
    artex.constraints["7"] = [{"id": "72", "kind": "deny", "text": "결제 요청 금지"}]


def test_list(artex, run):
    seed(artex)
    result = run("task", "list")
    assert result.code == 0
    header = result.out.splitlines()[0]
    for column in ("ID", "상태", "이름", "발견", "목표", "생성"):
        assert column in header
    row = line_with(result.out, "야간 점검")
    assert row.split()[0] == "7"
    assert "1/2/3/4" in row
    assert "2/5" in row
    # 이름이 없으면 설명의 첫 줄을 쓴다.
    assert line_with(result.out, "첫 줄 설명").split()[0] == "8"
    assert "둘째 줄 설명" not in result.out


def test_list_json(artex, run):
    seed(artex)
    result = run("task", "list", "--json")
    tasks = rows(result.json, "tasks")
    assert [task["id"] for task in tasks] == ["9", "8", "7"]
    assert tasks[2]["findings"] == {"critical": 1, "high": 2, "medium": 3, "low": 4}
    assert "야간 점검" in result.out  # \uXXXX로 바꾸지 않는다
    assert re.match(r"[\[{]\n  \S", result.out)  # 두 칸 들여쓰기


def test_list_by_status(artex, run):
    seed(artex)
    result = run("task", "list", "--status", "paused", "--json")
    assert [task["id"] for task in rows(result.json, "tasks")] == ["8"]
    assert run("task", "list", "--status", "sleeping").code == 2


@pytest.mark.parametrize("argv", [[], ["--status", "failed"]])
def test_empty_list(artex, run, argv):
    if argv:
        seed(artex)
    result = run("task", "list", *argv)
    assert result.code == 0
    assert "없습니다" in result.out
    assert "ID" not in result.out
    assert rows(run("task", "list", *argv, "--json").json, "tasks") == []


def test_show(artex, run):
    seed(artex)
    result = run("task", "show", "7")
    assert result.code == 0
    for text in ("야간 점검", "https://seven.example.com", "관리자 권한 획득", "결제 요청 금지"):
        assert text in result.out

    data = run("task", "show", "7", "--json").json
    assert data.keys() == {"task", "goals", "constraints"}
    # /api/tasks/{id}는 건수가 늘 0이다. 목록에서 가져와야 진짜 값이 나온다.
    assert data["task"]["findings"]["high"] == 2
    assert data["task"]["goals_met"] == 2
    assert [goal["text"] for goal in data["goals"]] == ["관리자 권한 획득"]
    assert [rule["kind"] for rule in data["constraints"]] == ["deny"]


def test_show_unknown_task(artex, run):
    seed(artex)
    result = run("task", "show", "99")
    assert result.code == 1
    assert "작업 99을(를) 찾을 수 없습니다" in result.err


def test_id_with_leading_zeros(artex, run):
    seed(artex)
    assert run("task", "show", "007", "--json").json["task"]["id"] == "7"
    assert run("task", "coverage", "007").code == 0
    assert artex.sent("GET", "/api/tasks/7/coverage")


@pytest.mark.parametrize("bad", ["0", "-1", "abc", "7.5", "active", "7/../8", "", "٧"])
@pytest.mark.parametrize("command", ["show", "coverage", "report", "pause", "resume"])
def test_bad_id(artex, run, command, bad):
    assert run("task", command, bad).code == 2
    assert artex.requests == []


def test_coverage(artex, run):
    seed(artex)
    by_type = [{"type": "endpoint", "total": 4, "tested": 1}]
    artex.coverage["7"] = {"denominator": 4, "tested": 1, "pct": 0.25, "by_type": by_type}
    result = run("task", "coverage", "7")
    assert result.code == 0
    assert re.search(r"\b25(\.0+)?\s?%", result.out)
    assert run("task", "coverage", "7", "--json").json["pct"] == 0.25


def test_coverage_without_a_percentage(artex, run):
    seed(artex)
    empty = run("task", "coverage", "7")
    assert "해당 없음" in empty.out
    artex.coverage["7"] = {"enabled": False}
    off = run("task", "coverage", "7")
    assert off.code == 0
    assert off.out != empty.out  # 꺼져 있다고 알려야 한다
    assert run("task", "coverage", "7", "--json").json["enabled"] is False
    assert run("task", "coverage", "99").code == 1


def test_report(artex, run, tmp_path):
    seed(artex)
    artex.reports["7"] = "# 보고서\r\n\n본문 \x1b[31m빨강\n".encode()
    result = run("task", "report", "7")
    assert result.code == 0
    assert result.out.startswith("# 보고서\n\n본문 [31m빨강\n")
    [request] = artex.sent("GET", "/api/report")
    assert request.query["task"] == "7"

    target = tmp_path / "report.md"
    result = run("task", "report", "7", "-o", str(target))
    assert result.code == 0
    assert str(target) in result.text
    assert target.read_bytes() == artex.reports["7"]  # 파일은 원본 그대로다


def test_create_sends_the_target_first(artex, run):
    artex.add_company(1, "가나다회사")
    artex.add_company(2, "Example")
    result = run(*CREATE, "--description", "로그인 우회 점검. 참고: https://docs.example.com")
    assert result.code == 0
    assert "artex task show 1" in result.out
    assert "created" in result.out
    [request] = artex.sent("POST", "/api/tasks")
    assert request.json == {
        "description": "대상: https://t.example.com/app\n"
        "로그인 우회 점검. 참고: https://docs.example.com"
    }
    assert artex.targets == ["t.example.com"]

    options = ["--goal", "권한 상승", "--name", "야간", "--company", "1", "--company", "02"]
    result = run(*CREATE, "--description", "점검", *options, "--timeout", "3600", "--json")
    assert result.json["id"] == "2"
    assert artex.sent("POST", "/api/tasks")[-1].json == {
        "description": "대상: https://t.example.com/app\n점검",
        "goal": "권한 상승",
        "name": "야간",
        "company_ids": [1, 2],
        "timeout_seconds": 3600,
    }


@pytest.mark.parametrize(
    ("target", "host"),
    [
        ("http://t.example.com:8080/a%20b?q=1#top", "t.example.com:8080"),
        ("https://[::1]:8443/", "[::1]:8443"),
        ("https://점검.example.com", "점검.example.com"),
    ],
)
def test_server_picks_the_target_and_nothing_else(artex, run, target, host):
    argv = ["task", "create", "--target", target, "--yes"]
    assert run(*argv, "--description", "10.0.0.5와 https://b.example.com은 제외").code == 0
    assert artex.targets == [host]


@pytest.mark.parametrize(
    "target",
    [
        "t.example.com",
        "ftp://t.example.com",
        "HTTPS://t.example.com",
        "https://",
        "https://:443",
        "https://t.example.com:99999",
        "https://t.example.com 그리고",
        "https://t.example.com/'quoted'",
        'https://t.example.com/"quoted"',
        "",
        " ",
        # 서버가 아래 주소를 해석하지 못하면 설명 속의 다른 주소를 대상으로 삼는다.
        "https://t.example.com/100%",
        "https://t.example.com,",
        "https://t.example.com\\path",
        "https://t.example.com\x7f",
        "https://t.example.com@b.example.com",
    ],
)
def test_create_needs_a_full_target_url(artex, run, target):
    argv = ["task", "create", "--target", target, "--description", "10.0.0.5는 제외", "--yes"]
    assert run(*argv).code == 2
    assert artex.requests == []


@pytest.mark.parametrize(
    "extra",
    [
        [],
        ["--description", ""],
        ["--description", " \n "],
        ["--description", "점검", "--company", "0"],
        ["--description", "점검", "--timeout", "soon"],
    ],
)
def test_create_checks_its_options(artex, run, extra):
    assert run(*CREATE, *extra).code == 2
    assert artex.requests == []


def test_pause_and_resume(artex, run):
    seed(artex)
    assert run("task", "pause", "7").code == 0  # 멈추기만 하므로 묻지 않는다
    assert artex.tasks[0]["status"] == "paused"
    data = run("task", "resume", "7", "--yes", "--json").json
    assert (data["id"], data["status"]) == ("7", "running")
    bodies = [r.json for r in artex.sent("POST", "/api/tasks/7/control")]
    assert bodies == [{"action": "pause"}, {"action": "resume"}]


def test_refused_control(artex, run):
    seed(artex)
    result = run("task", "pause", "8")
    assert result.code == 1
    assert "Artex 오류 (HTTP 409): The task is already paused" in result.err
    assert run("task", "resume", "9", "--yes").code == 1
    assert run("task", "pause", "99").code == 1


def test_company_list(artex, run):
    scope = [
        {"id": 1, "company_id": 1, "kind": "domain", "domain": "a.example", "raw": "a.example"},
        {"id": 2, "company_id": 1, "kind": "cidr", "net": "10.0.0.0/8", "raw": "10.0.0.0/8"},
    ]
    artex.add_company(1, "가나다회사", scope=scope, asset_count=42)
    result = run("company", "list")
    assert result.code == 0
    header = result.out.splitlines()[0]
    for column in ("ID", "이름", "자산 수", "범위"):
        assert column in header
    row = line_with(result.out, "가나다회사")
    assert "42" in row
    assert "a.example" in row
    assert rows(run("company", "list", "--json").json, "companies")[0]["asset_count"] == 42


def test_company_list_can_be_null(artex, run):
    result = run("company", "list")
    assert result.code == 0
    assert "없습니다" in result.out
    assert rows(run("company", "list", "--json").json, "companies") == []


def test_text_that_is_not_utf8_never_starts_a_test(artex, run):
    """cp949 파일을 $(cat ...)으로 넣으면 범위 설명이 깨진 채 공격이 시작된다."""
    broken = "결제 금지".encode("cp949").decode("utf-8", "surrogateescape")
    result = run(
        "task", "create", "--target", "https://a.example.com", "--description", broken, "--yes"
    )
    assert result.code == 2
    assert "UTF-8" in result.err
    assert artex.requests == []


@pytest.mark.parametrize(
    ("sent", "shown"),
    [
        ("2026-12-30T18:30:00Z", "2026-12-31 03:30"),
        ("2026-12-30T18:30:00.123456789Z", "2026-12-31 03:30"),
        ("2026-12-30T18:30:00+09:00", "2026-12-30 18:30"),
    ],
)
def test_times_are_shown_in_local_time(artex, run, sent, shown):
    """서버 컨테이너는 보통 UTC로 답한다."""
    artex.add_task(7, created_at=sent)
    assert shown in run("task", "list").out


def test_report_error_other_than_a_missing_task(artex, run):
    artex.replies["GET", "/api/report"] = json_reply({"error": "render failed"}, 500)
    result = run("task", "report", "7")
    assert result.code == 1
    assert "render failed" in result.err
