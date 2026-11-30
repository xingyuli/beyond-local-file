"""Item patterns at the revlink and remove seams: create overlap, restore and remove supply."""

from __future__ import annotations

from pathlib import Path

import click
import pytest

from beyond_local_file.cli import _choose_create_project, cli
from beyond_local_file.contribution import pattern_overlap_error, pattern_supply_error
from beyond_local_file.daemon.handlers import handle_request
from beyond_local_file.model.config import ConfigProject, Mapping
from tests.daemon_support import daemon_running, invoke_cli, invoke_with_daemon

_PATTERN = "module-*/docs/adr"
_EXISTING = "module-uc/docs/adr"
_COVERED = (
    "module-new/docs/adr",
    "module-new/docs/adr/0001.md",
    "module-new",
)


def _covered_by_pattern(rel: str, project: str = "proj") -> str:
    """Return the exact create rejection for *rel*."""
    return (
        f"Error: '{rel}' is covered by pattern '{_PATTERN}' in {project}; the daemon already projects it."
        " Create or edit files under it in the managed project or any target project."
    )


def _supplied_by_pattern(rel: str, project: str = "proj") -> str:
    """Return the exact restore/remove rejection for *rel*."""
    return (
        f"Error: '{rel}' is supplied by pattern '{_PATTERN}' in {project}."
        " Delete it in the managed project or any target project to stop projecting it,"
        " or edit the pattern."
    )


