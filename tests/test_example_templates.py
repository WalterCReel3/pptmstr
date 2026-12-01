"""
The example templates under ``examples/templates/``: each loads as written through
the loader the app uses, none takes a built-in's name, and the ones that vary a
built-in's models vary nothing else.

The app never reads that folder; the operator copies the files into
``template_files.templates_dir()``. So nothing but this file notices one that has
stopped loading, and a file that does not load is one the operator finds refused
under New Task's combo after a restart.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pptmstr import templates
from pptmstr.template_files import SUFFIX, load_dir, parse_template
from pptmstr.templates import READ_ONLY_TOOLS, WorkTemplate

EXAMPLES = Path(__file__).resolve().parent.parent / "examples" / "templates"

FILES = sorted(EXAMPLES.glob(f"*{SUFFIX}"))

# Each multi-model variant of a built-in, and the built-in whose prompts it reuses.
VARIANTS = {
    "feature-split": templates.FEATURE,
    "feature-lean": templates.FEATURE,
    "feature-heavy-review": templates.FEATURE,
    "research-split": templates.RESEARCH,
    "research-wide": templates.RESEARCH,
}


def _parsed(path: Path) -> WorkTemplate:
    made = parse_template(path.stem, path.read_text(encoding="utf-8"))
    assert isinstance(made, WorkTemplate), f"{path.name} is refused: {made}"
    return made


def test_the_examples_are_the_six_the_readme_lists() -> None:
    names = {path.stem for path in FILES}
    assert names == {*VARIANTS, "deep-research"}
    readme = (EXAMPLES / "README.md").read_text(encoding="utf-8")
    for name in names:
        assert f"`{name}{SUFFIX}`" in readme, name


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_an_example_parses_with_no_refusal(path: Path) -> None:
    _parsed(path)


def test_the_folder_loads_whole_through_the_apps_loader() -> None:
    loaded, refused = load_dir(EXAMPLES)
    assert refused == ()
    assert sorted(t.name for t in loaded) == sorted(path.stem for path in FILES)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_no_example_takes_a_built_in_name(path: Path) -> None:
    assert path.stem not in {built.name for built in templates.BUILT_IN}


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_every_role_names_its_model_and_its_effort(path: Path) -> None:
    """The point of the files: a role that inherits is what the built-ins already do."""
    for role in _parsed(path).roles:
        assert role.model not in (None, "inherit"), (path.stem, role.name)
        assert role.effort is not None, (path.stem, role.name)


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.stem)
def test_the_description_names_the_session_model_to_pick(path: Path) -> None:
    """A template cannot set the lead's model, so the combo's line says which to pick."""
    description = _parsed(path).description
    assert "a template cannot set the lead's model" in description
    expected = "Fable 5.1" if path.stem == "deep-research" else "Opus at high"
    assert f"Pick {expected} for the session in New Task" in description


@pytest.mark.parametrize("name", sorted(VARIANTS))
def test_a_variant_differs_from_its_built_in_only_in_models_and_efforts(name: str) -> None:
    """
    So a difference between a run of the variant and a run of the built-in is the
    models' and the efforts', and not a prompt that drifted.
    """
    built_in = VARIANTS[name]
    variant = _parsed(EXAMPLES / f"{name}{SUFFIX}")
    assert variant.lead_prompt == built_in.lead_prompt
    assert variant.spawn_order == built_in.spawn_order
    assert variant.role_names() == built_in.role_names()
    for role in variant.roles:
        original = built_in.role(role.name)
        assert original is not None
        assert (role.description, role.prompt, role.tools) == (
            original.description,
            original.prompt,
            original.tools,
        ), role.name


def test_deep_research_gives_a_write_tool_to_the_writer_and_to_nobody_else() -> None:
    team = _parsed(EXAMPLES / f"deep-research{SUFFIX}")
    assert team.role_names() == ("reader", "analyst", "skeptic", "writer", "citation-checker")
    assert set(team.spawn_order) == set(team.role_names())
    for role in team.roles:
        expected = (*READ_ONLY_TOOLS, "Write", "Edit") if role.name == "writer" else READ_ONLY_TOOLS
        assert role.tools == expected, role.name
    pairs = {role.name: (role.model, role.effort) for role in team.roles}
    assert pairs == {
        "reader": ("haiku", "medium"),
        "analyst": ("sonnet", "high"),
        "skeptic": ("opus", "high"),
        "writer": ("opus", "high"),
        "citation-checker": ("sonnet", "medium"),
    }


def test_the_variants_run_on_the_pairs_the_task_chose() -> None:
    assert {
        name: {
            role.name: (role.model, role.effort)
            for role in _parsed(EXAMPLES / f"{name}.toml").roles
        }
        for name in VARIANTS
    } == {
        "feature-split": {"builder": ("sonnet", "high"), "reviewer": ("opus", "high")},
        "feature-lean": {"builder": ("sonnet", "medium"), "reviewer": ("sonnet", "high")},
        "feature-heavy-review": {"builder": ("sonnet", "high"), "reviewer": ("opus", "xhigh")},
        "research-split": {"investigator": ("sonnet", "high"), "skeptic": ("opus", "high")},
        "research-wide": {"investigator": ("haiku", "medium"), "skeptic": ("opus", "high")},
    }
