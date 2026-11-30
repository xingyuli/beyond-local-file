"""Catch-up adopts a declared item that exists only on a target replica (ADR 0040)."""

from __future__ import annotations

import copy
import threading
from pathlib import Path

import pytest

from beyond_local_file.config import Config
from beyond_local_file.daemon.catchup import run_catch_up
from beyond_local_file.daemon.live import LiveSync
from beyond_local_file.daemon.store import BaselineTrees, get_generation, is_out_of_sync
from beyond_local_file.daemon.workers import build_worker_units
from beyond_local_file.held import list_held_copies
from beyond_local_file.model.config import ConfigProject

_LITERAL = "module-new/docs/adr"
_PATTERN = "module-*/docs/adr"
_ITEM = "module-new/docs/adr"
_EXISTING = "module-uc/docs/adr"
_SECOND_GEN = 2
_FILE = f"{_ITEM}/0001.md"
_ENTRIES = pytest.mark.parametrize("entry", [_LITERAL, _PATTERN], ids=["literal", "pattern"])


def _write(path: Path, text: str) -> None:
    """Write *text* to *path*, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _make_git_repo(directory: Path) -> Path:
    """Create a fake Git repository root and return its exclude file path."""
    exclude = directory / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True)
    exclude.write_text("# preserved\n")
    return exclude


def _workspace(tmp_path: Path, entry: str, *, targets: tuple[str, ...] = ("target-a", "target-b")) -> Path:
    """Create a hub and one directory per target name, write config.yml, return its path."""
    (tmp_path / "proj").mkdir()
    for name in targets:
        (tmp_path / name).mkdir()
    return _write_config(tmp_path, [entry], targets)


def _write_config(tmp_path: Path, entries: list[str], targets: tuple[str, ...]) -> Path:
    """Write a one-mapping config that lists *targets* in order and declares *entries*."""
    listed = ", ".join(str(tmp_path / name) for name in targets)
    declared = "".join(f'      - "{entry}"\n' for entry in entries)
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"proj:\n  - target: [{listed}]\n    subpath:\n{declared}")
    return config_path


def _entries_around_a_new_item(entry: str) -> tuple[list[str], list[str]]:
    """Return the declared entries before and after the new item can be observed.

    A literal item must be declared before the test creates it, so the second
    list adds it. A pattern already covers it.
    """
    if entry == _LITERAL:
        return [_EXISTING], [_EXISTING, _LITERAL]
    return [entry], [entry]


def _projects(config_path: Path) -> dict[str, ConfigProject]:
    cfg = Config(config_path)
    cfg.load()
    return cfg.get_config_projects()


def _worker_live(config_path: Path, trees: BaselineTrees) -> LiveSync:
    """Return the LiveSync a worker unit builds from the catch-up baseline."""
    units = build_worker_units(_projects(config_path), trees, config_path, threading.Event())
    return units["proj"].live


def test_fresh_catch_up_adopts_item_only_a_target_has_then_edits_apply(tmp_path: Path) -> None:
    """RED today: the target-only item is skipped, so a later edit on A is stale-base."""
    config_path = _workspace(tmp_path, _LITERAL)
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(target_a / _FILE, "from-a")

    trees = run_catch_up(_projects(config_path), tmp_path, None)

    assert (hub / _FILE).read_text() == "from-a"
    assert (target_b / _FILE).read_text() == "from-a"
    assert (target_a / _FILE).read_text() == "from-a"
    live = _worker_live(config_path, trees)
    before = copy.deepcopy(live.baseline)
    assert live.tick() is False
    assert live.baseline == before
    (target_a / _FILE).write_text("edited-on-a")

    live.tick()

    assert (hub / _FILE).read_text() == "edited-on-a"
    assert (target_b / _FILE).read_text() == "edited-on-a"
    assert live.out_of_sync == ()
    assert get_generation(live.baseline, hub.resolve(), _FILE) == _SECOND_GEN


def test_fresh_catch_up_adopts_item_yielded_by_a_pattern(tmp_path: Path) -> None:
    """A pattern-yielded item that only target A has is adopted, copied to the hub and B, and recorded."""
    config_path = _workspace(tmp_path, _PATTERN)
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(target_a / _FILE, "from-a")
    _write(target_a / _ITEM / "nested" / "0002.md", "deep")

    trees = run_catch_up(_projects(config_path), tmp_path, None)

    assert (hub / _FILE).read_text() == "from-a"
    assert (hub / _ITEM / "nested" / "0002.md").read_text() == "deep"
    assert (target_b / _FILE).read_text() == "from-a"
    assert (target_b / _ITEM / "nested" / "0002.md").read_text() == "deep"
    for root in (hub, target_a, target_b):
        assert f"{_ITEM}/nested/0002.md" in trees[str(root.resolve())]
        assert get_generation(trees, root.resolve(), _FILE) == 1
    live = _worker_live(config_path, trees)
    assert live.tick() is False
    (target_a / _FILE).write_text("edited-on-a")

    live.tick()

    assert (hub / _FILE).read_text() == "edited-on-a"
    assert (target_b / _FILE).read_text() == "edited-on-a"
    assert live.out_of_sync == ()


def test_fresh_catch_up_adopts_a_delete_applies_after_adoption(tmp_path: Path) -> None:
    """A delete on the adopting target after catch-up reaches the hub and the other target."""
    config_path = _workspace(tmp_path, _LITERAL)
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(target_a / _FILE, "from-a")
    live = _worker_live(config_path, run_catch_up(_projects(config_path), tmp_path, None))
    (target_a / _FILE).unlink()

    live.tick()

    assert not (hub / _FILE).exists()
    assert not (target_b / _FILE).exists()


def test_fresh_catch_up_with_two_targets_in_conflict_lets_the_smaller_target_path_win(tmp_path: Path) -> None:
    """Both targets have the file with different bytes: the target with the smaller path wins the hub.

    The mailbox applies changes ordered by (path, source path), so the order
    the targets are listed in the mapping does not matter. The other target
    keeps its bytes and is marked out-of-sync stale-base.
    """
    config_path = _workspace(tmp_path, _PATTERN, targets=("target-b", "target-a"))
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(target_a / _FILE, "from-a")
    _write(target_b / _FILE, "from-b")

    trees = run_catch_up(_projects(config_path), tmp_path, None)

    assert (hub / _FILE).read_text() == "from-a"
    assert (target_a / _FILE).read_text() == "from-a"
    assert (target_b / _FILE).read_text() == "from-b"
    assert list_held_copies(hub.resolve()) == ()
    loser = trees[str(target_b.resolve())][_FILE]
    assert is_out_of_sync(loser)
    assert loser["reason"] == "stale-base"
    assert not is_out_of_sync(trees[str(target_a.resolve())][_FILE])
    assert (target_b.resolve(), _FILE) in _worker_live(config_path, trees).out_of_sync


def test_fresh_catch_up_with_two_targets_holding_equal_bytes_isolates_nobody(tmp_path: Path) -> None:
    """Targets that already agree on the bytes are adopted with no out-of-sync mark."""
    config_path = _workspace(tmp_path, _PATTERN)
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(target_a / _FILE, "same")
    _write(target_b / _FILE, "same")

    trees = run_catch_up(_projects(config_path), tmp_path, None)

    assert (hub / _FILE).read_text() == "same"
    for root in (hub, target_a, target_b):
        assert not is_out_of_sync(trees[str(root.resolve())][_FILE])
    assert _worker_live(config_path, trees).out_of_sync == ()


@_ENTRIES
def test_fresh_catch_up_still_holds_target_bytes_that_collide_with_a_hub_item(tmp_path: Path, entry: str) -> None:
    """The hub is the truth for an item it has: target bytes are held create-overwrite, then overwritten."""
    config_path = _workspace(tmp_path, entry)
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(hub / _FILE, "hub")
    _write(target_a / _FILE, "target")

    trees = run_catch_up(_projects(config_path), tmp_path, None)

    assert (hub / _FILE).read_text() == "hub"
    assert (target_a / _FILE).read_text() == "hub"
    assert (target_b / _FILE).read_text() == "hub"
    copies = list_held_copies(hub.resolve())
    assert [copy_.reason for copy_ in copies] == ["create-overwrite"]
    assert (copies[0].slot / "content/0001.md").read_text() == "target"
    assert get_generation(trees, hub.resolve(), _FILE) == 0


@_ENTRIES
def test_update_catch_up_adopts_target_only_item_of_a_recorded_target(tmp_path: Path, entry: str) -> None:
    """With a baseline that has target A's rows, an item only A gained is adopted and fanned out."""
    before, after = _entries_around_a_new_item(entry)
    config_path = _workspace(tmp_path, entry)
    _write_config(tmp_path, before, ("target-a", "target-b"))
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(hub / _EXISTING / "0000.md", "base")
    baseline = run_catch_up(_projects(config_path), tmp_path, None)
    _write_config(tmp_path, after, ("target-a", "target-b"))
    _write(target_a / _FILE, "from-a")

    trees = run_catch_up(_projects(config_path), tmp_path, baseline)

    assert (hub / _FILE).read_text() == "from-a"
    assert (target_b / _FILE).read_text() == "from-a"
    assert get_generation(trees, hub.resolve(), _FILE) == 1
    assert not is_out_of_sync(trees[str(target_a.resolve())][_FILE])