def _write(path: Path, text: str) -> None:
    """Write *text* to *path*, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _workspace(tmp_path: Path, literals: tuple[str, ...] = (".vscode",)) -> tuple[Path, Path, Path]:
    """One hub, one target, the pattern plus *literals*, every item already on both sides.

    Returns:
        Config path, hub, target.
    """
    hub = tmp_path / "proj"
    target = tmp_path / "target"
    hub.mkdir()
    target.mkdir()
    for root in (hub, target):
        _write(root / _EXISTING / "0000.md", "base\n")
        for literal in literals:
            _write(root / literal / "settings.json", "{}\n")
    entries = "".join(f"      - {literal}\n" for literal in literals)
    config_path = tmp_path / "config.yml"
    config_path.write_text(f'proj:\n  - target: {target}\n    subpath:\n      - "{_PATTERN}"\n{entries}')
    return config_path, hub, target


def _tree(root: Path) -> list[str]:
    """Return every path under *root* with its text, sorted."""
    return sorted(f"{p.relative_to(root)}={p.read_text() if p.is_file() else '<dir>'}" for p in root.rglob("*"))


@pytest.mark.parametrize("rel", _COVERED)
def test_create_overlapping_a_pattern_is_rejected(
    rel: str, tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """A path a pattern matches, sits under, or is a prefix of is rejected; nothing changes."""
    config_path, hub, target = _workspace(tmp_path)
    monkeypatch.chdir(target)
    with daemon_running(config_path, isolated_home):
        _write(target / "module-new/docs/adr/0001.md", "decision\n")
        yaml_before = config_path.read_text()
        hub_before = _tree(hub)

        result = invoke_cli(["--config", str(config_path), "revlink", "create", rel], env=isolated_home)

    assert result.exit_code == 1, result.output
    assert result.output.strip() == _covered_by_pattern(rel)
    assert config_path.read_text() == yaml_before
    assert _tree(hub) == hub_before
    assert (target / "module-new/docs/adr/0001.md").read_text() == "decision\n"


def test_create_overlapping_a_pattern_is_rejected_with_dry_run(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """--dry-run gets the same rejection."""
    config_path, hub, target = _workspace(tmp_path)
    monkeypatch.chdir(target)
    with daemon_running(config_path, isolated_home):
        _write(target / "module-new/docs/adr/0001.md", "decision\n")
        hub_before = _tree(hub)

        result = invoke_cli(
            ["--config", str(config_path), "revlink", "create", "--dry-run", "module-new/docs/adr"],
            env=isolated_home,
        )

    assert result.exit_code == 1, result.output
    assert result.output.strip() == _covered_by_pattern("module-new/docs/adr")
    assert _tree(hub) == hub_before


def test_create_of_a_path_no_pattern_overlaps_still_adds_a_literal_entry(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """A mapping with a pattern still adopts an unrelated path as a literal entry."""
    config_path, hub, target = _workspace(tmp_path)
    _write(target / "other/file.md", "other\n")
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, ["revlink", "create", "other/file.md"], isolated_home)

    assert result.exit_code == 0, result.output
    assert (hub / "other/file.md").read_text() == "other\n"
    assert "      - other/file.md" in config_path.read_text()
    assert f'"{_PATTERN}"' in config_path.read_text()


def test_create_rejects_a_pattern_of_the_second_contributor_without_a_hub_prompt(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """Two projects target the directory; the pattern is declared by the second one."""
    first = tmp_path / "a-hub"
    second = tmp_path / "proj"
    target = tmp_path / "target"
    for directory in (first, second, target):
        directory.mkdir()
    for root in (first, target):
        _write(root / "a-only.txt", "a\n")
    for root in (second, target):
        _write(root / _EXISTING / "0000.md", "base\n")
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f"a-hub:\n  target: {target}\n  subpath:\n    - a-only.txt\n"
        f'proj:\n  target: {target}\n  subpath:\n    - "{_PATTERN}"\n'
    )
    monkeypatch.chdir(target)
    with daemon_running(config_path, isolated_home):
        _write(target / "module-new/docs/adr/0001.md", "decision\n")
        yaml_before = config_path.read_text()

        result = invoke_cli(
            ["--config", str(config_path), "revlink", "create", "module-new"],
            env=isolated_home,
        )

    assert result.exit_code == 1, result.output
    assert result.output.strip() == _covered_by_pattern("module-new")
    assert "Choose a managed project" not in result.output
    assert "More than one managed project" not in result.output
    assert config_path.read_text() == yaml_before
    assert not (first / "module-new").exists()
    assert not (second / "module-new").exists()


def test_create_of_a_path_outside_the_target_with_one_contributor_does_not_raise(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """One contributor and a PATH outside CWD: the hub is still known, no pattern check runs, no ValueError."""
    config_path, _hub, target = _workspace(tmp_path)
    monkeypatch.chdir(target)
    outside = tmp_path / "elsewhere.md"
    ctx = click.Context(cli, obj={"config": str(config_path)})

    chosen = _choose_create_project(ctx, target.resolve(), str(outside))

    assert chosen == ("proj", None)


def test_create_cli_of_a_path_outside_cwd_is_refused_before_any_pattern_check(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """The shell reports the path error, not a traceback."""
    config_path, _hub, target = _workspace(tmp_path)
    (tmp_path / "elsewhere.md").write_text("x\n")
    monkeypatch.chdir(target)

    result = invoke_cli(
        ["--config", str(config_path), "revlink", "create", "../elsewhere.md"],
        env=isolated_home,
    )

    assert result.exit_code == 1, result.output
    assert result.output.strip() == "Error: PATH must be inside the current directory: ../elsewhere.md"


_COMMANDS = (
    ("revlink", "restore"),
    ("remove",),
    ("remove", "--force"),
)


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
@pytest.mark.parametrize("command", _COMMANDS, ids="-".join)
def test_restore_and_remove_of_a_pattern_supplied_item_are_rejected(
    command: tuple[str, ...], dry_run: bool, tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """An item only the pattern supplies is refused; disks and yaml stay as they were."""
    config_path, hub, target = _workspace(tmp_path)
    monkeypatch.chdir(target)
    yaml_before = config_path.read_text()
    args = [*command, *(["--dry-run"] if dry_run else []), _EXISTING]

    result = invoke_with_daemon(config_path, args, isolated_home)

    assert result.exit_code == 1, result.output
    assert result.output.strip() == _supplied_by_pattern(_EXISTING)
    assert config_path.read_text() == yaml_before
    assert (hub / _EXISTING / "0000.md").read_text() == "base\n"
    assert (target / _EXISTING / "0000.md").read_text() == "base\n"


def test_restore_of_a_file_under_a_pattern_match_is_rejected(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """A path under a match is covered by the pattern, so restore refuses it too."""
    config_path, hub, target = _workspace(tmp_path)
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, ["revlink", "restore", f"{_EXISTING}/0000.md"], isolated_home)

    assert result.exit_code == 1, result.output
    assert result.output.strip() == _supplied_by_pattern(f"{_EXISTING}/0000.md")
    assert (hub / _EXISTING / "0000.md").read_text() == "base\n"


@pytest.mark.parametrize(
    "command",
    [("revlink", "restore"), ("remove",)],
    ids="-".join,
)
def test_restore_and_remove_of_a_literal_beside_a_pattern_work_as_before(
    command: tuple[str, ...], tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """A literal item in a mapping that also has a pattern is released; the pattern stays."""
    config_path, hub, target = _workspace(tmp_path)
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, [*command, ".vscode"], isolated_home)

    assert result.exit_code == 0, result.output
    assert not (hub / ".vscode").exists()
    assert (hub / _EXISTING / "0000.md").read_text() == "base\n"
    yaml_after = config_path.read_text()
    assert ".vscode" not in yaml_after
    assert f'"{_PATTERN}"' in yaml_after
    assert (target / ".vscode").exists() == (command == ("revlink", "restore"))


def test_restore_of_a_nested_literal_beside_a_non_overlapping_pattern_works_as_before(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """A nested literal entry equal to PATH is released although a pattern shares its mapping."""
    config_path, hub, target = _workspace(tmp_path, literals=(".kiro/hooks",))
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, ["revlink", "restore", ".kiro/hooks"], isolated_home)

    assert result.exit_code == 0, result.output
    assert not (hub / ".kiro/hooks").exists()
    assert (target / ".kiro/hooks/settings.json").read_text() == "{}\n"
    assert ".kiro/hooks" not in config_path.read_text()


def test_a_literal_entry_equal_to_the_path_is_never_a_pattern_supply(tmp_path: Path) -> None:
    """When the mapping lists the path literally, the pattern does not claim it."""
    target = tmp_path / "target"
    project = ConfigProject(
        managed_project_name="proj",
        managed_project_path=tmp_path / "proj",
        mappings=[Mapping(targets=[target], subpaths=["*/adr", "uc/adr"])],
    )

    assert pattern_supply_error({"proj": project}, target, "uc/adr") is None
    assert pattern_supply_error({"proj": project}, target, "other/adr") == (
        "Error: 'other/adr' is supplied by pattern '*/adr' in proj."
        " Delete it in the managed project or any target project to stop projecting it,"
        " or edit the pattern."
    )


def test_literal_only_mappings_never_reject(tmp_path: Path) -> None:
    """Without an item pattern neither check has anything to say."""
    target = tmp_path / "target"
    project = ConfigProject(
        managed_project_name="proj",
        managed_project_path=tmp_path / "proj",
        mappings=[Mapping(targets=[target], subpaths=[".vscode", "docs/adr"])],
    )
    projects = {"proj": project}

    assert pattern_overlap_error(projects, target, "docs/adr/0001.md") is None
    assert pattern_overlap_error(projects, target, "docs") is None
    assert pattern_supply_error(projects, target, "docs/adr") is None


@pytest.mark.parametrize(
    ("request_fields", "expected"),
    [
        ({"op": "create", "path": "module-new", "project_name": "proj"}, _covered_by_pattern("module-new")),
        ({"op": "create", "path": "module-new/docs/adr", "dry_run": True}, _covered_by_pattern("module-new/docs/adr")),
        ({"op": "restore", "path": _EXISTING}, _supplied_by_pattern(_EXISTING)),
        ({"op": "remove", "path": _EXISTING, "force": True}, _supplied_by_pattern(_EXISTING)),
    ],
    ids=["create-prefix", "create-dry-run", "restore", "remove-force"],
)
def test_the_daemon_handler_applies_the_same_rejections(
    request_fields: dict[str, object], expected: str, tmp_path: Path
) -> None:
    """A client that skips the shell checks still gets them from the daemon."""
    config_path, hub, target = _workspace(tmp_path)
    _write(target / "module-new/docs/adr/0001.md", "decision\n")
    yaml_before = config_path.read_text()

    response = handle_request(config_path, {"cwd": str(target), **request_fields})

    assert response == {"exit_code": 1, "kind": "failed", "lines": [expected]}
    assert config_path.read_text() == yaml_before
    assert not (hub / "module-new").exists()
    assert (hub / _EXISTING / "0000.md").read_text() == "base\n"
