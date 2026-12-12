"""
merman installed by default and best-effort (bootstrap.sh's ``install_mermaid``), and
the reasons a mermaid fence is code told apart (``mermaid.missing_reason``,
``mermaid.import_failed_reason``, ``mermaid.import_probe``).

This checkout's bootstrap.sh is never run here: it would install into a real .venv.
Its ``install_mermaid`` and the variables it reads are cut out of the script as
written and run by bash against a fake installer in a temporary directory, and a
copy of the whole script runs on tests/test_lock.py's stand-ins.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest

from pptmstr.figures import mermaid, sanitise
from pptmstr.ui.typeset import figure_host as host
from tests import test_lock

ROOT = Path(__file__).resolve().parent.parent
BOOTSTRAP = ROOT / "bootstrap.sh"
BODY = "flowchart LR\n a --> b\n"


# -- bootstrap.sh ---------------------------------------------------------------------


def _install_step() -> str:
    """
    bootstrap.sh from ``MERMAID_REQUIREMENT=`` to the end of ``install_mermaid``.
    """
    text = BOOTSTRAP.read_text()
    start = text.index("MERMAID_REQUIREMENT=")
    body = text.index("install_mermaid() {", start)
    return text[start : text.index("\n}\n", body) + 3]


def _run_step(
    tmp_path: Path, installer: str, venv: bool = True
) -> subprocess.CompletedProcess[str]:
    fake = tmp_path / "fake-installer"
    fake.write_text(f'#!/usr/bin/env bash\nprintf \'%s\\n\' "$@" > "$PWD/args"\n{installer}\n')
    fake.chmod(0o755)
    step = tmp_path / "step.sh"
    step.write_text(_install_step())
    if venv:
        (tmp_path / ".venv").mkdir()
    script = (
        "set -euo pipefail\n"
        f"source {step}\n"
        f"INSTALL=({fake} pip install)\n"
        "install_mermaid\n"
        "echo carried-on\n"
    )
    return subprocess.run(
        ["bash", "-c", script],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        check=False,
    )


def test_bootstrap_parses() -> None:
    subprocess.run(["bash", "-n", str(BOOTSTRAP)], check=True, timeout=30)


def test_a_failing_install_warns_once_and_bootstrap_carries_on(tmp_path: Path) -> None:
    done = _run_step(tmp_path, "echo 'no matching distribution' >&2; exit 1")
    assert done.returncode == 0
    assert done.stdout.rstrip().endswith("carried-on")
    warnings = [line for line in done.stderr.splitlines() if line.startswith("warning:")]
    assert len(warnings) == 1
    assert "merman==0.9.1" in warnings[0] and "glibc 2.35" in warnings[0]


def test_an_unwritable_venv_warns_and_carries_on(tmp_path: Path) -> None:
    done = _run_step(tmp_path, "exit 0", venv=False)
    assert done.returncode == 0 and done.stdout.rstrip().endswith("carried-on")
    assert sum(line.startswith("warning:") for line in done.stderr.splitlines()) == 1
    assert not (tmp_path / "args").exists()


def test_a_succeeding_install_is_hashed_wheels_only_and_silent(tmp_path: Path) -> None:
    done = _run_step(tmp_path, "exit 0")
    assert done.returncode == 0 and "warning:" not in done.stderr
    args = (tmp_path / "args").read_text().split("\n")
    assert args[:2] == ["pip", "install"]
    assert "--require-hashes" in args
    assert args[args.index("--only-binary") + 1] == ":all:"
    requirements = tmp_path / args[args.index("-r") + 1]
    lines = [line.strip(" \\") for line in requirements.read_text().splitlines()]
    assert lines[0] == mermaid.REQUIREMENT
    hashes = lines[1:]
    assert len(hashes) == 3
    assert all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", line) for line in hashes)


def test_bootstrap_tries_merman_after_the_install_on_either_path() -> None:
    """
    Called once, unindented, so neither the locked nor the unlocked branch skips
    it, after stage 3's install and the reinstall that follows it, and before
    stage 4.
    """
    lines = BOOTSTRAP.read_text().splitlines()
    calls = [at for at, line in enumerate(lines) if line.strip() == "install_mermaid"]
    assert len(calls) == 1 and lines[calls[0]] == "install_mermaid"
    stage3 = next(at for at, line in enumerate(lines) if "stage 3/4" in line)
    stage4 = next(at for at, line in enumerate(lines) if "stage 4/4" in line)
    reinstall = max(at for at, line in enumerate(lines) if '"${REINSTALL[@]}"' in line)
    assert stage3 < reinstall < calls[0] < stage4


def _failing_on_merman(stand_in: str) -> str:
    """
    A stand-in from tests/test_lock.py that logs as before and then fails only the
    merman install, as an installer on glibc below 2.35 does.
    """
    head, _, tail = stand_in.partition("\n")
    fail = 'case "$*" in *pptmstr-mermaid.lock*) echo "no wheel for this glibc" >&2; exit 1 ;; esac'
    lines = tail.split("\n", 1)
    return f"{head}\n{lines[0]}\n{fail}\n{lines[1]}"


@pytest.mark.skipif(shutil.which("bash") is None, reason="bash is not installed")
@pytest.mark.parametrize("uv", [pytest.param(True, id="uv"), pytest.param(False, id="pip")])
@pytest.mark.parametrize(
    "locked", [pytest.param(True, id="locked"), pytest.param(False, id="unlocked")]
)
def test_the_whole_bootstrap_succeeds_where_merman_cannot_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uv: bool, locked: bool
) -> None:
    """
    bootstrap.sh copied and run with tests/test_lock.py's stand-ins, never this
    checkout's own: every install but merman's succeeds, and bootstrap exits 0
    through stage 4 with one warning.
    """
    test_lock._no_system_uv(uv)
    monkeypatch.setattr(
        test_lock, "BOOT_UV_STAND_IN", _failing_on_merman(test_lock.BOOT_UV_STAND_IN)
    )
    monkeypatch.setattr(
        test_lock, "VENV_PYTHON_STAND_IN", _failing_on_merman(test_lock.VENV_PYTHON_STAND_IN)
    )
    done, log, _ = test_lock._bootstrap(tmp_path, uv=uv, locked=locked)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "stage 4/4" in done.stdout and "Ready." in done.stdout
    assert any("pptmstr-mermaid.lock" in line for line in log)
    warnings = [line for line in done.stderr.splitlines() if line.startswith("warning:")]
    assert len(warnings) == 1 and "merman==0.9.1 did not install" in warnings[0]


def test_the_pin_is_one_pin() -> None:
    extra = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
        "optional-dependencies"
    ]["mermaid"]
    said = re.search(r'^MERMAID_REQUIREMENT="([^"]+)"$', BOOTSTRAP.read_text(), re.M)
    assert said is not None
    assert extra == [mermaid.REQUIREMENT] == [said.group(1)]
    assert "mermaid" not in str(
        tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["optional-dependencies"][
            "dev"
        ]
    )


# -- the probe --------------------------------------------------------------------------


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """
    A probe state of its own, an installed merman, and a clock the test moves.
    """
    clock = [1000.0]
    monkeypatch.setattr(mermaid, "_VERSION", ["0.9.1"])
    monkeypatch.setattr(mermaid, "_IMPORTS", [])
    monkeypatch.setattr(mermaid, "_FAILURE", [])
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(host, "_MARKS", type(host._MARKS)())
    return clock


def test_a_failed_probe_never_refused_a_fence(
    probe: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    The diagnosis. A failed probe takes Mermaid out of the session prompt and
    nothing else: the frame thread marks a fence by ``version`` alone. So "needs the
    optional 'mermaid' extra" on a fence came from a merman not installed in the GUI's
    interpreter, or from the render child failing to import it, never from the probe.
    """
    monkeypatch.setattr(mermaid, "_import_failure", lambda: "merman import timed out after 20 s")
    assert mermaid.import_probe() is False
    assert not isinstance(host.mark("mermaid", BODY), sanitise.Refused)


