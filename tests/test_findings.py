import json
import re

import pytest
from fake_artex import SEVERITIES, STATUSES, by_severity, json_reply, newest_first
from helpers import line_with, rows

LIST = ("GET", "/api/exploration/findings")
EXPORT = ("GET", "/api/exploration/findings/export")
ITEM_KEYS = {
    "id",
    "severity",
    "status",
    "name",
    "vulnclass",
    "task_id",
    "assets",
    "created_at",
}


@pytest.fixture
def many(artex):
    """450건. 같은 시각이 세 건씩 있어 번호로도 정렬해야 한다."""
    for i in range(1, 451):
        artex.add_finding(
            i,
            severity=SEVERITIES[i % 4],
            status=STATUSES[i % 3],
            vulnclass=("SQLi", "XSS")[i % 2],
            task_id=str(7 + i % 2),
            ts=f"2026-12-{1 + i // 180:02}T{i // 3 % 60 // 3:02}:{i // 3 % 60:02}:00+09:00",
        )
    return artex


def ids(result) -> list[str]:
    return [str(item["id"]) for item in result.json["items"]]


def expected(findings) -> list[str]:
    return [finding["id"] for finding in findings]


# --- 목록


def test_list_text(artex, run):
    assets = [{"id": str(i), "type": "service", "label": f"https://a{i}.test"} for i in range(3)]
    artex.add_finding(3, severity="critical", name="예시 취약점 이름", assets=assets)
    artex.add_finding(4, severity="low", name="", vulnclass="정보 노출", task_id="", assets=[])
    result = run("finding", "list")
    assert result.code == 0
    header = result.out.splitlines()[0]
    for column in ("ID", "심각도", "상태", "작업", "이름", "대상"):
        assert column in header
    row = line_with(result.out, "예시 취약점 이름")
    assert row.split()[0] == "3"
    assert "https://a0.test" in row
    assert "+2" in row
    assert "https://a1.test" not in row
    assert line_with(result.out, "정보 노출").split()[0] == "4"  # 이름이 없으면 유형
    assert "2건 표시 / 전체 2건" in result.out
    assert "EVIDENCE" not in result.text
    assert "REPORT" not in result.text


def test_list_json(artex, run):
    artex.add_finding(3, severity="critical")
    artex.add_finding(4, name="", task_id="", assets=[])
    result = run("finding", "list", "--json")
    data = result.json
    assert data.keys() == {"total", "count", "items"}
    assert (data["total"], data["count"]) == (2, 2)
    assert all(item.keys() == ITEM_KEYS for item in data["items"])
    first, second = data["items"]
    assert first["assets"] == ["https://target.example.com"]
    assert first["created_at"] == "2026-12-30T12:00:00+09:00"
    assert str(first["task_id"]) == "7"
    assert (second["task_id"], second["assets"]) == (None, [])
    assert "EVIDENCE" not in result.out
    assert "REPORT" not in result.out


def test_empty_list(artex, run):
    result = run("finding", "list")
    assert result.code == 0
    assert "없습니다" in result.out
    assert run("finding", "list", "--json").json == {"total": 0, "count": 0, "items": []}


def test_default_is_fifty_by_severity(many, run):
    result = run("finding", "list", "--json")
    assert ids(result) == expected(by_severity(many.findings))[:50]
    assert (result.json["total"], result.json["count"]) == (450, 50)

    text = run("finding", "list")
    assert "50건 표시 / 전체 450건" in text.out
    assert "--all" in text.text or "--limit" in text.text


@pytest.mark.parametrize("limit", [1, 200, 201, 250, 449, 1000])
def test_limit_across_pages(many, run, limit):
    result = run("finding", "list", "--limit", str(limit), "--json")
    assert ids(result) == expected(by_severity(many.findings))[:limit]
    assert result.json["total"] == 450
    assert result.json["count"] == min(limit, 450)


def test_all(many, run):
    result = run("finding", "list", "--all", "--sort", "time", "--json")
    assert ids(result) == expected(newest_first(many.findings))
    text = run("finding", "list", "--all")
    assert "450건 표시 / 전체 450건" in text.out


