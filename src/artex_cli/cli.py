"""명령줄 해석과 진입점."""

import argparse
import contextlib
import io
import os
import sys
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

from artex_cli import commands
from artex_cli.errors import CliError, UsageError
from artex_cli.output import clean

# argparse는 문구를 바꾸는 공식 방법이 없어 번역 함수를 바꿔 끼운다. 없는 문구는 영어로 나온다.
_KOREAN = {
    "usage: ": "사용법: ",
    "positional arguments": "인자",
    "options": "옵션",
    "show this help message and exit": "도움말을 보여 줍니다",
    "argument %(argument_name)s: %(message)s": "%(argument_name)s: %(message)s",
    "the following arguments are required: %s": "빠진 값이 있습니다: %s",
    "one of the arguments %s is required": "다음 중 하나가 필요합니다: %s",
    "unrecognized arguments: %s": "알 수 없는 인자입니다: %s",
    "expected one argument": "값이 필요합니다",
    "ignored explicit argument %r": "값을 받지 않습니다: %r",
    "not allowed with argument %s": "%s 옵션과 함께 쓸 수 없습니다",
    "invalid choice: %(value)r (choose from %(choices)s)": "쓸 수 없는 값입니다: %(value)r"
    " (가능한 값: %(choices)s)",
}
argparse._ = lambda text: _KOREAN.get(text, text)


class _Parser(argparse.ArgumentParser):
    def __init__(self, **kwargs) -> None:
        super().__init__(allow_abbrev=False, **kwargs)
        # 하위 명령 없이 끝나면 main이 이 파서의 도움말을 보여 준다.
        self.set_defaults(run=None, parser=self)

    def error(self, message: str) -> None:
        raise UsageError(f"{message}\n도움말: {self.prog} --help")


def _positive_int(text: str) -> int:
    if not (text.isascii() and text.isdigit() and int(text) > 0):
        raise argparse.ArgumentTypeError(f"1 이상의 정수가 필요합니다: {text!r}")
    # 서버는 64비트를 넘는 작업 ID를 오류 없이 무시하고 모든 작업의 취약점을 돌려준다.
    if int(text) >= 2**63:
        raise argparse.ArgumentTypeError(f"너무 큰 수입니다: {text!r}")
    return int(text)


def _filter_text(text: str) -> str:
    # 서버는 빈 필터를 오류 없이 무시하고 전체를 돌려준다.
    if not text.strip():
        raise argparse.ArgumentTypeError("빈 값은 쓸 수 없습니다. 전체를 보려면 옵션을 빼세요")
    return text


def _vulnclass(text: str) -> str:
    if text == "all":  # 서버에서 "필터 없음"을 뜻하는 값
        raise argparse.ArgumentTypeError("all은 쓸 수 없습니다. 전체를 보려면 옵션을 빼세요")
    return _filter_text(text)


def _check_utf8(argv: list[str]) -> None:
    """cp949 파일을 $(cat ...)으로 넣으면 글자가 깨진 채 서버로 간다.

    작업 설명에는 지켜야 할 범위가 들어 있어, 깨진 설명으로 공격이 시작되면 안 된다.
    """
    try:
        "".join(argv).encode()
    except UnicodeEncodeError:
        raise UsageError("인자에 UTF-8이 아닌 글자가 있습니다. UTF-8로 바꿔 주세요.") from None


