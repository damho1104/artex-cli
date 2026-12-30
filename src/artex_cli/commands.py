"""명령 하나에 함수 하나."""

import getpass
import re
import sys
from argparse import Namespace
from datetime import datetime
from itertools import product
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from artex_cli import api, output, store
from artex_cli.errors import ApiError, CliError, UsageError

SEVERITIES = ("critical", "high", "medium", "low")
FINDING_STATUSES = (
    "pending",
    "in_progress",
    "confirmed",
    "resolved",
    "fixed",
    "false_positive",
    "ignored",
    "duplicate",
    "risk_accepted",
)
TASK_STATUSES = ("created", "queued", "running", "paused", "done", "failed", "timeout")
EXPORT_EXTENSIONS = {"csv": "csv", "json": "json", "md-single": "md", "md-zip": "zip"}

FINDINGS = "/api/exploration/findings"
PAGE_SIZE = 200
NOTES_MAX = 4000


def _time(value: str | None) -> str:
    """이 컴퓨터의 시간대로 바꾼다. 서버 컨테이너는 보통 UTC로 답한다."""
    if not value:
        return ""
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError):
        return value


def _severity_counts(counts: dict[str, int]) -> str:
    return "/".join(str(counts[s]) for s in SEVERITIES)


def _confirm(yes: bool, action: str) -> None:
    if yes:
        return
    warning = f"실제 대상에 테스트 요청을 보냅니다. {action}"
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise UsageError(f"{warning}\n실행하려면 --yes를 붙이세요.")
    answer = input(output.clean(f"{warning}\n계속할까요? [y/N] "))
    if answer.strip().lower() not in ("y", "yes"):
        raise CliError("취소했습니다")


# 계정


def login(args: Namespace) -> None:
    if not args.password_stdin and not sys.stdin.isatty():
        raise UsageError(
            "여기서는 비밀번호를 입력받을 수 없습니다. 본인 터미널에서 직접 실행하세요: artex login"
        )
    try:
        saved = store.load()
    except CliError:
        saved = None  # 깨진 파일은 이번 로그인으로 덮어쓴다.
    url = args.url
    if url is None:
        url = saved.url if saved else ""
        if not args.password_stdin:
            default = f" [{url}]" if url else ""
            url = input(f"Artex 주소{default}: ").strip() or url
        if not url:
            raise UsageError(f"Artex 주소가 필요합니다. 예: artex login --url {api.EXAMPLE_URL}")
    url = api.normalize_url(url)
    version = api.check_server(url)
    if args.password_stdin:
        try:
            password = sys.stdin.buffer.read().decode("utf-8")
        except UnicodeDecodeError:
            # 원래 예외에는 비밀번호가 들어 있어 잇지 않는다.
            raise UsageError("비밀번호가 UTF-8이 아닙니다. UTF-8로 바꿔 주세요.") from None
        password = password.removesuffix("\n").removesuffix("\r")
    else:
        password = getpass.getpass("비밀번호: ")
    if not password:
        raise UsageError("비밀번호가 비어 있습니다.")
    token = api.login(url, password)
    with store.lock():
        store.save(store.Credentials(url, password, token))
    output.print_text(f"로그인했습니다: {url} (Artex {version})")
    output.print_text(f"저장 위치: {store.path()}")


def logout(args: Namespace) -> None:
    with store.lock():
        cleared = store.clear()
    if cleared:
        output.print_text("로그아웃했습니다. 저장된 주소와 비밀번호를 지웠습니다.")
    else:
        output.print_text("이미 로그아웃된 상태입니다.")


def status(args: Namespace) -> None:
    client = api.connect()
    version = api.check_server(client.url)
    findings = client.get(f"{FINDINGS}/stats")
    if args.json:
        output.print_json(
            {"url": client.url, "version": version, "logged_in": True, "findings": findings}
        )
        return
    output.print_fields(
        [
            ("주소", client.url),
            ("버전", version),
            ("로그인", "됨"),
            ("취약점", f"전체 {findings['total']}건, 확인 전 {findings['pending']}건"),
            ("심각/높음/중간/낮음", _severity_counts(findings)),
        ]
    )


# 작업


def _task_not_found(task_id: int) -> CliError:
    return CliError(f"작업 {task_id}을(를) 찾을 수 없습니다")


