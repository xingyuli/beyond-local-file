"""The daemon `pattern_add` commit request: splice, replace, tick, persist."""

from __future__ import annotations

from pathlib import Path

from beyond_local_file.configuration_set import ConfigurationSet
from beyond_local_file.daemon.catchup import run_catch_up
from beyond_local_file.daemon.handlers import handle_request
from beyond_local_file.daemon.live import LiveSync
from beyond_local_file.daemon.pattern_matches import load_pattern_matches
from beyond_local_file.daemon.store import load_snapshot, save_snapshot
from beyond_local_file.operations.result import from_ipc

_PATTERN = "module-*/docs/adr"
_UC = "module-uc/docs/adr"
_DEVICE = "module-device/docs/adr"
_VSCODE = ".vscode"
_NEW = "module-new/docs/adr"


def _write(path: Path, text: str = "x\n") -> None:
    """Write *text* to *path*, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _declare(tmp_path: Path, targets: tuple[str, ...] = ("app",)) -> Path:
    """Write the mapping of project `docs-hub` to the *targets* listing uc, device and .vscode."""
    roots = ", ".join(str(tmp_path / name) for name in targets)
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"docs-hub:\n  - target: [{roots}]\n    subpath:\n      - {_UC}\n      - {_DEVICE}\n      - {_VSCODE}\n"
    )
    return config_path


def _make_git_repo(directory: Path) -> Path:
    """Create a fake Git repository root and return its exclude file path."""
    exclude = directory / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True)
    exclude.write_text("# preserved\n")
    return exclude


def _live(config_path: Path) -> LiveSync:
    """Commit the snapshot, catch up, and return the unit's live observer as the daemon holds it."""
    projects = ConfigurationSet(config_path).projects()
    save_snapshot(config_path, projects)
    return LiveSync(projects, run_catch_up(projects, config_path.parent, None))


def _commit_request(path: Path, confirmed_extras: tuple[str, ...] = ()) -> dict[str, object]:
    """Return the commit request a shell sends after the user confirmed *confirmed_extras*."""
    return {
        "op": "pattern_add",
        "phase": "commit",
        "path": str(path),
        "pattern": _PATTERN,
        "confirmed_extras": list(confirmed_extras),
    }


def test_commit_without_extras_rewrites_the_mapping_and_leaves_every_file_alone(tmp_path: Path) -> None:
    """Consumed entries become the pattern in yaml, snapshot and pattern-matches; no file changes."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md", f"{entry}\n")
    config_path = _declare(tmp_path)
    live = _live(config_path)

    response = handle_request(config_path, _commit_request(tmp_path / "app"), live=live)

    assert response == {
        "exit_code": 0,
        "kind": "pattern_add",
        "outcome": "applied",
        "errors": [],
        "project_name": "docs-hub",
        "config_path": str(config_path),
        "targets": [str(tmp_path / "app")],
        "pattern": _PATTERN,
        "consumed": [_UC, _DEVICE],
        "absent": [],
        "extras": [],
        "adopted": [],
        "git_excludes": [],
    }
    assert config_path.read_text() == (
        f"docs-hub:\n  - target: [{tmp_path / 'app'}]\n    subpath:\n      - {_PATTERN}\n      - {_VSCODE}\n"
    )
    snapshot = load_snapshot(config_path)
    assert snapshot is not None
    assert snapshot["docs-hub"].mappings[0].subpaths == [_PATTERN, _VSCODE]
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _DEVICE, _VSCODE):
            assert (root / entry / "note.md").read_text() == f"{entry}\n"
    assert load_pattern_matches(config_path) == {"docs-hub": {_PATTERN: [_DEVICE, _UC]}}


def test_commit_adopts_a_confirmed_extra_into_the_hub_and_the_other_target(tmp_path: Path) -> None:
    """An extra only the fork holds is copied to the hub and `app`, and every target excludes it."""
    app, fork = tmp_path / "app", tmp_path / "app-fork"
    for root in (tmp_path / "docs-hub", app, fork):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    _write(fork / _NEW / "0001.md", "decision\n")
    config_path = _declare(tmp_path, targets=("app", "app-fork"))
    live = _live(config_path)
    excludes = {root: _make_git_repo(root) for root in (app, fork)}

    response = handle_request(config_path, _commit_request(app, (_NEW,)), live=live)

    assert response["exit_code"] == 0
    assert response["outcome"] == "applied"
    for root in (tmp_path / "docs-hub", app, fork):
        assert (root / _NEW / "0001.md").read_bytes() == b"decision\n"
    for exclude in excludes.values():
        assert exclude.read_text() == f"# preserved\n{_NEW}\n"
    assert from_ipc(response).adopted == ((_NEW, True, 1),)
    assert from_ipc(response).git_excludes == ((_NEW, str(app)), (_NEW, str(fork)))


def test_commit_refuses_when_an_extra_appeared_after_the_plan_and_writes_nothing(tmp_path: Path) -> None:
    """The plan showed no extras; a new match on a target before the commit changes the answer."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    config_path = _declare(tmp_path)
    live = _live(config_path)
    yaml_before = config_path.read_bytes()
    snapshot_before = load_snapshot(config_path)
    _write(tmp_path / "app" / "module-late/docs/adr/0001.md", "late\n")

    response = handle_request(config_path, _commit_request(tmp_path / "app"), live=live)

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == ["Error: the plan changed while you were deciding. Run the command again."]
    assert config_path.read_bytes() == yaml_before
    assert load_snapshot(config_path) == snapshot_before
    assert not (tmp_path / "docs-hub" / "module-late").exists()


