"""`blf pattern add` through the public CLI against a real daemon."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import NamedTuple

import pytest

from beyond_local_file.daemon.client import send_when_up
from tests.daemon_support import daemon_running, invoke_cli, invoke_with_daemon

_PATTERN = "module-*/docs/adr"
_UC = "module-uc/docs/adr"
_DEVICE = "module-device/docs/adr"
_VSCODE = ".vscode"


def _write(path: Path, text: str = "x\n") -> None:
    """Write *text* to *path*, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _declare(tmp_path: Path, entries: tuple[str, ...], targets: tuple[Path, ...]) -> Path:
    """Write a mapping of project `proj` to *targets* that lists *entries* literally; return its path."""
    lines = "".join(f"      - {entry}\n" for entry in entries)
    roots = ", ".join(str(target) for target in targets)
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"proj:\n  - target: [{roots}]\n    subpath:\n{lines}")
    return config_path


def _workspace(tmp_path: Path, entries: tuple[str, ...] = (_UC, _DEVICE, _VSCODE)) -> tuple[Path, Path, Path]:
    """One hub and one target that both hold every *entry*, listed literally in the mapping.

    Returns:
        Config path, hub, target.
    """
    hub = tmp_path / "proj"
    target = tmp_path / "target"
    for root in (hub, target):
        for entry in entries:
            _write(root / entry / "note.md")
    return _declare(tmp_path, entries, (target,)), hub, target


def test_dry_run_prints_the_plan_and_writes_nothing(tmp_path: Path, monkeypatch, isolated_home: dict[str, str]) -> None:
    """A dry run in the target prints the entries the pattern replaces and leaves the mapping alone."""
    config_path, _hub, target = _workspace(tmp_path)
    yaml_before = config_path.read_bytes()
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN, "--dry-run"], isolated_home)

    assert result.exit_code == 0, result.output
    assert result.output == (
        f"proj  (config.yml, mapping → {target})\n"
        "\n"
        "Replace 2 entries with module-*/docs/adr:\n"
        "  module-uc/docs/adr\n"
        "  module-device/docs/adr\n"
        "\n"
        "(dry run, nothing written)\n"
    )
    assert config_path.read_bytes() == yaml_before


def test_plan_marks_absent_entries_and_lists_extras_with_where_they_are(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """An entry held nowhere is marked as no longer declared, and an undeclared match is listed with its root."""
    first, second = tmp_path / "first", tmp_path / "second"
    _write(tmp_path / "proj" / _DEVICE / "note.md")
    _write(first / _DEVICE / "note.md")
    _write(second / "module-new/docs/adr/note.md")
    config_path = _declare(tmp_path, (_UC, _DEVICE), (first, second))
    monkeypatch.chdir(first)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN, "--dry-run"], isolated_home)

    assert result.exit_code == 0, result.output
    assert result.output == (
        f"proj  (config.yml, mapping → {first}, {second})\n"
        "\n"
        "Replace 2 entries with module-*/docs/adr:\n"
        "  module-uc/docs/adr       absent everywhere, no longer declared\n"
        "  module-device/docs/adr\n"
        "\n"
        "The pattern also matches 1 item that is not declared today. It will be adopted:\n"
        f"  module-new/docs/adr   on {second}\n"
        "\n"
        "(dry run, nothing written)\n"
    )


def test_plan_with_one_entry_and_several_extras_uses_the_plural_wording(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """One replaced entry reads "1 entry", and several extras read "items" with every root that holds them."""
    config_path, hub, target = _workspace(tmp_path, entries=(_UC,))
    _write(hub / "module-new/docs/adr/note.md")
    _write(hub / "module-other-long/docs/adr/note.md")
    _write(target / "module-other-long/docs/adr/note.md")
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN, "--dry-run"], isolated_home)

    assert result.exit_code == 0, result.output
    assert result.output == (
        f"proj  (config.yml, mapping → {target})\n"
        "\n"
        "Replace 1 entry with module-*/docs/adr:\n"
        "  module-uc/docs/adr\n"
        "\n"
        "The pattern also matches 2 items that are not declared today. They will be adopted:\n"
        f"  module-new/docs/adr          on {hub}\n"
        f"  module-other-long/docs/adr   on {hub}, {target}\n"
        "\n"
        "(dry run, nothing written)\n"
    )