@pytest.mark.parametrize("sort", ["severity", "time"])
@pytest.mark.parametrize("limit", ["7", "120", "all"])
def test_several_values_are_merged(many, run, sort, limit):
    count = ["--all"] if limit == "all" else ["--limit", limit]
    filters = ["--severity", "low, critical,low", "--status", "pending,in_progress"]
    result = run("finding", "list", *filters, "--sort", sort, *count, "--json")
    matching = [
        f
        for f in many.findings
        if f["severity"] in ("low", "critical") and f["status"] in ("pending", "in_progress")
    ]
    order = by_severity if sort == "severity" else newest_first
    cut = None if limit == "all" else int(limit)
    assert ids(result) == expected(order(matching))[:cut]
    assert result.json["total"] == len(matching)

    # 서버는 값 하나만 이해하므로 조합마다 한 번씩 묻는다. 겹친 값은 한 번만 센다.
    asked = {(r.query["severity"], r.query["status"]) for r in many.sent(*LIST)}
    assert asked == {(a, b) for a in ("low", "critical") for b in ("pending", "in_progress")}


def test_every_list_request_avoids_the_server_traps(many, run):
    run("finding", "list")
    run("finding", "list", "--severity", "high,low", "--task", "7", "--limit", "300")
    run("finding", "list", "--all", "--type", "XSS", "-q", "요약")
    for request in many.sent(*LIST):
        assert int(request.query["page"]) >= 1
        assert 1 <= int(request.query["limit"]) <= 200
        assert "task" not in request.query  # 노드 번호가 섞여 나오고 필터가 무시된다


def test_other_filters(many, run):
    result = run("finding", "list", "--task", "007", "--type", "SQLi", "--all", "--json")
    matching = [f for f in many.findings if f["task_id"] == "7" and f["vulnclass"] == "SQLi"]
    assert ids(result) == expected(by_severity(matching))
    assert many.sent(*LIST)[0].query["task_id"] == "7"

    assert ids(run("finding", "list", "-q", "취약점 44", "--sort", "time", "--json")) == expected(
        newest_first([f for f in many.findings if "취약점 44" in f["name"]])
    )
    assert run("finding", "list", "--type", "xss", "--json").json["total"] == 0


def test_unusual_severity_comes_last(artex, run):
    artex.add_finding(1, severity="low", status="pending")
    artex.add_finding(2, severity="info", status="confirmed", name="표준이 아닌 심각도")
    artex.add_finding(3, severity="", status="pending")
    artex.add_finding(4, severity="critical", status="confirmed")
    argv = ["finding", "list", "--status", "pending,confirmed"]
    assert ids(run(*argv, "--json")) == ["4", "1", "3", "2"]
    assert "info" in line_with(run(*argv).out, "표준이 아닌 심각도")


def test_stops_when_rows_run_out_before_total(many, run):
    many.missing_rows = 30
    result = run("finding", "list", "--all", "--json")
    assert result.code == 0
    assert result.json["count"] == 450
    assert len(many.sent(*LIST)) <= 5


@pytest.mark.parametrize(
    ("argv", "allowed"),
    [
        (["--severity", "high,urgent"], SEVERITIES),
        (["--severity", "info"], SEVERITIES),
        (["--status", "pending,open"], STATUSES),
        (["--sort", "name"], ("severity", "time")),
    ],
)
def test_bad_filter_lists_the_allowed_values(artex, run, argv, allowed):
    result = run("finding", "list", *argv)
    assert result.code == 2
    assert all(value in result.err for value in allowed)
    assert artex.requests == []


@pytest.mark.parametrize(
    "argv",
    [
        ["--limit", "0"],
        ["--limit", "-5"],
        ["--limit", "many"],
        ["--limit", "5", "--all"],
        ["--task", "abc"],
        ["--task", "0"],
    ],
)
def test_bad_options(artex, run, argv):
    assert run("finding", "list", *argv).code == 2
    assert artex.requests == []


# --- 하나 보기, 통계


def test_show(artex, run):
    artex.add_finding(
        3,
        severity="critical",
        name="예시 취약점 이름",
        evidence="요청 1\n요청 2",
        report="# 상세\n\n본문",
    )
    result = run("finding", "show", "3")
    assert result.code == 0
    for text in ("예시 취약점 이름", "SQLi", "요약 3", "요청 1\n", "요청 2", "# 상세", "본문"):
        assert text in result.out
    assert run("finding", "show", "3", "--json").json == artex.findings[0]


