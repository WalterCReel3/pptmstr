"""
The argv readers in ``tests/conftest.py``: a flag's value in either of the two forms the
SDK has laid it out in (``--flag value`` and ``--flag=value``), and a flag that is not
there.
"""

from __future__ import annotations

import pytest

from tests.conftest import flag_value, flag_values, has_flag, without_flag

TWO = ["claude", "--verbose", "--effort", "high", "--plugin-dir", "/p", "--input-format", "x"]
ONE = ["claude", "--verbose", "--effort=high", "--plugin-dir=/p", "--input-format", "x"]


@pytest.mark.parametrize("argv", [TWO, ONE], ids=["two-element", "one-element"])
def test_a_value_reads_the_same_in_either_form(argv: list[str]) -> None:
    assert flag_value(argv, "--effort") == "high"
    assert flag_value(argv, "--plugin-dir") == "/p"
    assert has_flag(argv, "--effort") and has_flag(argv, "--plugin-dir")
    assert without_flag(argv, "--effort") == [
        a for a in argv if not a.startswith("--effort") and a != "high"
    ]


@pytest.mark.parametrize("argv", [TWO, ONE], ids=["two-element", "one-element"])
def test_a_flag_that_is_not_there_has_no_value(argv: list[str]) -> None:
    assert flag_value(argv, "--model") is None
    assert flag_values(argv, "--model") == []
    assert not has_flag(argv, "--model")
    assert without_flag(argv, "--model") == argv


def test_a_longer_flag_is_not_the_flag() -> None:
    argv = ["--effort-level=high", "--effort-level", "low", "--effortless"]
    assert flag_value(argv, "--effort") is None
    assert not has_flag(argv, "--effort")
    assert without_flag(argv, "--effort") == argv


def test_a_flag_given_twice_gives_both_values_in_order() -> None:
    argv = ["--add-dir", "/a", "--add-dir=/b", "--add-dir", "/c"]
    assert flag_values(argv, "--add-dir") == ["/a", "/b", "/c"]
    assert flag_value(argv, "--add-dir") == "/a"
    assert without_flag(argv, "--add-dir") == []


def test_an_empty_value_is_a_value_and_a_dangling_flag_is_not() -> None:
    assert flag_value(["--effort="], "--effort") == ""
    assert has_flag(["--effort="], "--effort")
    assert flag_value(["--effort"], "--effort") is None
    assert has_flag(["--effort"], "--effort")


def test_the_element_after_a_bare_flag_is_its_value_whatever_it_looks_like() -> None:
    argv = ["--system-prompt", "--effort"]
    assert flag_values(argv, "--effort") == []
    assert flag_values(argv, "--system-prompt") == ["--effort"]