def task_list(args: Namespace) -> None:
    data = api.connect().get("/api/tasks")
    tasks = data["tasks"] or []
    if args.status:
        tasks = [t for t in tasks if t["status"] == args.status]
    if args.json:
        output.print_json({**data, "tasks": tasks})
        return
    if not tasks:
        output.print_text("작업이 없습니다.")
        return
    output.print_table(
        ["ID", "상태", "이름", "발견(심각/높음/중간/낮음)", "목표", "생성"],
        [
            [
                t["id"],
                t["status"],
                t["name"] or t["description"].strip().partition("\n")[0],
                _severity_counts(t["findings"]),
                f"{t['goals_met']}/{t['goals_total']}",
                _time(t["created_at"]),
            ]
            for t in tasks
        ],
    )


def task_show(args: Namespace) -> None:
    client = api.connect()
    # /api/tasks/{id}는 발견과 목표 수를 항상 0으로 돌려준다. 목록에서 찾는다.
    tasks = client.get("/api/tasks")["tasks"] or []
    task = next((t for t in tasks if t["id"] == str(args.id)), None)
    if task is None:
        raise _task_not_found(args.id)
    goals = client.get(f"/api/tasks/{args.id}/goals")["goals"] or []
    constraints = client.get(f"/api/tasks/{args.id}/constraints")["constraints"] or []
    if args.json:
        output.print_json({"task": task, "goals": goals, "constraints": constraints})
        return
    output.print_fields(
        [
            ("ID", task["id"]),
            ("이름", task["name"]),
            ("상태", task["status"]),
            ("생성", _time(task["created_at"])),
            ("완료", _time(task["completed_at"])),
            ("발견(심각/높음/중간/낮음)", _severity_counts(task["findings"])),
            ("목표", f"{task['goals_met']}/{task['goals_total']}"),
        ]
    )
    output.print_text(f"\n설명\n{task['description']}")
    # 표로 그리면 긴 내용이 잘린다.
    for title, rows, key in (("목표", goals, "state"), ("제약", constraints, "kind")):
        if rows:
            output.print_text(f"\n{title}")
            for row in rows:
                output.print_text(f"- [{row[key]}] {output.one_line(row['text'])}")


def task_coverage(args: Namespace) -> None:
    data = api.connect().get(f"/api/tasks/{args.id}/coverage")
    if args.json:
        output.print_json(data)
        return
    if not data["enabled"]:
        output.print_text("이 작업은 커버리지 계산이 꺼져 있습니다.")
    # pct는 0~1 사이의 비율이고, 대상 자산이 없으면 null이다.
    if data["pct"] is None:
        percent = "해당 없음"
    else:
        percent = f"{data['pct'] * 100:.1f}%".replace(".0%", "%")
    output.print_text(f"커버리지: {percent} (테스트 {data['tested']} / 전체 {data['denominator']})")
    if data["by_type"]:
        output.print_table(
            ["종류", "테스트", "전체"],
            [[t["type"], t["tested"], t["total"]] for t in data["by_type"]],
        )


def task_report(args: Namespace) -> None:
    if args.output:
        output.check_new_file(args.output)
    try:
        report = api.connect().get_raw("/api/report", {"task": args.id})
    except ApiError as e:
        if e.status != 404:
            raise
        # 서버 문구는 "no active task"라 없는 작업이라는 뜻이 드러나지 않는다.
        raise _task_not_found(args.id) from None
    if args.output:
        output.write_new_file(args.output, report)
    else:
        output.print_text(report.decode("utf-8", "replace").rstrip("\n"))


def task_create(args: Namespace) -> None:
    # 서버는 설명에서 첫 URL을 대상으로 삼는다. 공백이나 따옴표 앞까지만 읽고,
    # 소문자 http(s)만 알아본다. 그 URL을 해석하지 못하면 설명 속의 다른 IP나 도메인을
    # 대상으로 삼으므로, 서버가 확실히 읽을 수 있는 주소만 보낸다.
    valid = re.fullmatch(r"https?://([^\s'\"%\x00-\x1f\x7f]|%[0-9a-fA-F]{2})+", args.target)
    try:
        parts = urlsplit(args.target)
        valid = valid and re.fullmatch(r"[\w.:\[\]-]+", parts.netloc)
        valid = valid and parts.hostname and parts.port != 0
    except ValueError:
        valid = None
    if not valid:
        raise UsageError(
            "--target에는 http:// 또는 https://로 시작하는 전체 주소가 필요합니다. "
            "예: https://example.com\n"
            "공백, 따옴표, 사용자 이름은 넣을 수 없고 % 기호는 %25로 씁니다."
        )
    if not args.description.strip():
        raise UsageError("--description이 비어 있습니다.")
    # 대상이 맨 앞에 오고 바로 줄이 바뀌어야 설명 속 다른 주소나 글자가 대상에 섞이지 않는다.
    body: dict[str, Any] = {"description": f"대상: {args.target}\n{args.description}"}
    optional = {
        "goal": args.goal,
        "name": args.name,
        "company_ids": args.company,
        "timeout_seconds": args.timeout,
    }
    body.update({key: value for key, value in optional.items() if value is not None})
    _confirm(args.yes, f"{args.target} 에 대한 침투 테스트가 바로 시작됩니다.")
    task = api.connect().post("/api/tasks", body)
    if args.json:
        output.print_json(task)
        return
    output.print_text(f"작업을 만들었습니다: {task['id']} (상태 {task['status']})")
    output.print_text(f"진행 확인: artex task show {task['id']}")