def test_show_without_optional_fields(artex, run):
    artex.add_finding(3, name="", task_id="", task_description="", assets=[], report="")
    assert run("finding", "show", "3").code == 0


def test_show_unknown(artex, run):
    result = run("finding", "show", "99")
    assert result.code == 1
    assert "404" in result.err


@pytest.mark.parametrize("bad", ["0", "-3", "abc", "3/retests", ""])
@pytest.mark.parametrize(
    "command", [["show"], ["retests"], ["retest", "--yes"], ["set-status", "--json"]]
)
def test_bad_id(artex, run, command, bad):
    extra = ["fixed"] if command[0] == "set-status" else []
    assert run("finding", *command, bad, *extra).code == 2
    assert artex.requests == []


def test_stats(artex, run):
    artex.add_task(7, name="야간 점검")
    artex.add_task(8, name="발견 없는 작업")
    for i in range(1, 14):
        artex.add_finding(i, severity="medium", status="fixed")
    result = run("finding", "stats")
    assert result.code == 0
    assert "13" in result.out
    data = run("finding", "stats", "--json").json
    assert (data["total"], data["pending"], data["medium"]) == (13, 0, 13)
    assert data["vulnclasses"] == ["SQLi"]
    assert [(task["id"], task["count"]) for task in data["tasks"]] == [(7, 13)]


# --- 내보내기


@pytest.mark.parametrize(
    ("kind", "suffix"), [("csv", "csv"), ("json", "json"), ("md-single", "md"), ("md-zip", "zip")]
)
def test_export_default_name(artex, run, monkeypatch, tmp_path, kind, suffix):
    artex.add_finding(3)
    folder = tmp_path / "work"
    folder.mkdir()
    monkeypatch.chdir(folder)
    result = run("finding", "export", "--format", kind)
    assert result.code == 0
    [file] = folder.iterdir()
    assert re.fullmatch(rf"findings-\d{{8}}-\d{{6}}\.{suffix}", file.name)
    assert file.name in result.out
    assert re.search(r"\d", result.out.replace(str(file), "").replace(file.name, ""))  # 크기
    [request] = artex.sent(*EXPORT)
    assert request.query == {"format": kind, "scope": "all"}


def test_export_keeps_the_bytes(artex, run, tmp_path):
    artex.add_finding(3, name="줄\r\n바꿈 \x1b[0m")
    file = tmp_path / "a.csv"
    assert run("finding", "export", "--format", "csv", "-o", str(file)).code == 0
    content = file.read_bytes()
    assert content.startswith(b"\xef\xbb\xbf")
    assert "줄\r\n바꿈 \x1b[0m".encode() in content


def test_export_with_filters(artex, run, tmp_path):
    artex.add_finding(3, severity="high", task_id="7")
    artex.add_finding(4, severity="low", task_id="7")
    file = tmp_path / "a.json"
    filters = ["--severity", "high", "--status", "pending", "--task", "07", "--type", "SQLi"]
    argv = ["finding", "export", "--format", "json", "-o", str(file), *filters, "-q", "취약점"]
    assert run(*argv).code == 0
    assert [f["id"] for f in json.loads(file.read_bytes())] == ["3"]
    [request] = artex.sent(*EXPORT)
    assert request.query == {
        "format": "json",
        "scope": "filtered",
        "severity": "high",
        "status": "pending",
        "task_id": "7",
        "vulnclass": "SQLi",
        "q": "취약점",
    }


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--format", "pdf"],
        ["--format", "csv", "--severity", "high,low"],
        ["--format", "csv", "--status", "open"],
        ["--format", "csv", "--task", "abc"],
    ],
)
def test_export_checks_its_options(artex, run, monkeypatch, tmp_path, argv):
    monkeypatch.chdir(tmp_path)
    assert run("finding", "export", *argv).code == 2
    assert artex.sent(*EXPORT) == []


# --- 상태 바꾸기, 재검증


def test_set_status(artex, run):
    artex.add_finding(3)
    result = run("finding", "set-status", "3", "fixed")
    assert result.code == 0
    assert "3: pending -> fixed" in result.out
    [request] = artex.sent("PATCH", "/api/exploration/findings/3")
    assert request.json == {"status": "fixed"}

    data = run("finding", "set-status", "3", "false_positive", "--json").json
    assert data["status"] == "false_positive"
    assert artex.findings[0]["status"] == "false_positive"