def test_path_argument_selects_the_target_project_from_any_directory(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """A relative PATH inside the target project plans that project even when run from an unrelated directory."""
    config_path, _hub, target = _workspace(tmp_path)
    (target / "src").mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN, "../target/src", "--dry-run"], isolated_home)

    assert result.exit_code == 0, result.output
    assert result.output == (
        f"proj  (config.yml, mapping → {target})\n"
        "\n"
        "Replace 2 entries with module-*/docs/adr:\n"
        "  module-uc/docs/adr\n"
        "  module-device/docs/adr\n"
        "\n"
        "(dry run, nothing written)\n"
    )


class _Refusal(NamedTuple):
    """One CLI scenario: the mappings, the command, where it runs, and what it must answer."""

    projects: dict[str, tuple[str, ...]]
    pattern: str
    run_in: str
    exit_code: int
    message: str


_TWO_ENTRIES = {"proj": (_UC, _DEVICE)}
_REFUSAL_CASES = [
    pytest.param(
        _Refusal(
            _TWO_ENTRIES,
            _UC,
            "target",
            2,
            "Error: 'module-uc/docs/adr' is not an item pattern: it contains no '*'.\n",
        ),
        id="no-star",
    ),
    pytest.param(
        _Refusal(
            _TWO_ENTRIES,
            "docs-*/guide",
            "target",
            1,
            "Error: no entry declared for {target} matches docs-*/guide.\n"
            "`pattern add` replaces declared entries with a pattern. "
            "To declare a new pattern, edit the mapping file and run `blf daemon reload`.\n",
        ),
        id="no-match",
    ),
    pytest.param(
        _Refusal(
            {"a-hub": (_UC,), "b-hub": (_DEVICE,)},
            _PATTERN,
            "target",
            1,
            "Error: 'module-*/docs/adr' matches entries of more than one mapping on {target}: "
            "a-hub mapping 1 (module-uc/docs/adr); b-hub mapping 1 (module-device/docs/adr). "
            "One mapping must own the pattern. Narrow the pattern.\n",
        ),
        id="several-owners",
    ),
    pytest.param(
        _Refusal(
            _TWO_ENTRIES,
            _PATTERN,
            "elsewhere",
            1,
            "Error: {elsewhere} is not inside a target project of any mapping.\n",
        ),
        id="outside-every-target",
    ),
    pytest.param(
        _Refusal(
            {"proj": (_PATTERN, _VSCODE)},
            _PATTERN,
            "target",
            0,
            "module-*/docs/adr is already declared in proj, nothing to add.\n",
        ),
        id="already-declared",
    ),
]


@pytest.mark.parametrize("case", _REFUSAL_CASES)
def test_refusals_print_the_message_without_a_dry_run_notice_and_exit_with_its_code(
    case: _Refusal,
    tmp_path: Path,
    monkeypatch,
    isolated_home: dict[str, str],
) -> None:
    """Each refusal, and a pattern already declared, prints its exact text and the matching exit code."""
    target, elsewhere = tmp_path / "target", tmp_path / "elsewhere"
    elsewhere.mkdir()
    config_text = ""
    for name, entries in case.projects.items():
        config_text += f"{name}:\n  - target: {target}\n    subpath:\n" + "".join(f"      - {e}\n" for e in entries)
        for root in (tmp_path / name, target):
            for entry in (entry for entry in entries if "*" not in entry):
                _write(root / entry / "note.md")
    config_path = tmp_path / "config.yml"
    config_path.write_text(config_text)
    monkeypatch.chdir(tmp_path / case.run_in)

    result = invoke_with_daemon(config_path, ["pattern", "add", case.pattern, "--dry-run"], isolated_home)

    assert result.exit_code == case.exit_code, result.output
    assert result.output == case.message.format(target=target, elsewhere=elsewhere)


