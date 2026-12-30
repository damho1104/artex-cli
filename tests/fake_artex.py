"""Artex 0.3.15-global.1처럼 응답하는 시험용 서버.

실제 서버의 함정(잘못된 필터 무시, 쉼표 목록 0건, page/limit 없는 목록의 배열 응답 등)도
그대로 흉내 낸다. 127.0.0.1에서만 열린다.
"""

import base64
import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import sys
import threading
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

VERSION = "0.3.15-global.1"
PASSWORD = "correct horse"
SEVERITIES = ("critical", "high", "medium", "low")
STATUSES = (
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
ZERO_TOKENS = dict.fromkeys(
    ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"), 0
)
FINISHED = ("done", "failed", "timeout")
# 끝없이 요청하는 CLI가 시험을 멈춰 세우지 않게 하는 상한
MAX_REQUESTS = 300

DROP = object()  # 응답 없이 연결을 끊는다
HANG = object()  # 서버가 멈출 때까지 응답하지 않는다


@dataclass
class Request:
    method: str
    path: str
    raw_query: str
    headers: dict[str, str]
    body: bytes

    @property
    def query(self) -> dict[str, str]:
        # Go의 url.Values.Get처럼 같은 이름이 여러 번 오면 첫 값만 쓴다.
        parsed = parse_qs(self.raw_query, keep_blank_values=True)
        return {name: values[0] for name, values in parsed.items()}

    @property
    def json(self) -> Any:
        return json.loads(self.body)


@dataclass
class Reply:
    status: int = 200
    body: bytes = b""
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)


class ApiFailure(Exception):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(text)
        self.status = status
        self.text = text


def json_reply(value: Any, status: int = 200) -> Reply:
    return Reply(status, json.dumps(value, ensure_ascii=False).encode())


def severity_rank(finding: dict) -> int:
    severity = finding["severity"]
    return SEVERITIES.index(severity) if severity in SEVERITIES else len(SEVERITIES)


def newest_first(findings: list[dict]) -> list[dict]:
    return sorted(findings, key=lambda f: (f["ts"], int(f["id"])), reverse=True)


def by_severity(findings: list[dict]) -> list[dict]:
    return sorted(newest_first(findings), key=severity_rank)


def _to_int(text: str, default: int) -> int:
    """Go의 strconv처럼 64비트를 넘는 수도 숫자가 아닌 것으로 본다."""
    if not re.fullmatch(r"[+-]?[0-9]+", text):
        return default
    number = int(text)
    return number if -(2**63) <= number < 2**63 else default