def _control(args: Namespace, action: str) -> None:
    result = api.connect().post(f"/api/tasks/{args.id}/control", {"action": action})
    if args.json:
        output.print_json(result)
    else:
        output.print_text(f"작업 {result['id']}: {result['status']}")


def task_pause(args: Namespace) -> None:
    _control(args, "pause")


def task_resume(args: Namespace) -> None:
    _confirm(args.yes, f"작업 {args.id}의 침투 테스트를 다시 시작합니다.")
    _control(args, "resume")


# 취약점


def _finding_id(finding: dict[str, Any]) -> str:
    return finding.get("finding_id") or finding["id"]


def _severity_rank(finding: dict[str, Any]) -> int:
    severity = finding["severity"]
    return SEVERITIES.index(severity) if severity in SEVERITIES else len(SEVERITIES)


def _fetch_findings(
    client: api.Client, params: dict[str, Any], limit: int | None
) -> tuple[list[dict[str, Any]], int]:
    size = PAGE_SIZE if limit is None else min(limit, PAGE_SIZE)
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        # page와 limit이 없으면 서버가 필터를 모두 무시한다.
        data = client.get(FINDINGS, {**params, "page": page, "limit": size})
        batch, total = data["items"] or [], data["total"]
        items += batch
        if not batch or len(items) >= total or (limit is not None and len(items) >= limit):
            return items, total
        page += 1


def finding_list(args: Namespace) -> None:
    client = api.connect()
    limit = None if args.all else args.limit
    # 서버는 심각도와 상태를 하나씩만 받는다. 여러 개면 조합마다 따로 조회해 합친다.
    combinations = list(product(args.severity or [None], args.status or [None]))
    items: list[dict[str, Any]] = []
    total = 0
    for severity, finding_status in combinations:
        params = {
            "severity": severity,
            "status": finding_status,
            "task_id": args.task,
            "vulnclass": args.type,
            "q": args.q,
            "sort": args.sort,
        }
        found, count = _fetch_findings(client, params, limit)
        items += found
        total += count
    if len(combinations) > 1:
        items.sort(
            key=lambda f: (datetime.fromisoformat(f["ts"]), int(_finding_id(f))), reverse=True
        )
        if args.sort == "severity":
            items.sort(key=_severity_rank)
    items = items[:limit]

    if args.json:
        output.print_json(
            {
                "total": total,
                "count": len(items),
                "items": [
                    {
                        "id": _finding_id(f),
                        "severity": f["severity"],
                        "status": f["status"],
                        "name": f.get("name", ""),
                        "vulnclass": f["vulnclass"],
                        "task_id": f.get("task_id"),
                        "assets": [a["label"] for a in f.get("assets") or []],
                        "created_at": f["ts"],
                    }
                    for f in items
                ],
            }
        )
        return
    if not items:
        output.print_text("발견된 취약점이 없습니다.")
        return
    output.print_table(
        ["ID", "심각도", "상태", "작업", "이름", "대상"],
        [
            [
                _finding_id(f),
                f["severity"],
                f["status"],
                f.get("task_id"),
                f.get("name") or f["vulnclass"],
                _asset_cell(f.get("assets") or []),
            ]
            for f in items
        ],
    )
    more = " (더 보려면 --limit N 또는 --all)" if len(items) < total else ""
    output.print_text(f"{len(items)}건 표시 / 전체 {total}건{more}")


def _asset_cell(assets: list[dict[str, Any]]) -> str:
    if not assets:
        return ""
    rest = f" +{len(assets) - 1}" if len(assets) > 1 else ""
    return output.shorten(assets[0]["label"], output.CELL_WIDTH - len(rest)) + rest


def finding_show(args: Namespace) -> None:
    finding = api.connect().get(f"{FINDINGS}/{args.id}")
    if args.json:
        output.print_json(finding)
        return
    output.print_fields(
        [
            ("ID", _finding_id(finding)),
            ("이름", finding.get("name")),
            ("종류", finding["vulnclass"]),
            ("심각도", finding["severity"]),
            ("상태", finding["status"]),
            ("작업", finding.get("task_id")),
            ("대상", ", ".join(a["label"] for a in finding.get("assets") or [])),
            ("발견", _time(finding["ts"])),
        ]
    )
    for title, key in (("요약", "summary"), ("증거", "evidence"), ("보고서", "report")):
        if text := finding.get(key):
            output.print_text(f"\n[{title}]\n{text}")