def test_daemon_down_prints_the_start_hint_and_exits_one(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """Without a running daemon the command says how to start it and leaves the mapping alone."""
    config_path, _hub, target = _workspace(tmp_path)
    yaml_before = config_path.read_bytes()
    monkeypatch.chdir(target)

    result = invoke_cli(["--config", str(config_path), "pattern", "add", _PATTERN, "--dry-run"], env=isolated_home)

    assert result.exit_code == 1, result.output
    assert result.output == "Error: daemon is not running. Start it with: blf daemon start\n"
    assert config_path.read_bytes() == yaml_before


def test_commit_on_a_real_daemon_rewrites_the_mapping_and_the_next_idle_tick_adopts_new_matches(
    tmp_path: Path, isolated_home: dict[str, str]
) -> None:
    """A commit request reaches the unit's live observer: the yaml is rewritten and the pattern is live."""
    config_path, hub, target = _workspace(tmp_path)
    env = {**isolated_home, "BLF_IDLE_OBSERVE_S": "0.2"}
    request = {"op": "pattern_add", "phase": "commit", "path": str(target), "pattern": _PATTERN, "confirmed_extras": []}

    with daemon_running(config_path, env):
        response = send_when_up(config_path, request)
        _write(hub / "module-new/docs/adr/0001.md", "decision\n")
        adopted = target / "module-new/docs/adr/0001.md"
        deadline = time.monotonic() + 10
        while not adopted.exists() and time.monotonic() < deadline:
            time.sleep(0.1)

    assert response["outcome"] == "applied", response["errors"]
    assert response["exit_code"] == 0
    assert config_path.read_text() == (
        f"proj:\n  - target: [{target}]\n    subpath:\n      - module-*/docs/adr\n      - .vscode\n"
    )
    assert adopted.read_text() == "decision\n"


def test_help_lists_pattern_under_run_anywhere_and_add_under_pattern(isolated_home: dict[str, str]) -> None:
    """Root help places pattern with the run-anywhere commands, and the group help lists add."""
    root_help = invoke_cli(["--help"], env=isolated_home).stdout
    anywhere = root_help.split("Run anywhere")[1].split("Run inside a target project")[0]
    group_help = invoke_cli(["pattern", "--help"], env=isolated_home).stdout

    assert "pattern  Declare item patterns in a mapping." in anywhere
    assert "Other commands" not in root_help
    assert "add" in group_help.split("Commands:")[1]


def _tree(root: Path) -> dict[str, bytes]:
    """Return every file under *root* as relative path -> bytes."""
    return {str(path.relative_to(root)): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def test_apply_without_extras_rewrites_the_mapping_without_a_prompt(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """With nothing to adopt the command prints the plan, applies it at once and leaves every file alone."""
    config_path, hub, target = _workspace(tmp_path)
    hub_before, target_before = _tree(hub), _tree(target)
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN], isolated_home)

    assert result.exit_code == 0, result.output
    assert result.output == (
        f"proj  (config.yml, mapping → {target})\n"
        "\n"
        "Replace 2 entries with module-*/docs/adr:\n"
        "  module-uc/docs/adr\n"
        "  module-device/docs/adr\n"
        "\n"
        f"Added module-*/docs/adr to {config_path}, replacing 2 entries\n"
    )
    assert config_path.read_text() == (
        f"proj:\n  - target: [{target}]\n    subpath:\n      - module-*/docs/adr\n      - .vscode\n"
    )
    assert _tree(hub) == hub_before
    assert _tree(target) == target_before


def _make_git_repo(directory: Path) -> Path:
    """Create a fake Git repository root and return its exclude file path."""
    exclude = directory / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True)
    exclude.write_text("# preserved\n")
    return exclude


class _Fork(NamedTuple):
    """A mapping of `proj` to two targets, where only the second holds an undeclared match."""

    config_path: Path
    hub: Path
    first: Path
    second: Path


_NEW = "module-new/docs/adr"


