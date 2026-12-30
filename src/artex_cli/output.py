"""화면과 파일 출력."""

import json
import re
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from artex_cli.errors import CliError, UsageError

CELL_WIDTH = 40

# 취약점 내용에는 공격 대상이 돌려준 문자열이 섞여 있다. 터미널을 조작하는 제어 문자를 뺀다.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text: str) -> str:
    return _CONTROL.sub("", text)


def one_line(value: Any) -> str:
    return clean(" ".join(str("" if value is None else value).split()))


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def _width(text: str) -> int:
    return sum(map(_char_width, text))


def shorten(value: Any, width: int = CELL_WIDTH) -> str:
    text = one_line(value)
    if _width(text) <= width:
        return text
    kept, used = "", 0
    for ch in text:
        used += _char_width(ch)
        if used > width - 1:
            break
        kept += ch
    return kept.rstrip() + "…"


def _pad(text: str, width: int) -> str:
    return text + " " * (width - _width(text))


def print_text(text: str) -> None:
    print(clean(text))


def print_json(data: Any) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    # json.dumps는 DEL과 C1을 그대로 둔다. 값은 같고 터미널에는 안전한 표기로 바꾼다.
    print(re.sub(r"[\x7f-\x9f]", lambda m: f"\\u{ord(m[0]):04x}", text))


def print_table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    lines = [list(headers), *([shorten(cell) for cell in row] for row in rows)]
    widths = [max(map(_width, column)) for column in zip(*lines, strict=True)]
    for line in lines:
        print("  ".join(map(_pad, line, widths)).rstrip())


def print_fields(fields: Sequence[tuple[str, Any]]) -> None:
    width = max(_width(label) for label, _ in fields)
    for label, value in fields:
        print(f"{_pad(label, width)}  {one_line(value)}".rstrip())


def warn(message: str) -> None:
    print(f"경고: {clean(message)}", file=sys.stderr)


def check_new_file(file: Path) -> None:
    """요청을 보내기 전에 저장할 수 있는 경로인지 본다."""
    if file.exists():
        raise UsageError(f"파일이 이미 있습니다: {file}")
    if not file.parent.is_dir():
        raise UsageError(f"폴더가 없습니다: {file.parent}")


def write_new_file(file: Path, data: bytes) -> None:
    try:
        with file.open("xb") as f:
            f.write(data)
    except FileExistsError:
        raise UsageError(f"파일이 이미 있습니다: {file}") from None
    except OSError as e:
        raise CliError(f"파일을 저장할 수 없습니다: {file} ({e.strerror})") from e
    print_text(f"저장했습니다: {file} ({len(data)}바이트)")
