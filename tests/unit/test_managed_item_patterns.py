"""`blf managed` reports item patterns collapsed: explicit items plus declared patterns."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import jsonschema

from beyond_local_file.managed import MANAGED_SCHEMA, managed_answer
from beyond_local_file.model.config import ConfigProject, Mapping


def _project(name: str, hub: Path, mappings: list[Mapping]) -> ConfigProject:
    hub.mkdir(parents=True, exist_ok=True)
    return ConfigProject(managed_project_name=name, managed_project_path=hub, mappings=mappings)


def _only_project(answer: dict[str, Any]) -> dict[str, Any]:
    (project,) = answer["managed_projects"]
    return project


def test_pattern_is_listed_and_its_matches_are_not_expanded(tmp_path: Path) -> None:
    """A literal stays in items; the pattern appears once, anchored at the hub, without its matches."""
    target = tmp_path / "repo"
    target.mkdir()
    hub = tmp_path / "team-kit"
    (hub / "module-uc/docs/adr").mkdir(parents=True)
    (hub / "module-device/docs/adr").mkdir(parents=True)
    projects = {
        "team-kit": _project("team-kit", hub, [Mapping(targets=[target], subpaths=[".vscode", "module-*/docs/adr"])])
    }

    project = _only_project(managed_answer(projects, target))

    assert project["items"] == [{"path": ".vscode", "hub_path": f"{hub}/.vscode"}]
    assert project["item_patterns"] == [{"pattern": "module-*/docs/adr", "hub_pattern": f"{hub}/module-*/docs/adr"}]


def test_only_patterns_leaves_items_empty(tmp_path: Path) -> None:
    """A mapping of patterns alone yields no explicit items."""
    target = tmp_path / "repo"
    target.mkdir()
    hub = tmp_path / "team-kit"
    (hub / "module-uc/docs/adr").mkdir(parents=True)
    projects = {"team-kit": _project("team-kit", hub, [Mapping(targets=[target], subpaths=["module-*/docs/adr"])])}

    project = _only_project(managed_answer(projects, target))

    assert project["items"] == []
    assert project["item_patterns"] == [{"pattern": "module-*/docs/adr", "hub_pattern": f"{hub}/module-*/docs/adr"}]


def test_same_pattern_in_two_mappings_is_listed_once(tmp_path: Path) -> None:
    """Patterns dedupe across mappings that target the directory; other mappings add nothing."""
    target = tmp_path / "repo"
    other = tmp_path / "other"
    target.mkdir()
    other.mkdir()
    hub = tmp_path / "team-kit"
    projects = {
        "team-kit": _project(
            "team-kit",
            hub,
            [
                Mapping(targets=[target], subpaths=["a-*/docs", "b-*/docs"]),
                Mapping(targets=[target, other], subpaths=["a-*/docs"]),
                Mapping(targets=[other], subpaths=["c-*/docs"]),
            ],
        )
    }

    project = _only_project(managed_answer(projects, target))

    assert [entry["pattern"] for entry in project["item_patterns"]] == ["a-*/docs", "b-*/docs"]


def test_each_project_reports_its_own_patterns(tmp_path: Path) -> None:
    """Two contributing projects each list only their own patterns."""
    target = tmp_path / "repo"
    target.mkdir()
    hub_a = tmp_path / "a-kit"
    hub_b = tmp_path / "b-kit"
    projects = {
        "a-kit": _project("a-kit", hub_a, [Mapping(targets=[target], subpaths=["x-*/docs"])]),
        "b-kit": _project("b-kit", hub_b, [Mapping(targets=[target], subpaths=["y-*/notes", "z.md"])]),
    }

    answer = managed_answer(projects, target)

    by_name = {project["name"]: project for project in answer["managed_projects"]}
    assert by_name["a-kit"]["item_patterns"] == [{"pattern": "x-*/docs", "hub_pattern": f"{hub_a}/x-*/docs"}]
    assert by_name["b-kit"]["item_patterns"] == [{"pattern": "y-*/notes", "hub_pattern": f"{hub_b}/y-*/notes"}]
    assert by_name["b-kit"]["items"] == [{"path": "z.md", "hub_path": f"{hub_b}/z.md"}]


def test_sync_all_lists_present_names_and_no_patterns(tmp_path: Path) -> None:
    """A sync-all mapping keeps listing present hub names and declares no patterns."""
    target = tmp_path / "repo"
    target.mkdir()
    hub = tmp_path / "team-kit"
    (hub / "docs").mkdir(parents=True)
    (hub / "notes.md").write_text("n")
    projects = {"team-kit": _project("team-kit", hub, [Mapping(targets=[target], subpaths=None)])}

    project = _only_project(managed_answer(projects, target))

    assert [item["path"] for item in project["items"]] == ["docs", "notes.md"]
    assert project["item_patterns"] == []


def test_literal_only_config_reports_empty_patterns(tmp_path: Path) -> None:
    """Without patterns the document is unchanged apart from an empty item_patterns array."""
    target = tmp_path / "repo"
    target.mkdir()
    hub = tmp_path / "team-kit"
    projects = {"team-kit": _project("team-kit", hub, [Mapping(targets=[target], subpaths=[".kiro/steering", "a.md"])])}

    project = _only_project(managed_answer(projects, target))

    assert project["items"] == [
        {"path": ".kiro/steering", "hub_path": f"{hub}/.kiro/steering"},
        {"path": "a.md", "hub_path": f"{hub}/a.md"},
    ]
    assert project["item_patterns"] == []


def test_real_answer_with_patterns_validates_against_schema(tmp_path: Path) -> None:
    """An answer carrying patterns validates, and the schema documents the match rule."""
    target = tmp_path / "repo"
    target.mkdir()
    projects = {
        "team-kit": _project(
            "team-kit", tmp_path / "team-kit", [Mapping(targets=[target], subpaths=["a.md", "module-*/docs/adr"])]
        )
    }
    validator = jsonschema.Draft202012Validator(MANAGED_SCHEMA)

    validator.validate(managed_answer(projects, target))

    project_schema = MANAGED_SCHEMA["properties"]["managed_projects"]["items"]
    assert "item_patterns" in project_schema["required"]
    pattern_schema = project_schema["properties"]["item_patterns"]["items"]
    assert "one or more characters" in pattern_schema["description"]
    assert "one or more characters" in project_schema["properties"]["item_patterns"]["description"]
    assert "never `/`" in pattern_schema["description"]
    assert "not expanded" in pattern_schema["description"]
    assert "item_patterns" in project_schema["properties"]["items"]["description"]
