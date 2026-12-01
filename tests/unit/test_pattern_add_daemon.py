"""The daemon `pattern_add` plan request: what the shell receives and what it routes to."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from beyond_local_file.blfrc import runtime_home
from beyond_local_file.configuration_set import ConfigurationSet
from beyond_local_file.daemon.catchup import run_catch_up
from beyond_local_file.daemon.handlers import handle_request
from beyond_local_file.daemon.live import LiveSync
from beyond_local_file.daemon.store import save_snapshot
from beyond_local_file.daemon.workers import WorkerUnit, build_worker_units, route_worker_unit
from beyond_local_file.operations.result import PatternAddOutcome, PatternAddResult, from_ipc

_PATTERN = "module-*/docs/adr"
_UC = "module-uc/docs/adr"
_DEVICE = "module-device/docs/adr"
_VSCODE = ".vscode"


def _write(path: Path, text: str = "x\n") -> None:
    """Write *text* to *path*, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _declare(
    tmp_path: Path, entries: tuple[str, ...] = (_UC, _DEVICE, _VSCODE), targets: tuple[str, ...] = ("app",)
) -> Path:
    """Write a mapping of project `docs-hub` to the *targets* listing *entries*, and return its path."""
    lines = "".join(f"      - {entry}\n" for entry in entries)
    roots = ", ".join(str(tmp_path / name) for name in targets)
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"docs-hub:\n  - target: [{roots}]\n    subpath:\n{lines}")
    return config_path


def _workspace(tmp_path: Path) -> tuple[Path, Path]:
    """One hub and one target holding every declared entry; return the config path and the target."""
    target = tmp_path / "app"
    for root in (tmp_path / "docs-hub", target):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    return _declare(tmp_path), target


def _plan_request(path: Path, pattern: str = _PATTERN) -> dict[str, object]:
    """Return the plan request a shell sends for *pattern* run in *path*."""
    return {"op": "pattern_add", "phase": "plan", "path": str(path), "pattern": pattern}


def test_plan_reports_the_owner_and_consumed_entries_and_writes_nothing(tmp_path: Path) -> None:
    """A plan names the owning project and its consumed entries and leaves the mapping file untouched."""
    config_path, target = _workspace(tmp_path)
    yaml_before = config_path.read_bytes()

    response = handle_request(config_path, _plan_request(target))

    assert response == {
        "exit_code": 0,
        "kind": "pattern_add",
        "outcome": "plan",
        "errors": [],
        "project_name": "docs-hub",
        "config_path": str(config_path),
        "targets": [str(target)],
        "pattern": _PATTERN,
        "consumed": [_UC, _DEVICE],
        "absent": [],
        "extras": [],
        "adopted": [],
        "git_excludes": [],
    }
    assert config_path.read_bytes() == yaml_before


def test_plan_from_a_subdirectory_resolves_the_target_project_that_holds_it(tmp_path: Path) -> None:
    """A path inside the target project plans for that target, as `blf managed` does."""
    config_path, target = _workspace(tmp_path)

    response = handle_request(config_path, _plan_request(target / "module-uc" / "docs"))

    assert response["outcome"] == "plan"
    assert response["targets"] == [str(target)]
    assert response["consumed"] == [_UC, _DEVICE]


def test_plan_reports_extras_on_another_target_and_entries_absent_everywhere(tmp_path: Path) -> None:
    """An item only a second target holds is an extra; a consumed entry nobody holds is absent."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _VSCODE):
            _write(root / entry / "note.md")
    fork = tmp_path / "app-fork"
    _write(fork / "module-new/docs/adr" / "note.md")
    config_path = _declare(tmp_path, targets=("app", "app-fork"))

    response = handle_request(config_path, _plan_request(tmp_path / "app"))

    assert response["consumed"] == [_UC, _DEVICE]
    assert response["absent"] == [_DEVICE]
    assert response["extras"] == [["module-new/docs/adr", [str(fork)]]]
    assert response["targets"] == [str(tmp_path / "app"), str(fork)]


def test_a_pattern_without_a_star_is_refused_with_the_usage_exit_code(tmp_path: Path) -> None:
    """A literal path is not an item pattern: exit 2, the planner's message, nothing named."""
    config_path, target = _workspace(tmp_path)

    response = handle_request(config_path, _plan_request(target, pattern=_UC))

    assert response == {
        "exit_code": 2,
        "kind": "pattern_add",
        "outcome": "refused",
        "errors": ["Error: 'module-uc/docs/adr' is not an item pattern: it contains no '*'."],
        "project_name": "",
        "config_path": "",
        "targets": [],
        "pattern": "",
        "consumed": [],
        "absent": [],
        "extras": [],
        "adopted": [],
        "git_excludes": [],
    }