def _fork_workspace(tmp_path: Path, *, extra_on: tuple[str, ...] = ("second",)) -> _Fork:
    """Hub and two targets that hold every literal entry; *extra_on* names the targets holding `_NEW`.

    Returns:
        The config path, the hub and both targets.
    """
    hub, first, second = tmp_path / "proj", tmp_path / "first", tmp_path / "second"
    for root in (hub, first, second):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md")
    for name in extra_on:
        _write(tmp_path / name / _NEW / "0001.md", "decision\n")
    config_path = _declare(tmp_path, (_UC, _DEVICE, _VSCODE), (first, second))
    return _Fork(config_path, hub, first, second)


def test_apply_with_an_extra_asks_then_adopts_it_and_reports_what_happened(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """Answering yes adopts the extra into the hub and the other target, and the result lists copies and excludes."""
    config_path, hub, first, second = _fork_workspace(tmp_path)
    monkeypatch.chdir(first)

    with daemon_running(config_path, isolated_home):
        _make_git_repo(first)
        _make_git_repo(second)
        result = invoke_cli(["--config", str(config_path), "pattern", "add", _PATTERN], env=isolated_home, input="y\n")

    assert result.exit_code == 0, result.output
    assert result.output == (
        f"proj  (config.yml, mapping → {first}, {second})\n"
        "\n"
        "Replace 2 entries with module-*/docs/adr:\n"
        "  module-uc/docs/adr\n"
        "  module-device/docs/adr\n"
        "\n"
        "The pattern also matches 1 item that is not declared today. It will be adopted:\n"
        f"  module-new/docs/adr   on {second}\n"
        "\n"
        "Apply? [y/N]: y\n"
        "\n"
        f"Added module-*/docs/adr to {config_path}, replacing 2 entries\n"
        "Adopted module-new/docs/adr: copied to the hub, fanned out to 1 target\n"
        "git exclude +module-new/docs/adr on 2 targets\n"
    )
    for root in (hub, first, second):
        assert (root / _NEW / "0001.md").read_bytes() == b"decision\n"


def test_declining_the_prompt_changes_nothing_and_exits_one(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """Answering no leaves the mapping and every replica as they were."""
    config_path, hub, first, second = _fork_workspace(tmp_path)
    yaml_before = config_path.read_bytes()
    trees_before = [_tree(root) for root in (hub, first, second)]
    monkeypatch.chdir(first)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN], isolated_home, input="n\n")

    assert result.exit_code == 1, result.output
    assert result.output.endswith("Apply? [y/N]: n\nNothing changed.\n")
    assert config_path.read_bytes() == yaml_before
    assert [_tree(root) for root in (hub, first, second)] == trees_before


def test_extras_without_a_terminal_commit_nothing_and_say_why(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """With nobody to confirm the adoption, the command refuses instead of adopting silently."""
    config_path, hub, first, second = _fork_workspace(tmp_path)
    yaml_before = config_path.read_bytes()
    trees_before = [_tree(root) for root in (hub, first, second)]
    monkeypatch.chdir(first)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN], isolated_home)

    assert result.exit_code == 1, result.output
    assert result.output.endswith(
        f"  module-new/docs/adr   on {second}\n"
        "\n"
        "Error: the pattern would adopt items that are not declared today, "
        "and there is no terminal to confirm them. Nothing changed.\n"
    )
    assert "Apply?" not in result.output
    assert config_path.read_bytes() == yaml_before
    assert [_tree(root) for root in (hub, first, second)] == trees_before


def test_a_match_that_appears_while_the_user_decides_refuses_the_commit(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """The prompt is the window between plan and commit: a new match there makes the daemon refuse and write nothing."""
    config_path, hub, first, second = _fork_workspace(tmp_path)
    yaml_before = config_path.read_bytes()
    monkeypatch.chdir(first)

    def answer_yes_after_a_new_match_appears() -> bool:
        _write(first / "module-late/docs/adr/0001.md", "late\n")
        return True

    monkeypatch.setattr("beyond_local_file.daemon.client._confirm_apply", answer_yes_after_a_new_match_appears)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN], isolated_home, input="y\n")

    assert result.exit_code == 1, result.output
    assert result.output.endswith(
        f"  module-new/docs/adr   on {second}\n"
        "\n"
        "Error: the plan changed while you were deciding. Run the command again.\n"
    )
    assert config_path.read_bytes() == yaml_before
    assert not (hub / "module-late").exists()
    assert not (hub / _NEW).exists()