def test_set_status_errors(artex, run):
    artex.add_finding(3)
    result = run("finding", "set-status", "3", "done")
    assert result.code == 2
    assert "risk_accepted" in result.err
    assert artex.requests == []
    assert run("finding", "set-status", "99", "fixed").code == 1


def test_retest(artex, run):
    artex.add_finding(3)
    result = run("finding", "retest", "3", "--yes")
    assert result.code == 0
    assert "artex finding retests 3" in result.out
    [request] = artex.sent("POST", "/api/exploration/findings/3/retests")
    assert request.json == {}  # 본문이 비면 서버가 400을 낸다


def test_retest_with_notes(artex, run):
    artex.add_finding(3)
    notes = "가" * 4000
    data = run("finding", "retest", "3", "--notes", notes, "--yes", "--json").json
    assert data["created"] is True
    assert data["retest"]["notes"] == notes

    result = run("finding", "retest", "3", "--notes", notes + "가", "--yes")
    assert result.code == 2
    assert "4000" in result.err.replace(",", "")
    assert len(artex.sent("POST", "/api/exploration/findings/3/retests")) == 1


def test_retest_already_running(artex, run):
    artex.add_finding(3)
    artex.add_retest(41, 3, status="running", notes="먼저 온 메모")
    result = run("finding", "retest", "3", "--notes", "새 메모", "--yes")
    assert result.code == 0
    assert "이미" in result.text
    assert "메모" in result.text  # 새 메모는 쓰이지 않았다고 알린다
    assert "artex finding retests 3" in result.text
    assert run("finding", "retest", "3", "--yes", "--json").json["created"] is False


def test_retest_history(artex, run):
    artex.add_finding(3)
    artex.add_finding(4)
    artex.add_retest(41, 3, verdict="reproduced", summary="첫 결과", evidence="EVIDENCE")
    artex.add_retest(42, 3, verdict="fixed", summary="둘째 결과")
    artex.add_retest(43, 4, status="running")
    result = run("finding", "retests", "3")
    assert result.code == 0
    assert "41" in result.out
    assert "42" in result.out
    assert "43" not in result.out
    history = rows(run("finding", "retests", "3", "--json").json, "retests")
    assert [retest["id"] for retest in history] == [42, 41]


def test_running_retests(artex, run):
    artex.add_finding(3)
    artex.add_retest(41, 3)
    artex.add_retest(42, 3, status="running")
    result = run("finding", "retests")
    assert result.code == 0
    assert "42" in result.out
    assert "41" not in result.out
    active = rows(run("finding", "retests", "--json").json, "retests")
    assert [retest["id"] for retest in active] == [42]


@pytest.mark.parametrize("argv", [[], ["3"]])
def test_no_retests(artex, run, argv):
    artex.add_finding(3)
    result = run("finding", "retests", *argv)
    assert result.code == 0
    assert "없습니다" in result.out
    assert rows(run("finding", "retests", *argv, "--json").json, "retests") == []


def test_retest_configuration_error(artex, run):
    artex.add_finding(3)
    text = "The vulnerability revalidation agent is missing or disabled"
    failure = json_reply({"error": text}, 409)
    artex.replies["POST", "/api/exploration/findings/3/retests"] = failure
    result = run("finding", "retest", "3", "--yes")
    assert result.code == 1
    assert text in result.err  # 409는 '이미 실행 중'이라는 뜻이 아니다


@pytest.mark.parametrize("command", [("list",), ("export", "--format", "csv")])
@pytest.mark.parametrize(
    "option",
    [
        ("--type", ""),
        ("--type", " "),
        ("--type", "all"),
        ("-q", ""),
        ("-q", " "),
        ("--task", str(2**63)),
    ],
)
def test_filters_the_server_would_ignore_are_refused(
    artex, run, tmp_path, monkeypatch, command, option
):
    """서버는 이런 값을 오류 없이 무시하고 전체를 돌려준다."""
    monkeypatch.chdir(tmp_path)
    artex.add_finding(1)
    result = run("finding", *command, *option)
    assert result.code == 2
    assert option[0] in result.err
    assert artex.requests == []


def test_stats_without_findings(artex, run):
    result = run("finding", "stats")
    assert result.code == 0
    assert "건수" not in result.out  # 작업별 표는 보여 줄 것이 있을 때만 나온다