def parse_target(text: str) -> str | None:
    """서버가 글에서 고르는 대상 하나(호스트와 포트).

    Go가 URL을 해석하지 못하면 글 어디에 있든 첫 IP를, 그것도 없으면 첫 도메인을 고른다.
    """
    if url := re.search(r"https?://([^\t\n\f\r '\"]+)", text):
        authority, path = re.match(r"([^/?#]*)([^?]*)", url[1]).groups()
        host = authority.rpartition("@")[2]
        good_host = r"(\[[0-9a-fA-F:.]+\]|[^:\\^`{|}%\x00-\x1f\x7f]+)(:[0-9]*)?"
        if re.fullmatch(good_host, host) and not re.search(r"%(?![0-9a-fA-F]{2})", path):
            return host.lower()
    ip = r"\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?::[0-9]{1,5})?"
    domain = r"\b(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}(?::[0-9]{1,5})?"
    found = re.search(ip, text) or re.search(domain, text)
    return found[0].lower() if found else None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class FakeArtex:
    def __init__(self, password: str = PASSWORD) -> None:
        self.requests: list[Request] = []
        self.replies: dict[tuple[str, str], Any] = {}  # (메서드, 경로) -> Reply | DROP | HANG
        # 요청을 처리하기 직전에 부른다. 그 사이 다른 프로세스가 한 일을 흉내 낼 때 쓴다.
        self.before: dict[tuple[str, str], Callable[[], object]] = {}

        self.initialized = True
        self.db_down = False
        self.failures = 0
        self.login_delay = 0.0  # 실제 서버는 비밀번호를 비교하는 데 시간이 걸린다
        self._blocked_until = 0.0
        self._jwt_key = secrets.token_bytes(16)
        self.set_password(password)

        self.tasks: list[dict] = []
        self.goals: dict[str, list[dict]] = {}
        self.constraints: dict[str, list[dict]] = {}
        self.coverage: dict[str, dict] = {}
        self.reports: dict[str, bytes] = {}
        self.targets: list[str | None] = []  # 새 작업의 설명에서 서버가 알아낸 대상
        self.active_task = ""
        self.findings: list[dict] = []
        self.missing_rows = 0  # total에만 있고 목록에는 없는 건수
        self.retests: list[dict] = []
        self.companies: list[dict] = []

        self._released = threading.Event()
        self._http = _Server(("127.0.0.1", 0), _Handler)
        self._http.artex = self
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}"
        self._thread = threading.Thread(target=self._http.serve_forever, args=(0.005,), daemon=True)

    def __enter__(self) -> "FakeArtex":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._released.set()
        self._http.shutdown()
        self._http.server_close()
        self._thread.join()

    # --- 시험에서 쓰는 도구

    def sent(self, method: str, path: str) -> list[Request]:
        return [r for r in self.requests if (r.method, r.path) == (method, path)]

    @property
    def logins(self) -> list[Request]:
        return self.sent("POST", "/api/auth/login")

    def set_password(self, password: str) -> None:
        # bcrypt처럼 매번 다른 해시가 나오므로 같은 비밀번호로 바꿔도 이전 토큰이 모두 무효가 된다.
        self.password = password
        self._hash = secrets.token_hex(8) + hashlib.sha256(password.encode()).hexdigest()

    def token(self, ttl: int = 7 * 86400) -> str:
        now = int(time.time())
        claims = {"sub": "ARTEX", "exp": now + ttl, "iat": now}
        head = _b64(b'{"alg":"HS256","typ":"JWT"}') + "." + _b64(json.dumps(claims).encode())
        return head + "." + self._sign(head)

    def expired_token(self) -> str:
        return self.token(ttl=-60)

    def block_logins(self) -> None:
        """같은 IP의 다른 사람이 5번 틀린 상태."""
        for _ in range(5):
            self._login_failed()

    def add_task(self, task_id: int, **values: Any) -> dict:
        task = {
            "id": str(task_id),
            "exploration_id": task_id + 500,
            "name": "",
            "pinned": False,
            "description": "대상: https://target.example.com",
            "goal": "",
            "status": "running",
            "created_at": "2026-12-30T12:00:00+09:00",
            "created_unix": 1798599600,
            "completed_at": "",
            "completed_unix": 0,
            "last_activity_unix": 1798599900,
            "paused": False,
            "queued": False,
            "tokens": {**ZERO_TOKENS, "input_tokens": 1200},
            "goals_total": 0,
            "goals_met": 0,
            "in_flight": 0,
            "findings": dict.fromkeys(SEVERITIES, 0),
            "llm_profile_ids": [],
            "llm_failover_state": "default",
            "source_task_ids": [],
            "company_ids": None,
            "coverage_enabled": True,
        } | values
        task["paused"] = task["status"] == "paused"
        self.tasks.append(task)
        return task

    def add_finding(self, finding_id: int, **values: Any) -> dict:
        finding = {
            "traffic_count": 1,
            "evidence_version": 1,
            "report_evidence_version": 1,
            "report_stale": False,
            "id": str(finding_id),
            "finding_id": str(finding_id),
            "vulnclass": "SQLi",
            "name": f"취약점 {finding_id}",
            "severity": "high",
            "status": "pending",
            "summary": f"요약 {finding_id}",
            "evidence": f"EVIDENCE-{finding_id}",
            "report": f"# REPORT-{finding_id}\n",
            "task_id": "7",
            "task_description": "작업 설명",
            "assets": [{"id": "1", "type": "service", "label": "https://target.example.com"}],
            "ts": "2026-12-30T12:00:00+09:00",
        } | values
        # omitempty 필드는 값이 없으면 키가 아예 없다.
        for key in ("name", "report", "task_id", "task_description", "assets"):
            if not finding[key]:
                del finding[key]
        self.findings.append(finding)
        return finding

    def add_retest(self, retest_id: int, finding_id: int, **values: Any) -> dict:
        retest = {
            "id": retest_id,
            "finding_id": finding_id,
            "conversation_id": retest_id + 900,
            "status": "completed",
            "verdict": "",
            "notes": "",
            "summary": "",
            "evidence": "",
            "error": "",
            "created_at": "2026-12-30T12:00:00.123456+09:00",
            "started_at": None,
            "finished_at": None,
        } | values
        self.retests.append(retest)
        return retest

    def add_company(self, company_id: int, name: str, **values: Any) -> dict:
        company = {
            "id": company_id,
            "name": name,
            "nkey": name.lower(),
            "created_at": "2026-12-01 12:34:56.789+00",
            "updated_at": "2026-12-01 12:34:56.789+00",
            "scope": [],
            "asset_count": 0,
        } | values
        self.companies.append(company)
        return company

    # --- 요청 처리

    def handle(self, request: Request) -> Any:
        self.requests.append(request)
        if len(self.requests) > MAX_REQUESTS:
            return json_reply({"error": "too many requests in one test"}, 500)
        if hook := self.before.get((request.method, request.path)):
            hook()
        reply = self.replies.get((request.method, request.path))
        if reply is HANG:
            self._released.wait(10)
            return DROP
        if reply is not None:
            return reply
        if not request.path.startswith("/api/"):
            return Reply(200, b"<!doctype html><title>ARTEX</title>", "text/html; charset=utf-8")
        exempt = request.path.startswith("/api/auth/") or request.path == "/api/health"
        if not exempt:
            token = self._request_token(request)
            if not token:
                return json_reply({"error": "Authentication is required"}, 401)
            if not self._valid(token):
                return json_reply({"error": "The token is invalid or has expired"}, 401)
        known_path = False
        for method, pattern, handler in ROUTES:
            match = re.fullmatch(pattern, request.path)
            if match and method == request.method:
                try:
                    return handler(self, request, *match.groups())
                except ApiFailure as failure:
                    return json_reply({"error": failure.text}, failure.status)
            known_path = known_path or match is not None
        # 라우터가 내는 오류는 JSON이 아니다.
        if known_path:
            return Reply(405, b"Method Not Allowed\n", "text/plain; charset=utf-8")
        return Reply(404, b"404 page not found\n", "text/plain; charset=utf-8")

    def _sign(self, head: str) -> str:
        # DB를 못 읽으면 빈 해시로 키를 만들기 때문에 멀쩡한 토큰도 401이 된다.
        key = hmac.digest(self._jwt_key, b"" if self.db_down else self._hash.encode(), "sha256")
        return _b64(hmac.digest(key, head.encode(), "sha256"))

    @staticmethod
    def _request_token(request: Request) -> str:
        authorization = request.headers.get("authorization", "")
        if authorization.startswith("Bearer "):
            return authorization.removeprefix("Bearer ")
        cookie = re.search(r"\bartex_token=([^;]+)", request.headers.get("cookie", ""))
        return cookie[1] if cookie else request.query.get("token", "")

    def _valid(self, token: str) -> bool:
        head, _, signature = token.rpartition(".")
        if not hmac.compare_digest(signature.encode(), self._sign(head).encode()):
            return False
        claims = head.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(claims + "=="))["exp"] > time.time()

    def _login_failed(self) -> None:
        self.failures += 1
        if self.failures >= 5:
            self._blocked_until = time.monotonic() + min(30 << (self.failures - 5), 600)

    @staticmethod
    def _body(request: Request) -> dict:
        if not request.body:
            raise ApiFailure(400, "EOF")
        try:
            return json.loads(request.body) or {}
        except ValueError as error:
            raise ApiFailure(400, "bad json: invalid character") from error

    def health(self, _: Request) -> Reply:
        return json_reply({"ok": True, "service": "artex", "version": VERSION})

    def login(self, request: Request) -> Reply:
        # 차단 중이면 맞는 비밀번호도 거절한다. Retry-After는 보내지 않는다.
        if time.monotonic() < self._blocked_until:
            raise ApiFailure(429, "Too many failed attempts. Try again later")
        body = self._body(request)
        time.sleep(self.login_delay)
        if self.db_down:
            raise ApiFailure(503, "The data source is temporarily unavailable. Try again shortly")
        if not self.initialized:
            raise ApiFailure(403, "The password has not been initialized. Set a password first")
        if (body.get("username"), body.get("password")) != ("ARTEX", self.password):
            self._login_failed()
            raise ApiFailure(401, "Incorrect username or password")
        self.failures = 0
        return json_reply({"token": self.token()})

    # 작업

    def _task(self, task_id: str) -> dict:
        # 문자열을 그대로 비교하므로 007은 7이 아니다.
        for task in self.tasks:
            if task["id"] == task_id:
                return task
        raise ApiFailure(404, "task not found")

    @staticmethod
    def _without_counts(task: dict) -> dict:
        zero = dict.fromkeys(("goals_total", "goals_met", "in_flight", "last_activity_unix"), 0)
        return task | zero | {"tokens": ZERO_TOKENS, "findings": dict.fromkeys(SEVERITIES, 0)}

    def list_tasks(self, _: Request) -> Reply:
        tasks = sorted(self.tasks, key=lambda t: (t["pinned"], int(t["id"])), reverse=True)
        return json_reply({"tasks": tasks, "active": self.active_task})

    def show_task(self, _: Request, task_id: str) -> Reply:
        return json_reply(self._without_counts(self._task(task_id)))

    def create_task(self, request: Request) -> Reply:
        # 빈 {}도 받아서 바로 시작한다. 모르는 필드는 조용히 무시한다.
        body = self._body(request)
        known = {company["id"] for company in self.companies}
        if not set(body.get("company_ids") or []) <= known:
            raise ApiFailure(400, "The linked company could not be found or is invalid")
        description = body.get("description", "")
        if not description.strip():
            description = "未命名任务"
        goal = body.get("goal", "")
        self.targets.append(parse_target(f"{description} {goal}"))
        task = self.add_task(
            max((int(t["id"]) for t in self.tasks), default=0) + 1,
            name=body.get("name", "").strip(),
            description=description,
            goal=goal,
            status="created",
            company_ids=body.get("company_ids") or None,
        )
        self.active_task = task["id"]
        return json_reply(self._without_counts(task), 201)

    def control_task(self, request: Request, task_id: str) -> Reply:
        task = self._task(task_id)
        action = self._body(request).get("action")
        if action not in ("pause", "resume"):
            raise ApiFailure(400, "action must be pause|resume")
        if task["status"] in FINISHED:
            raise ApiFailure(409, f"A terminated task cannot be {action}d")
        if action == "pause" and task["paused"]:
            raise ApiFailure(409, "The task is already paused")
        if action == "resume" and not task["paused"]:
            raise ApiFailure(409, "Only paused tasks can be resumed")
        task["paused"] = action == "pause"
        task["status"] = "paused" if task["paused"] else "running"
        keys = ("id", "paused", "queued", "status")
        return json_reply({key: task[key] for key in keys})

    def task_goals(self, _: Request, task_id: str) -> Reply:
        self._task(task_id)
        goals = sorted(self.goals.get(task_id, []), key=lambda g: int(g["id"]), reverse=True)
        return json_reply({"goals": goals})

    def task_constraints(self, _: Request, task_id: str) -> Reply:
        self._task(task_id)
        return json_reply({"constraints": self.constraints.get(task_id, [])})

    def task_coverage(self, _: Request, task_id: str) -> Reply:
        self._task(task_id)
        empty = {"enabled": True, "scope_rows": 0, "denominator": 0, "tested": 0}
        return json_reply(empty | {"pct": None, "by_type": []} | self.coverage.get(task_id, {}))

    def report(self, request: Request) -> Reply:
        task_id = request.query.get("task", "")
        if task_id in ("", "active"):
            task_id = self.active_task
        if task_id not in {task["id"] for task in self.tasks}:
            raise ApiFailure(404, "no active task")
        body = self.reports.get(task_id, b"# Report\n")
        return Reply(200, body, "text/markdown; charset=utf-8")

    # 취약점

    def _finding(self, finding_id: str) -> dict:
        number = _to_int(finding_id, 0)
        if number <= 0:
            raise ApiFailure(400, "bad finding id")
        for finding in self.findings:
            if finding["id"] == str(number):
                return finding
        raise ApiFailure(404, "finding not found")

    def _filtered(self, query: dict[str, str]) -> list[dict]:
        found = self.findings
        for key in ("severity", "status", "vulnclass"):
            # 값 하나만 정확히 비교한다. 쉼표 목록이나 모르는 값은 오류 없이 0건이다.
            if query.get(key, "") not in ("", "all"):
                found = [f for f in found if f[key] == query[key]]
        task_id = query.get("task_id", "")
        if task_id == "__unassigned__":
            found = [f for f in found if "task_id" not in f]
        elif _to_int(task_id, 0) > 0:
            found = [f for f in found if f.get("task_id") == str(int(task_id))]
        # 그 밖의 task_id는 무시되어 전체가 나온다.
        text = query.get("q", "").strip().lower()
        fields = ("name", "vulnclass", "summary", "evidence", "report")
        return [f for f in found if any(text in f.get(key, "").lower() for key in fields)]

    @staticmethod
    def _without_report(finding: dict) -> dict:
        return {key: value for key, value in finding.items() if key != "report"}

    def list_findings(self, request: Request) -> Reply:
        query = request.query
        if query.get("task"):
            # 필터와 페이지를 무시한다. id는 취약점이 아니라 탐색 노드의 번호다.
            own = [f for f in newest_first(self.findings) if f.get("task_id") == query["task"]]
            nodes = [
                self._without_report(f)
                | {
                    "id": str(int(f["id"]) + 1000),
                    "evidence": json.dumps({"by": "worker", "poc": f["evidence"]}),
                    "evidence_version": 0,
                    "report_evidence_version": 0,
                }
                for f in own[:200]
            ]
            return json_reply(nodes)
        if not query.get("page") and not query.get("limit"):
            # 필터를 무시한 배열이 나오고, 500건에서 잘려도 표시가 없다.
            return json_reply([self._without_report(f) for f in newest_first(self.findings)[:500]])
        page = max(_to_int(query.get("page", ""), 1), 0) or 1
        limit = min(max(_to_int(query.get("limit", ""), 20), 0) or 20, 200)
        found = self._filtered(query)
        order = by_severity if query.get("sort") == "severity" else newest_first
        rows = order(found)[(page - 1) * limit : page * limit]
        return json_reply(
            {
                "items": [self._without_report(f) for f in rows],
                "total": len(found) + self.missing_rows,
                "page": page,
                "page_size": limit,
            }
        )

    def finding_stats(self, _: Request) -> Reply:
        counts = {s: sum(f["severity"] == s for f in self.findings) for s in SEVERITIES}
        pending = sum(f["status"] == "pending" for f in self.findings)
        # 취약점이 있는 작업만, 최근에 나온 순서로 준다.
        latest = [f["task_id"] for f in newest_first(self.findings) if "task_id" in f]
        known = {task["id"]: task for task in self.tasks}
        tasks = [
            {
                "id": int(task_id),
                "name": known.get(task_id, {}).get("name", ""),
                "description": known.get(task_id, {}).get("description", ""),
                "count": latest.count(task_id),
            }
            for task_id in dict.fromkeys(latest)
        ]
        vulnclasses = sorted({f["vulnclass"] for f in self.findings} - {""})
        head = {"total": len(self.findings), "pending": pending}
        return json_reply(head | counts | {"vulnclasses": vulnclasses, "tasks": tasks})

    def show_finding(self, _: Request, finding_id: str) -> Reply:
        return json_reply(self._finding(finding_id))

    def patch_finding(self, request: Request, finding_id: str) -> Reply:
        finding = self._finding(finding_id)
        body = self._body(request)
        if not body.keys() & {"status", "severity", "name", "vulnclass"}:
            text = "nothing to update: provide status/severity/name/vulnclass"
            raise ApiFailure(400, text)
        # 하나씩 저장하므로 뒤 필드가 틀려도 앞 필드는 이미 바뀌어 있다.
        for key, allowed in (("status", STATUSES), ("severity", SEVERITIES)):
            if key in body:
                if body[key] not in allowed:
                    raise ApiFailure(400, f"bad {key}: {body[key]}")
                finding[key] = body[key]
        for key in ("name", "vulnclass"):
            if key in body:
                finding[key] = body[key].strip()
        return json_reply(finding)

    def export(self, request: Request) -> Reply:
        query = request.query
        kind = query.get("format", "")
        scope = query.get("scope") or "filtered"
        if kind not in ("md-single", "md-zip", "csv", "json"):
            raise ApiFailure(400, f"bad format: {kind}")
        if scope not in ("filtered", "all"):
            raise ApiFailure(400, f"bad scope: {scope}")
        found = by_severity(self.findings if scope == "all" else self._filtered(query))
        if kind == "json":
            rows = found
            body, mime, suffix = json.dumps(rows, indent=2).encode(), "application/json", "json"
        elif kind == "csv":
            text = io.StringIO()
            writer = csv.writer(text)
            writer.writerow(["ID", "이름", "유형", "심각도", "상태"])
            for f in found:
                row = [f["id"], f.get("name", ""), f["vulnclass"], f["severity"], f["status"]]
                writer.writerow(row)
            body, mime, suffix = text.getvalue().encode("utf-8-sig"), "text/csv", "csv"
        elif kind == "md-single":
            body = "\n".join(f.get("report", "") for f in found).encode()
            mime, suffix = "text/markdown", "md"
        else:
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                for f in found:
                    archive.writestr(f"{f['id']}.md", f.get("report", ""))
            body, mime, suffix = buffer.getvalue(), "application/zip", "zip"
        name = f'attachment; filename="findings-20261230-120000.{suffix}"'
        return Reply(200, body, mime, {"Content-Disposition": name})

    def finding_retests(self, _: Request, finding_id: str) -> Reply:
        number = int(self._finding(finding_id)["id"])
        rows = [r for r in self.retests if r["finding_id"] == number]
        return json_reply({"retests": sorted(rows, key=lambda r: r["id"], reverse=True)})

    def active_retests(self, _: Request) -> Reply:
        # 여기서는 finding_id가 문자열이다. 기록 조회에서는 정수다.
        rows = [
            {key: r[key] for key in ("id", "conversation_id", "status")}
            | {"finding_id": str(r["finding_id"])}
            for r in sorted(self.retests, key=lambda r: r["id"])
            if r["status"] in ("pending", "running")
        ]
        return json_reply({"retests": rows})

    def start_retest(self, request: Request, finding_id: str) -> Reply:
        if len(request.body) > 64 * 1024:
            raise ApiFailure(413, "The request body is too large")
        notes = self._body(request).get("notes", "").strip()
        if len(notes) > 4000:
            raise ApiFailure(400, "The re-validation note can be up to 4000 characters")
        number = int(self._finding(finding_id)["id"])
        for retest in self.retests:
            if retest["finding_id"] == number and retest["status"] in ("pending", "running"):
                # 새 메모는 알림 없이 버려진다.
                return json_reply({"retest": retest, "created": False})
        next_id = max((r["id"] for r in self.retests), default=40) + 1
        retest = self.add_retest(next_id, number, status="pending", notes=notes)
        return json_reply({"retest": retest, "created": True}, 202)

    def list_companies(self, _: Request) -> Reply:
        # 회사가 없으면 []가 아니라 null이다.
        return json_reply(sorted(self.companies, key=lambda c: c["name"]) or None)