@pytest.mark.parametrize("extra_args", [[], ["--dry-run"]], ids=["apply", "dry-run"])
def test_a_flow_style_subpath_list_is_refused_in_both_modes_without_a_prompt(
    extra_args: list[str], tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """The splice cannot edit `subpath: [a, b]`, so the command says so before it asks or writes anything."""
    target = tmp_path / "target"
    for root in (tmp_path / "proj", target):
        for entry in (_UC, _VSCODE):
            _write(root / entry / "note.md")
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"proj:\n  - target: {target}\n    subpath: [{_UC}, {_VSCODE}]\n")
    yaml_before = config_path.read_bytes()
    monkeypatch.chdir(target)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN, *extra_args], isolated_home, input="y\n")

    assert result.exit_code == 1, result.output
    assert result.output == (
        "Error: the subpath of project 'proj' mapping 1 is a flow-style list. "
        "Rewrite it as a block list, then run the command again.\n"
    )
    assert config_path.read_bytes() == yaml_before


def test_after_an_apply_managed_reports_the_pattern_and_a_second_add_is_already_declared(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """`blf managed` lists the pattern instead of the consumed literals, and repeating the command adds nothing."""
    config_path, _hub, target = _workspace(tmp_path)
    monkeypatch.chdir(target)
    config = ["--config", str(config_path)]

    with daemon_running(config_path, isolated_home):
        applied = invoke_cli([*config, "pattern", "add", _PATTERN], env=isolated_home)
        managed = invoke_cli([*config, "managed"], env=isolated_home)
        again = invoke_cli([*config, "pattern", "add", _PATTERN], env=isolated_home)

    assert applied.exit_code == 0, applied.output
    assert managed.exit_code == 0, managed.output
    (project,) = json.loads(managed.stdout)["managed_projects"]
    assert [item["path"] for item in project["items"]] == [_VSCODE]
    assert [entry["pattern"] for entry in project["item_patterns"]] == [_PATTERN]
    assert again.exit_code == 0, again.output
    assert again.output == "module-*/docs/adr is already declared in proj, nothing to add.\n"


def test_apply_leaves_the_consumed_items_on_both_targets(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """Items the hub and one target hold end up on the second target too, with the hub's bytes."""
    hub, first, second = tmp_path / "proj", tmp_path / "first", tmp_path / "second"
    for root in (hub, first):
        for entry in (_UC, _DEVICE, _VSCODE):
            _write(root / entry / "note.md", f"{entry}\n")
    second.mkdir()
    config_path = _declare(tmp_path, (_UC, _DEVICE, _VSCODE), (first, second))
    monkeypatch.chdir(first)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN], isolated_home)

    assert result.exit_code == 0, result.output
    assert result.output.endswith(f"Added module-*/docs/adr to {config_path}, replacing 2 entries\n")
    for root in (hub, first, second):
        for entry in (_UC, _DEVICE, _VSCODE):
            assert (root / entry / "note.md").read_bytes() == f"{entry}\n".encode()


def test_input_that_ends_before_an_answer_counts_as_a_no(
    tmp_path: Path, monkeypatch, isolated_home: dict[str, str]
) -> None:
    """An unusable answer followed by end of input aborts the prompt and applies nothing."""
    config_path, _hub, first, _second = _fork_workspace(tmp_path)
    yaml_before = config_path.read_bytes()
    monkeypatch.chdir(first)

    result = invoke_with_daemon(config_path, ["pattern", "add", _PATTERN], isolated_home, input="maybe\n")

    assert result.exit_code == 1, result.output
    assert result.output.endswith("Error: invalid input\nApply? [y/N]: \nNothing changed.\n")
    assert config_path.read_bytes() == yaml_before