def finding_stats(args: Namespace) -> None:
    data = api.connect().get(f"{FINDINGS}/stats")
    if args.json:
        output.print_json(data)
        return
    output.print_fields(
        [
            ("전체", data["total"]),
            ("확인 전", data["pending"]),
            ("심각", data["critical"]),
            ("높음", data["high"]),
            ("중간", data["medium"]),
            ("낮음", data["low"]),
            ("종류", ", ".join(data["vulnclasses"] or [])),
        ]
    )
    if data["tasks"]:
        output.print_text("")
        output.print_table(
            ["작업", "이름", "건수"],
            [[t["id"], t["name"] or t["description"], t["count"]] for t in data["tasks"]],
        )


def finding_export(args: Namespace) -> None:
    filters = {
        "severity": args.severity,
        "status": args.status,
        "task_id": args.task,
        "vulnclass": args.type,
        "q": args.q,
    }
    filters = {key: value for key, value in filters.items() if value}
    file = args.output or Path(
        f"findings-{datetime.now():%Y%m%d-%H%M%S}.{EXPORT_EXTENSIONS[args.format]}"
    )
    output.check_new_file(file)
    params = {"format": args.format, "scope": "filtered" if filters else "all", **filters}
    output.write_new_file(file, api.connect().get_raw(f"{FINDINGS}/export", params))


def finding_set_status(args: Namespace) -> None:
    client = api.connect()
    path = f"{FINDINGS}/{args.id}"
    old = client.get(path)["status"]
    finding = client.patch(path, {"status": args.status})
    if args.json:
        output.print_json(finding)
    else:
        output.print_text(f"{args.id}: {old} -> {finding['status']}")


def finding_retest(args: Namespace) -> None:
    notes = (args.notes or "").strip()
    if len(notes) > NOTES_MAX:
        raise UsageError(f"--notes는 {NOTES_MAX}자까지 쓸 수 있습니다. 지금 {len(notes)}자입니다.")
    _confirm(args.yes, f"취약점 {args.id}의 공격을 다시 실행해 재검증합니다.")
    body = {"notes": notes} if notes else {}
    result = api.connect().post(f"{FINDINGS}/{args.id}/retests", body)
    if args.json:
        output.print_json(result)
        return
    retest = result["retest"]
    if result["created"]:
        output.print_text(f"재검증을 시작했습니다: {retest['id']} (상태 {retest['status']})")
    else:
        unused = " 이번에 쓴 메모는 전달되지 않았습니다." if notes else ""
        output.print_text(
            f"이미 재검증이 진행 중입니다: {retest['id']} (상태 {retest['status']}).{unused}"
        )
    output.print_text(f"결과 확인: artex finding retests {args.id}")


def finding_retests(args: Namespace) -> None:
    client = api.connect()
    if args.id is None:
        data = client.get(f"{FINDINGS}/retests/active")
        empty = "진행 중인 재검증이 없습니다."
        headers = ["ID", "취약점", "상태"]
        keys = ["id", "finding_id", "status"]
    else:
        data = client.get(f"{FINDINGS}/{args.id}/retests")
        empty = "재검증 기록이 없습니다."
        headers = ["ID", "상태", "판정", "생성", "종료", "요약"]
        keys = ["id", "status", "verdict", "created_at", "finished_at", "summary"]
    retests = data["retests"] or []
    if args.json:
        output.print_json({"retests": retests})
    elif not retests:
        output.print_text(empty)
    else:
        output.print_table(
            headers,
            [[_time(r[k]) if k.endswith("_at") else r[k] for k in keys] for r in retests],
        )


# 회사


def _scope(rows: list[dict[str, Any]]) -> str:
    # 종류에 따라 셋 중 하나에만 값이 있다. raw는 사람이 입력한 원문이다.
    return ", ".join(r.get("domain") or r.get("net") or r.get("value") or r["raw"] for r in rows)


def company_list(args: Namespace) -> None:
    # 회사가 없으면 서버는 []가 아니라 null을 보낸다.
    companies = api.connect().get("/api/companies") or []
    if args.json:
        output.print_json(companies)
    elif not companies:
        output.print_text("등록된 회사가 없습니다.")
    else:
        output.print_table(
            ["ID", "이름", "자산 수", "범위"],
            [
                [
                    c["id"],
                    c["name"],
                    c["asset_count"],
                    _scope(c["scope"] or []),
                ]
                for c in companies
            ],
        )