def test_commit_refuses_a_confirmed_name_that_no_longer_matches_anything(tmp_path: Path) -> None:
    """Confirming an extra the disks no longer show is a changed plan, not a harmless leftover."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    config_path = _declare(tmp_path)
    live = _live(config_path)
    yaml_before = config_path.read_bytes()

    response = handle_request(config_path, _commit_request(tmp_path / "app", (_NEW,)), live=live)

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == ["Error: the plan changed while you were deciding. Run the command again."]
    assert config_path.read_bytes() == yaml_before


def test_commit_answers_a_refusal_the_recomputed_plan_now_gives_and_writes_nothing(tmp_path: Path) -> None:
    """A reload that commits an overlapping entry after the plan turns the commit into a refusal."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    _write(tmp_path / "notes-hub" / "module-uc/docs" / "note.md")
    config_path = _declare(tmp_path)
    live = _live(config_path)
    with config_path.open("a") as stream:
        stream.write(f"notes-hub:\n  - target: {tmp_path / 'app'}\n    subpath:\n      - module-uc/docs\n")
    save_snapshot(config_path, ConfigurationSet(config_path).projects())
    yaml_before = config_path.read_bytes()
    snapshot_before = load_snapshot(config_path)

    response = handle_request(config_path, _commit_request(tmp_path / "app"), live=live)

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == [
        f"Error: '{_PATTERN}' overlaps 'module-uc/docs' in notes-hub "
        "(both match 'module-uc/docs'). Remove or narrow one of them."
    ]
    assert config_path.read_bytes() == yaml_before
    assert load_snapshot(config_path) == snapshot_before


def test_the_observer_adopts_a_new_match_on_the_next_idle_tick_after_a_commit(tmp_path: Path) -> None:
    """Once the commit has rebuilt the watch roots, a fresh hub item the pattern matches reaches the target."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    config_path = _declare(tmp_path)
    live = _live(config_path)
    handle_request(config_path, _commit_request(tmp_path / "app"), live=live)
    _write(tmp_path / "docs-hub" / "module-fresh/docs/adr/0001.md", "fresh\n")

    live.tick("idle")

    assert (tmp_path / "app" / "module-fresh/docs/adr/0001.md").read_text() == "fresh\n"


def test_commit_refuses_a_flow_style_subpath_list_with_the_splice_message_and_writes_nothing(tmp_path: Path) -> None:
    """A commit that reaches a flow-style list gets the same refusal the plan phase gives."""
    for root in (tmp_path / "docs-hub", tmp_path / "app"):
        for entry in (_UC, _VSCODE):
            _write(root / entry / "note.md")
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"docs-hub:\n  - target: {tmp_path / 'app'}\n    subpath: [{_UC}, {_VSCODE}]\n")
    live = _live(config_path)
    yaml_before = config_path.read_bytes()

    response = handle_request(config_path, _commit_request(tmp_path / "app"), live=live)

    assert response["exit_code"] == 1
    assert response["outcome"] == "refused"
    assert response["errors"] == [
        "Error: the subpath of project 'docs-hub' mapping 1 is a flow-style list. "
        "Rewrite it as a block list, then run the command again."
    ]
    assert config_path.read_bytes() == yaml_before