def test_a_pattern_that_matches_no_declared_entry_is_refused_with_both_message_lines(tmp_path: Path) -> None:
    """No literal entry fits the pattern: exit 1 and the planner's two lines, in order."""
    config_path, target = _workspace(tmp_path)

    response = handle_request(config_path, _plan_request(target, pattern="docs-*/guide"))

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == [
        f"Error: no entry declared for {target} matches docs-*/guide.",
        "`pattern add` replaces declared entries with a pattern. "
        "To declare a new pattern, edit the mapping file and run `blf daemon reload`.",
    ]


def _two_hubs(tmp_path: Path) -> tuple[Path, Path]:
    """Project `a-hub` lists module-uc, project `b-hub` lists module-device, both for `app`.

    Returns:
        The config path and the target.
    """
    target = tmp_path / "app"
    target.mkdir()
    for hub, entry in (("a-hub", _UC), ("b-hub", _DEVICE)):
        _write(tmp_path / hub / entry / "note.md")
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"a-hub:\n  - target: {target}\n    subpath:\n      - {_UC}\n"
        f"b-hub:\n  - target: {target}\n    subpath:\n      - {_DEVICE}\n"
    )
    return config_path, target


def test_a_pattern_matching_entries_of_two_projects_is_refused(tmp_path: Path) -> None:
    """Two owners would leave one's literals overlapping the pattern: exit 1, both named."""
    config_path, target = _two_hubs(tmp_path)

    response = handle_request(config_path, _plan_request(target))

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == [
        f"Error: '{_PATTERN}' matches entries of more than one mapping on {target}: "
        f"a-hub mapping 1 ({_UC}); b-hub mapping 1 ({_DEVICE}). "
        "One mapping must own the pattern. Narrow the pattern."
    ]