def _values(allowed: tuple[str, ...]) -> Callable[[str], list[str]]:
    def parse(text: str) -> list[str]:
        values = list(dict.fromkeys(v.strip() for v in text.split(",")))
        if unknown := [v for v in values if v not in allowed]:
            raise argparse.ArgumentTypeError(
                f"쓸 수 없는 값입니다: {', '.join(map(repr, unknown))}"
                f" (가능한 값: {', '.join(allowed)})"
            )
        return values

    return parse


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="artex", description="Artex를 터미널에서 씁니다.")
    parser.add_argument(
        "--version",
        action="version",
        version=f"artex {version('artex-cli')}",
        help="버전을 보여 줍니다",
    )
    root = parser.add_subparsers(title="명령", metavar="COMMAND")

    def command(group, name: str, run: Callable, text: str, *, json: bool = True) -> _Parser:
        p = group.add_parser(name, help=text, description=text)
        p.set_defaults(run=run)
        if json:
            p.add_argument("--json", action="store_true", help="JSON으로 출력합니다")
        return p

    def group(name: str, text: str):
        return root.add_parser(name, help=text, description=text).add_subparsers(
            title="명령", metavar="COMMAND"
        )

    def add_id(p: _Parser, text: str, **kwargs) -> None:
        p.add_argument("id", metavar="ID", type=_positive_int, help=text, **kwargs)

    def add_yes(p: _Parser) -> None:
        p.add_argument("--yes", action="store_true", help="확인 질문 없이 실행합니다")

    p = command(root, "login", commands.login, "Artex에 로그인합니다", json=False)
    p.add_argument("--url", metavar="URL", help="Artex 주소")
    p.add_argument(
        "--password-stdin", action="store_true", help="비밀번호를 표준 입력에서 읽습니다"
    )
    command(root, "logout", commands.logout, "저장된 로그인 정보를 지웁니다", json=False)
    command(root, "status", commands.status, "서버와 로그인 상태를 봅니다")

    task = group("task", "침투 테스트 작업")
    p = command(task, "list", commands.task_list, "작업 목록을 봅니다")
    p.add_argument(
        "--status",
        metavar="상태",
        choices=commands.TASK_STATUSES,
        help=f"이 상태만 봅니다: {', '.join(commands.TASK_STATUSES)}",
    )
    p = command(task, "show", commands.task_show, "작업의 상태, 목표, 제약을 봅니다")
    add_id(p, "작업 ID")
    p = command(task, "coverage", commands.task_coverage, "자산을 얼마나 테스트했는지 봅니다")
    add_id(p, "작업 ID")
    p = command(
        task, "report", commands.task_report, "작업 보고서를 Markdown으로 받습니다", json=False
    )
    add_id(p, "작업 ID")
    p.add_argument(
        "-o", dest="output", metavar="FILE", type=Path, help="화면 대신 새 파일에 저장합니다"
    )
    p = command(
        task, "create", commands.task_create, "작업을 만듭니다. 침투 테스트가 바로 시작됩니다"
    )
    p.add_argument("--target", metavar="URL", required=True, help="대상 주소 (http 또는 https)")
    p.add_argument("--description", metavar="TEXT", required=True, help="할 일과 지켜야 할 범위")
    p.add_argument("--goal", metavar="TEXT", help="달성할 목표")
    p.add_argument("--name", metavar="TEXT", help="작업 이름")
    p.add_argument(
        "--company",
        metavar="ID",
        type=_positive_int,
        action="append",
        help="연결할 회사 ID (여러 번 쓸 수 있습니다)",
    )
    p.add_argument("--timeout", metavar="SECONDS", type=_positive_int, help="제한 시간(초)")
    add_yes(p)
    p = command(task, "pause", commands.task_pause, "작업을 멈춥니다")
    add_id(p, "작업 ID")
    p = command(task, "resume", commands.task_resume, "멈춘 작업을 다시 시작합니다")
    add_id(p, "작업 ID")
    add_yes(p)

    finding = group("finding", "발견된 취약점")
    severities = f"심각도: {', '.join(commands.SEVERITIES)}"
    statuses = f"상태: {', '.join(commands.FINDING_STATUSES)}"

    def add_filters(p: _Parser) -> None:
        p.add_argument("--task", metavar="ID", type=_positive_int, help="이 작업의 취약점만")
        p.add_argument(
            "--type",
            metavar="VULNCLASS",
            type=_vulnclass,
            help="취약점 종류 (대소문자까지 같아야 함)",
        )
        p.add_argument(
            "-q", metavar="TEXT", type=_filter_text, help="이름, 요약, 증거, 보고서에서 찾을 글자"
        )

    p = command(finding, "list", commands.finding_list, "취약점 목록을 봅니다")
    p.add_argument(
        "--severity",
        metavar="A,B",
        type=_values(commands.SEVERITIES),
        help=f"{severities} (쉼표로 여러 개)",
    )
    p.add_argument(
        "--status",
        metavar="A,B",
        type=_values(commands.FINDING_STATUSES),
        help=f"{statuses} (쉼표로 여러 개)",
    )
    add_filters(p)
    p.add_argument(
        "--sort",
        choices=("severity", "time"),
        default="severity",
        help="정렬: 심각한 순(severity, 기본값) 또는 최신순(time)",
    )
    amount = p.add_mutually_exclusive_group()
    amount.add_argument(
        "--limit", metavar="N", type=_positive_int, default=50, help="최대 건수 (기본값 50)"
    )
    amount.add_argument("--all", action="store_true", help="모두 가져옵니다")
    p = command(finding, "show", commands.finding_show, "취약점의 증거와 보고서를 봅니다")
    add_id(p, "취약점 ID")
    command(finding, "stats", commands.finding_stats, "취약점 수를 봅니다")
    p = command(
        finding, "export", commands.finding_export, "취약점을 파일로 저장합니다", json=False
    )
    p.add_argument(
        "--format",
        metavar="FORMAT",
        required=True,
        choices=tuple(commands.EXPORT_EXTENSIONS),
        help=f"형식: {', '.join(commands.EXPORT_EXTENSIONS)}",
    )
    p.add_argument(
        "-o",
        dest="output",
        metavar="FILE",
        type=Path,
        help="저장할 새 파일 (기본값: 현재 폴더의 findings-날짜-시각)",
    )
    p.add_argument("--severity", metavar="A", choices=commands.SEVERITIES, help=severities)
    p.add_argument("--status", metavar="A", choices=commands.FINDING_STATUSES, help=statuses)
    add_filters(p)
    p = command(finding, "set-status", commands.finding_set_status, "취약점의 상태를 바꿉니다")
    add_id(p, "취약점 ID")
    p.add_argument("status", metavar="STATUS", choices=commands.FINDING_STATUSES, help=statuses)
    p = command(
        finding, "retest", commands.finding_retest, "취약점을 대상에 다시 공격해 재검증합니다"
    )
    add_id(p, "취약점 ID")
    p.add_argument(
        "--notes", metavar="TEXT", help=f"재검증에 전달할 메모 ({commands.NOTES_MAX}자까지)"
    )
    add_yes(p)
    p = command(finding, "retests", commands.finding_retests, "재검증 기록을 봅니다")
    add_id(p, "취약점 ID (없으면 진행 중인 재검증)", nargs="?")

    company = group("company", "등록된 회사")
    command(company, "list", commands.company_list, "회사 목록을 봅니다")
    return parser


def _setup_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            # Windows에서 파이프로 넘기면 기본 인코딩이 cp949라 한글 밖의 글자가 깨진다.
            encoding = None if stream.isatty() else "utf-8"
            stream.reconfigure(encoding=encoding, errors="backslashreplace")


def main(argv: list[str] | None = None) -> int:
    _setup_streams()
    argv = sys.argv[1:] if argv is None else argv
    try:
        _check_utf8(argv)
        args = _build_parser().parse_args(argv)
        if args.run is None:
            args.parser.print_help()
            return UsageError.exit_code
        args.run(args)
        sys.stdout.flush()
    except CliError as e:
        print(f"오류: {clean(str(e))}", file=sys.stderr)
        return e.exit_code
    except EOFError:
        print("오류: 입력이 끝나 취소했습니다", file=sys.stderr)
        return CliError.exit_code
    except KeyboardInterrupt:
        return 130
    except BrokenPipeError:
        # 종료할 때 파이썬이 stdout을 다시 비우다 오류를 내지 않게 한다.
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0