def test_a_failed_or_timed_out_probe_is_asked_again_after_the_interval(
    probe: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = iter(["merman import timed out after 20 s", None])
    asked: list[int] = []

    def import_failure() -> str | None:
        asked.append(1)
        return next(answers)

    monkeypatch.setattr(mermaid, "_import_failure", import_failure)
    assert mermaid.import_probe() is False
    assert mermaid.import_failure() == "merman import timed out after 20 s"
    probe[0] += mermaid.PROBE_RETRY_S - 1
    assert mermaid.import_probe() is False and asked == [1]
    probe[0] += 1
    assert mermaid.import_probe() is True and asked == [1, 1]
    assert mermaid.import_failure() is None
    probe[0] += 10 * mermaid.PROBE_RETRY_S
    assert mermaid.import_probe() is True and asked == [1, 1]


def test_the_retry_interval_is_at_least_a_minute() -> None:
    assert mermaid.PROBE_RETRY_S >= 60


def test_not_installed_is_kept_and_never_asked(
    probe: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mermaid, "_VERSION", [None])
    monkeypatch.setattr(mermaid, "_import_failure", lambda: pytest.fail("asked"))
    assert mermaid.import_probe() is False and mermaid.import_failure() is None


def _shadow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    (tmp_path / "merman").mkdir()
    (tmp_path / "merman" / "__init__.py").write_text(body)
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])


def test_an_import_that_fails_says_what_it_raised(
    probe: list[float], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _shadow(tmp_path, monkeypatch, "raise ImportError('built for another glibc')\n")
    assert mermaid.import_probe() is False
    assert mermaid.import_failure() == "merman import failed: ImportError: built for another glibc"


def test_an_import_that_hangs_says_it_timed_out(
    probe: list[float], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _shadow(tmp_path, monkeypatch, "import time\ntime.sleep(30)\n")
    monkeypatch.setattr(mermaid, "IMPORT_PROBE_TIMEOUT_S", 0.5)
    assert mermaid.import_probe() is False
    assert mermaid.import_failure() == "merman import timed out after 0.5 s"


# -- the reasons ------------------------------------------------------------------------


def test_only_not_installed_names_the_extra_and_the_command() -> None:
    assert "'mermaid' extra" in mermaid.EXTRA_REASON
    assert mermaid.INSTALL_COMMAND in mermaid.EXTRA_REASON
    assert mermaid.REQUIREMENT in mermaid.INSTALL_COMMAND
    assert sys.executable in mermaid.INSTALL_COMMAND
    failed = mermaid.import_failed_reason(
        ImportError("libfoo.so: cannot open shared object file"),
        "linux",
        ("glibc", "2.36"),
        "x86_64",
    )
    assert "did not import" in failed and "libfoo.so" in failed
    assert "extra" not in failed and "pip install" not in failed


def test_an_import_failure_on_a_platform_without_a_wheel_says_the_platform() -> None:
    failed = mermaid.import_failed_reason(
        ImportError("GLIBC_2.35 not found"), "linux", ("glibc", "2.31"), "x86_64"
    )
    assert failed == mermaid.missing_reason("linux", ("glibc", "2.31"), "x86_64")
    assert "glibc 2.35" in failed
