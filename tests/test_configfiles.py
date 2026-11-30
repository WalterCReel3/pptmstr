"""
The operator's files are there before a contained launch, made empty where they
were absent and never written where they were not.
"""

from __future__ import annotations

from pathlib import Path

from pptmstr import configfiles, sessions, settings, template_files
from pptmstr.configfiles import EMPTY, ensure_config_files


def test_the_names_are_the_ones_pptmstr_reads_and_the_sandbox_denies() -> None:
    from pptmstr.gate.sandbox import denied_settings

    config = settings.config_dir()
    made = [config / name for name in configfiles.FILES] + [config / configfiles.TEMPLATES]
    assert made == [
        settings.settings_path(),
        sessions.overlay_path(),
        template_files.templates_dir(),
    ]
    assert [Path(d).name for d in denied_settings()] == [p.name for p in made]


def test_an_empty_configuration_directory_gets_all_three(tmp_path: Path) -> None:
    config = tmp_path / "not-yet" / "pptmstr"
    assert ensure_config_files(config) == ()
    assert (config / "templates").is_dir()
    for name in ("settings.json", "sessions.json"):
        assert (config / name).read_bytes() == EMPTY
    assert [p.name for p in config.iterdir() if p.name.startswith(".")] == []


def test_what_it_makes_reads_as_nothing_set(tmp_path: Path) -> None:
    assert ensure_config_files(tmp_path) == ()
    assert settings.load(tmp_path / "settings.json") == settings.Settings()
    assert sessions.load_overlay(tmp_path / "sessions.json") == {}
    assert template_files.load_dir(tmp_path / "templates") == ((), ())


def test_what_is_already_there_is_never_written(tmp_path: Path) -> None:
    (tmp_path / "settings.json").write_text('{"fps": 30}\n', encoding="utf-8")
    (tmp_path / "sessions.json").write_text("not json", encoding="utf-8")
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "crew.toml").write_text('name = "crew"\n', encoding="utf-8")
    assert ensure_config_files(tmp_path) == ()
    assert (tmp_path / "settings.json").read_text(encoding="utf-8") == '{"fps": 30}\n'
    assert (tmp_path / "sessions.json").read_text(encoding="utf-8") == "not json"
    assert (tmp_path / "templates" / "crew.toml").exists()


def test_a_dangling_link_at_a_files_name_is_left_and_not_followed(tmp_path: Path) -> None:
    """
    Following it would create the file wherever the link points.
    """
    (tmp_path / "settings.json").symlink_to(tmp_path / "elsewhere.json")
    assert ensure_config_files(tmp_path) == ()
    assert not (tmp_path / "elsewhere.json").exists()


def test_a_templates_that_is_not_a_directory_is_reported_and_left(tmp_path: Path) -> None:
    """
    An empty regular file there may be a placeholder a sandbox left, or the
    operator's; either way it is not this module's to delete.
    """
    (tmp_path / "templates").write_bytes(b"")
    unmade = ensure_config_files(tmp_path)
    assert [u.path for u in unmade] == [tmp_path / "templates"]
    assert "not a directory" in unmade[0].reason
    assert (tmp_path / "templates").is_file()
    assert (tmp_path / "settings.json").read_bytes() == EMPTY
    assert (tmp_path / "sessions.json").read_bytes() == EMPTY


def test_a_configuration_directory_that_cannot_be_made_is_reported(tmp_path: Path) -> None:
    (tmp_path / "file").write_bytes(b"")
    unmade = ensure_config_files(tmp_path / "file" / "pptmstr")
    assert [u.path for u in unmade] == [tmp_path / "file" / "pptmstr"]
    assert "could not be made" in unmade[0].reason


def test_running_twice_changes_nothing_the_first_made(tmp_path: Path) -> None:
    assert ensure_config_files(tmp_path) == ()
    before = {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()}
    assert ensure_config_files(tmp_path) == ()
    assert {p.name: p.stat().st_mtime_ns for p in tmp_path.iterdir()} == before