@_ENTRIES
def test_update_catch_up_keeps_delete_overwrite_for_a_newly_added_target(tmp_path: Path, entry: str) -> None:
    """A new target (no baseline rows) with bytes for an item the hub lacks is held, then removed."""
    before, after = _entries_around_a_new_item(entry)
    config_path = _workspace(tmp_path, entry, targets=("target-a",))
    _write_config(tmp_path, before, ("target-a",))
    hub, target_a, target_c = (tmp_path / name for name in ("proj", "target-a", "target-c"))
    _write(hub / _EXISTING / "0000.md", "base")
    baseline = run_catch_up(_projects(config_path), tmp_path, None)
    _write(target_c / _FILE, "new-target-bytes")
    _write_config(tmp_path, after, ("target-a", "target-c"))

    trees = run_catch_up(_projects(config_path), tmp_path, baseline)

    assert not (hub / _ITEM).exists()
    assert not (target_c / _ITEM).exists()
    assert not (target_a / _ITEM).exists()
    copies = list_held_copies(hub.resolve())
    assert [(copy_.reason, copy_.path) for copy_ in copies] == [("delete-overwrite", _ITEM)]
    assert (copies[0].slot / "content/0001.md").read_text() == "new-target-bytes"
    assert not [rel for rel in trees[str(target_c.resolve())] if rel.startswith(_ITEM)]


