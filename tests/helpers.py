import unicodedata
from typing import Any


def rows(data: Any, key: str) -> list:
    """설계는 목록 명령의 JSON이 배열인지 객체인지 정하지 않았다. 둘 다 받는다."""
    return data if isinstance(data, list) else data[key]


def line_with(text: str, part: str) -> str:
    [line] = [line for line in text.splitlines() if part in line]
    return line


def width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)


def control_characters(text: str) -> set[str]:
    """줄바꿈과 탭을 뺀 C0, DEL, C1."""
    return {c for c in text if (ord(c) < 32 and c not in "\n\t") or 0x7F <= ord(c) <= 0x9F}