def test_a_directory_no_mapping_targets_is_refused(tmp_path: Path) -> None:
    """A path outside every target project gets the exact error and exit 1."""
    config_path, _target = _workspace(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    response = handle_request(config_path, _plan_request(elsewhere))

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == [f"Error: {elsewhere} is not inside a target project of any mapping."]


def test_a_pattern_the_mapping_already_declares_is_reported_and_nothing_is_written(tmp_path: Path) -> None:
    """Declared: exit 0, the owning project and targets named, nothing to consume."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        _write(root / _UC / "note.md")
    config_path = _declare(tmp_path, entries=(_PATTERN, _VSCODE))
    yaml_before = config_path.read_bytes()

    response = handle_request(config_path, _plan_request(tmp_path / "app"))

    assert response == {
        "exit_code": 0,
        "kind": "pattern_add",
        "outcome": "declared",
        "errors": [],
        "project_name": "docs-hub",
        "config_path": str(config_path),
        "targets": [str(tmp_path / "app")],
        "pattern": _PATTERN,
        "consumed": [],
        "absent": [],
        "extras": [],
        "adopted": [],
        "git_excludes": [],
    }
    assert config_path.read_bytes() == yaml_before


def _committed_units(config_path: Path) -> dict[str, WorkerUnit]:
    """Commit the mapping snapshot and build the daemon's (unstarted) worker units for it."""
    projects = ConfigurationSet(config_path).projects()
    save_snapshot(config_path, projects)
    return build_worker_units(projects, {}, config_path, threading.Event())


def test_the_request_goes_to_the_one_unit_whose_entries_the_pattern_matches(tmp_path: Path) -> None:
    """Of two projects on one target, the pattern's matching literals pick the unit."""
    config_path, target = _two_hubs(tmp_path)
    units = _committed_units(config_path)

    unit = route_worker_unit(_plan_request(target, pattern="module-d*/docs/adr"), units, config_path)

    assert unit is units["b-hub"]


@pytest.mark.parametrize(
    ("pattern", "directory"),
    [
        (_PATTERN, "app"),
        ("docs-*/guide", "app"),
        ("module-d*/docs/adr", "elsewhere"),
    ],
    ids=["entries-of-both-projects", "no-entry-matches", "path-outside-every-target"],
)
def test_the_request_goes_to_no_unit_unless_exactly_one_project_qualifies(
    pattern: str, directory: str, tmp_path: Path
) -> None:
    """Zero or several qualifying projects, or a path outside every target, are answered without a unit."""
    config_path, _target = _two_hubs(tmp_path)
    units = _committed_units(config_path)

    unit = route_worker_unit(_plan_request(tmp_path / directory, pattern=pattern), units, config_path)

    assert unit is None


def test_the_shell_rebuilds_the_result_from_the_envelope(tmp_path: Path) -> None:
    """`from_ipc` turns a pattern_add envelope back into the result the daemon built."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _VSCODE):
            _write(root / entry / "note.md")
    fork = tmp_path / "app-fork"
    _write(fork / "module-new/docs/adr" / "note.md")
    config_path = _declare(tmp_path, targets=("app", "app-fork"))

    result = from_ipc(handle_request(config_path, _plan_request(tmp_path / "app")))

    assert result == PatternAddResult(
        exit_code=0,
        outcome=PatternAddOutcome.PLAN,
        project_name="docs-hub",
        config_path=str(config_path),
        targets=(str(tmp_path / "app"), str(fork)),
        pattern=_PATTERN,
        consumed=(_UC, _DEVICE),
        absent=(_DEVICE,),
        extras=(("module-new/docs/adr", (str(fork),)),),
    )


def _path_keyed_docs(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A global set whose `docs-hub` project is stored under its managed path.

    A second mapping file is what makes the configuration set key projects by path.
    The second project targets a different directory, so it does not own the pattern.

    Returns:
        The global pointer, the target project, and the mapping file that declares `docs-hub`.
    """
    app = tmp_path / "app"
    mapping_dir = tmp_path / "mappings" / "docs"
    for root in (mapping_dir / "docs-hub", app):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    docs_mapping = mapping_dir / "config.yml"
    docs_mapping.write_text(
        f"docs-hub:\n  - target: {app}\n    subpath:\n      - {_UC}\n      - {_DEVICE}\n      - {_VSCODE}\n"
    )
    other_mapping = tmp_path / "mappings" / "other" / "config.yml"
    other_mapping.parent.mkdir(parents=True)
    other_mapping.write_text(f"other-files: {tmp_path / 'other-app'}\n")
    pointer = runtime_home() / "config"
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_text(f"config_file:\n  - {docs_mapping}\n  - {other_mapping}\n")
    projects = ConfigurationSet(pointer).projects()
    assert "docs-hub" not in projects
    assert any(project.managed_project_name == "docs-hub" for project in projects.values())
    save_snapshot(pointer, projects)
    return pointer, app, docs_mapping


def test_a_plan_names_the_owner_when_projects_are_keyed_by_managed_path(tmp_path: Path) -> None:
    """A combined configuration set keys a project by its path. A matching pattern still plans."""
    pointer, app, docs_mapping = _path_keyed_docs(tmp_path)

    response = handle_request(pointer, _plan_request(app))

    assert response["exit_code"] == 0, response
    assert response["outcome"] == "plan"
    assert response["project_name"] == "docs-hub"
    assert response["config_path"] == str(docs_mapping.resolve())
    assert response["consumed"] == [_UC, _DEVICE]
    assert response["extras"] == []


def test_a_commit_rewrites_the_mapping_when_projects_are_keyed_by_managed_path(tmp_path: Path) -> None:
    """The same path-keyed projects still let a commit replace the consumed literals."""
    pointer, app, docs_mapping = _path_keyed_docs(tmp_path)
    projects = ConfigurationSet(pointer).projects()
    live = LiveSync(projects, run_catch_up(projects, tmp_path, None))

    response = handle_request(
        pointer,
        {"op": "pattern_add", "phase": "commit", "path": str(app), "pattern": _PATTERN, "confirmed_extras": []},
        live=live,
    )

    assert response["exit_code"] == 0, response
    assert response["outcome"] == "applied"
    assert response["project_name"] == "docs-hub"
    assert f"      - {_PATTERN}\n" in docs_mapping.read_text()
    assert _UC not in docs_mapping.read_text()


def test_a_flow_style_subpath_list_is_refused_in_the_plan_before_any_prompt(tmp_path: Path) -> None:
    """The plan refuses a flow-style list, naming project and mapping, and leaves the yaml as it was."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _VSCODE):
            _write(root / entry / "note.md")
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"docs-hub:\n  - target: {tmp_path / 'app'}\n    subpath: [{_UC}, {_VSCODE}]\n")
    yaml_before = config_path.read_bytes()

    response = handle_request(config_path, _plan_request(tmp_path / "app"))

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == [
        "Error: the subpath of project 'docs-hub' mapping 1 is a flow-style list. "
        "Rewrite it as a block list, then run the command again."
    ]
    assert config_path.read_bytes() == yaml_before
