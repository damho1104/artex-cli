"""명령줄 값 하나하나를 검사하는 함수."""

import argparse

import pytest

from artex_cli import cli
from artex_cli.errors import UsageError


@pytest.mark.parametrize(("text", "number"), [("1", 1), ("007", 7), (str(2**63 - 1), 2**63 - 1)])
def test_positive_int(text, number):
    assert cli._positive_int(text) == number


@pytest.mark.parametrize(
    "text", ["", "0", "-1", "+1", " 1", "1.5", "1e3", "1_000", "12abc", "１", "²", str(2**63)]
)
def test_not_a_positive_int(text):
    with pytest.raises(argparse.ArgumentTypeError) as caught:
        cli._positive_int(text)
    assert repr(text) in str(caught.value)


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("high", ["high"]),
        ("low,high", ["low", "high"]),
        (" high , low ", ["high", "low"]),
        ("high,low,high", ["high", "low"]),
    ],
)
def test_comma_separated_values(text, values):
    assert cli._values(("high", "low"))(text) == values


@pytest.mark.parametrize(
    ("text", "unknown"),
    [("", "''"), ("high,", "''"), ("HIGH", "'HIGH'"), ("high,urgent", "'urgent'")],
)
def test_unknown_comma_separated_value(text, unknown):
    with pytest.raises(argparse.ArgumentTypeError) as caught:
        cli._values(("high", "low"))(text)
    assert f"{unknown} (가능한 값: high, low)" in str(caught.value)


@pytest.mark.parametrize("check", [cli._filter_text, cli._vulnclass])
def test_filter_is_passed_on_unchanged(check):
    assert check(" SQL 주입 ") == " SQL 주입 "


@pytest.mark.parametrize("check", [cli._filter_text, cli._vulnclass])
@pytest.mark.parametrize("text", ["", " ", "\t\n"])
def test_blank_filter(check, text):
    with pytest.raises(argparse.ArgumentTypeError):
        check(text)


def test_all_is_reserved_only_for_the_type_filter():
    with pytest.raises(argparse.ArgumentTypeError):
        cli._vulnclass("all")
    assert cli._filter_text("all") == "all"


def test_utf8_check():
    cli._check_utf8([])
    cli._check_utf8(["finding", "list", "-q", "결제 😀"])
    with pytest.raises(UsageError):
        cli._check_utf8(["finding", "list", "-q", "\udcb0\udce1"])