@_ENTRIES
def test_catch_up_again_after_adoption_changes_nothing(tmp_path: Path, entry: str) -> None:
    """A second catch-up over the adopted baseline leaves disks and baseline as they were."""
    config_path = _workspace(tmp_path, entry)
    hub, target_a, target_b = (tmp_path / name for name in ("proj", "target-a", "target-b"))
    _write(target_a / _FILE, "from-a")
    projects = _projects(config_path)
    first = run_catch_up(projects, tmp_path, None)
    snapshot = copy.deepcopy(first)

    second = run_catch_up(projects, tmp_path, first)

    assert second == snapshot
    for root in (hub, target_a, target_b):
        assert (root / _FILE).read_text() == "from-a"
    assert list_held_copies(hub.resolve()) == ()


@_ENTRIES
def test_adopted_item_is_git_excluded_on_every_target(tmp_path: Path, entry: str) -> None:
    """The adopting target and the other target both get the item's exclude entry."""
    config_path = _workspace(tmp_path, entry)
    target_a, target_b = tmp_path / "target-a", tmp_path / "target-b"
    exclude_a = _make_git_repo(target_a)
    exclude_b = _make_git_repo(target_b)
    _write(target_a / _FILE, "from-a")

    run_catch_up(_projects(config_path), tmp_path, None)

    assert _ITEM in exclude_a.read_text().splitlines()
    assert _ITEM in exclude_b.read_text().splitlines()
    assert "# preserved" in exclude_a.read_text()


def test_fresh_catch_up_does_not_create_the_hub_when_it_is_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing managed project directory is still reported and skipped, nothing is adopted."""
    config_path = _workspace(tmp_path, _LITERAL)
    (tmp_path / "proj").rmdir()
    _write(tmp_path / "target-a" / _FILE, "from-a")

    run_catch_up(_projects(config_path), tmp_path, None)

    assert not (tmp_path / "proj").exists()
    assert not (tmp_path / "target-b" / "module-new").exists()
    assert "Project directory does not exist" in capsys.readouterr().out