_ID = "([^/]+)"
_FINDINGS = "/api/exploration/findings"
ROUTES: list[tuple[str, str, Callable[..., Reply]]] = [
    ("GET", "/api/health", FakeArtex.health),
    ("POST", "/api/auth/login", FakeArtex.login),
    ("GET", "/api/tasks", FakeArtex.list_tasks),
    ("POST", "/api/tasks", FakeArtex.create_task),
    ("GET", f"/api/tasks/{_ID}", FakeArtex.show_task),
    ("POST", f"/api/tasks/{_ID}/control", FakeArtex.control_task),
    ("GET", f"/api/tasks/{_ID}/goals", FakeArtex.task_goals),
    ("GET", f"/api/tasks/{_ID}/constraints", FakeArtex.task_constraints),
    ("GET", f"/api/tasks/{_ID}/coverage", FakeArtex.task_coverage),
    ("GET", "/api/report", FakeArtex.report),
    ("GET", _FINDINGS, FakeArtex.list_findings),
    ("GET", f"{_FINDINGS}/stats", FakeArtex.finding_stats),
    ("GET", f"{_FINDINGS}/export", FakeArtex.export),
    ("GET", f"{_FINDINGS}/retests/active", FakeArtex.active_retests),
    ("GET", f"{_FINDINGS}/{_ID}", FakeArtex.show_finding),
    ("PATCH", f"{_FINDINGS}/{_ID}", FakeArtex.patch_finding),
    ("GET", f"{_FINDINGS}/{_ID}/retests", FakeArtex.finding_retests),
    ("POST", f"{_FINDINGS}/{_ID}/retests", FakeArtex.start_retest),
    ("GET", "/api/companies", FakeArtex.list_companies),
]


class _Server(ThreadingHTTPServer):
    artex: FakeArtex

    def handle_error(self, *args: Any) -> None:
        # CLI가 응답을 받기 전에 끊는 것은 시험의 일부다.
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(*args)


class _Handler(BaseHTTPRequestHandler):
    server: _Server

    def _serve(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        target = urlsplit(self.path)
        headers = {name.lower(): value for name, value in self.headers.items()}
        request = Request(self.command, target.path, target.query, headers, body)
        reply = self.server.artex.handle(request)
        if reply is DROP:
            self.close_connection = True
            return
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.content_type)
        self.send_header("Content-Length", str(len(reply.body)))
        for name, value in reply.headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(reply.body)

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _serve

    def log_message(self, *_: object) -> None:
        pass
