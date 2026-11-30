"""Item patterns at runtime: idle re-expansion, adoption, fan-out, delete, git exclude."""

from __future__ import annotations

from pathlib import Path

import pytest

from beyond_local_file.config import Config
from beyond_local_file.daemon.catchup import run_catch_up
from beyond_local_file.daemon.live import LiveSync
from beyond_local_file.daemon.store import get_generation

_PATTERN = "module-*/docs/adr"
_EXISTING = "module-uc/docs/adr"
_NEW = "module-new/docs/adr"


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


def _live_sync(config_path: Path) -> LiveSync:
    """Catch-up mappings and return a live observer for the committed trees."""
    cfg = Config(config_path)
    cfg.load()
    projects = cfg.get_config_projects()
    baseline = run_catch_up(projects, config_path.parent, None)
    return LiveSync(projects, baseline)


def _pattern_workspace(tmp_path: Path) -> tuple[LiveSync, Path, Path, Path]:
    """One hub, targets A and B, pattern ``module-*/docs/adr``, one match already synced."""
    hub = tmp_path / "proj"
    target_a = tmp_path / "target-a"
    target_b = tmp_path / "target-b"
    for directory in (hub, target_a, target_b):
        directory.mkdir()
    _write(hub / _EXISTING / "0000.md", "base")
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f'proj:\n  - target: [{target_a}, {target_b}]\n    subpath:\n      - "{_PATTERN}"\n      - notes.md\n'
    )
    live = _live_sync(config_path)
    assert (target_a / _EXISTING / "0000.md").read_text() == "base"
    assert (target_b / _EXISTING / "0000.md").read_text() == "base"
    return live, hub.resolve(), target_a.resolve(), target_b.resolve()


def _rows_under(live: LiveSync, root: Path, item: str) -> list[str]:
    """Return baseline rows at or under *item* on *root*."""
    slot = live.baseline.get(str(root), {})
    return sorted(rel for rel in slot if rel == item or rel.startswith(f"{item}/"))


def test_hub_create_of_a_new_match_reaches_both_targets_in_one_tick(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A path the pattern now matches on the hub is scanned in the same tick and fanned out."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    _write(hub / _NEW / "0001.md", "decision")

    live.tick()

    assert (target_a / _NEW / "0001.md").read_text() == "decision"
    assert (target_b / _NEW / "0001.md").read_text() == "decision"
    assert get_generation(live.baseline, hub, f"{_NEW}/0001.md") == 1
    assert get_generation(live.baseline, target_a, f"{_NEW}/0001.md") == 1
    assert get_generation(live.baseline, target_b, f"{_NEW}/0001.md") == 1
    assert f"{_NEW}/0001.md" in live.baseline[str(target_b)]
    assert "live: items proj +1 -0" in capsys.readouterr().out


def test_target_create_of_a_new_match_is_adopted_by_the_hub_then_fanned_out(tmp_path: Path) -> None:
    """A new match first seen on target A is copied to the hub with parents, then to target B."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    _write(target_a / _NEW / "0001.md", "from-a")

    live.tick()

    assert (hub / _NEW / "0001.md").read_text() == "from-a"
    assert (target_b / _NEW / "0001.md").read_text() == "from-a"
    assert (target_a / _NEW / "0001.md").read_text() == "from-a"
    assert live.out_of_sync == ()
    assert get_generation(live.baseline, hub, f"{_NEW}/0001.md") == 1


def test_both_targets_creating_the_same_new_path_first_wins_and_loser_is_isolated(tmp_path: Path) -> None:
    """Two targets create one new match with different bytes: first apply wins, the other is stale-base."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    _write(target_a / _NEW / "0001.md", "from-a")
    _write(target_b / _NEW / "0001.md", "from-b")

    live.tick()

    assert (hub / _NEW / "0001.md").read_text() == "from-a"
    assert (target_b / _NEW / "0001.md").read_text() == "from-b"
    assert (target_b, f"{_NEW}/0001.md") in live.out_of_sync


def test_hub_delete_of_a_match_removes_it_from_targets_and_leaves_no_state(tmp_path: Path) -> None:
    """Deleting a pattern item on the hub deletes it on both targets, then its name is forgotten."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    item = hub / _EXISTING
    for child in sorted(item.rglob("*"), reverse=True):
        child.unlink() if child.is_file() else child.rmdir()
    item.rmdir()

    live.tick()

    assert not (target_a / _EXISTING).exists()
    assert not (target_b / _EXISTING).exists()
    for root in (hub, target_a, target_b):
        assert _rows_under(live, root, _EXISTING) == []

    _write(hub / _NEW / "0001.md", "later")
    live.tick()

    assert not (target_a / _EXISTING).exists()
    assert not (hub / _EXISTING).exists()
    assert (target_b / _NEW / "0001.md").read_text() == "later"
    assert live.out_of_sync == ()


def test_target_delete_of_a_match_propagates_to_hub_and_other_target(tmp_path: Path) -> None:
    """Deleting a pattern item on target A deletes it on the hub and target B."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    (target_a / _EXISTING / "0000.md").unlink()
    (target_a / _EXISTING).rmdir()

    live.tick()

    assert not (hub / _EXISTING).exists()
    assert not (target_b / _EXISTING).exists()
    for root in (hub, target_a, target_b):
        assert _rows_under(live, root, _EXISTING) == []


def test_item_deleted_everywhere_between_ticks_is_still_observed_and_its_rows_cleared(tmp_path: Path) -> None:
    """A match absent on every root stays watched while rows record it, so its deletes are applied."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    for root in (hub, target_a, target_b):
        (root / _EXISTING / "0000.md").unlink()
        (root / _EXISTING).rmdir()

    live.tick()

    for root in (hub, target_a, target_b):
        assert _rows_under(live, root, _EXISTING) == []
    assert live.out_of_sync == ()


def test_new_pattern_item_is_git_excluded_on_every_target_and_unexcluded_after_delete(tmp_path: Path) -> None:
    """A pattern item gets an exclude entry on both targets when first applied, and loses it on delete."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    exclude_a = _make_git_repo(target_a)
    exclude_b = _make_git_repo(target_b)
    _write(hub / _NEW / "0001.md", "decision")

    live.tick()

    assert _NEW in exclude_a.read_text().splitlines()
    assert _NEW in exclude_b.read_text().splitlines()

    (hub / _NEW / "0001.md").unlink()
    (hub / _NEW).rmdir()
    live.tick()

    assert not (target_a / _NEW).exists()
    assert _NEW not in exclude_a.read_text().splitlines()
    assert _NEW not in exclude_b.read_text().splitlines()
    assert "# preserved" in exclude_a.read_text()


def test_target_created_pattern_item_is_git_excluded_on_the_source_target_too(tmp_path: Path) -> None:
    """The target that created the item gets its entry as well as the other target."""
    live, _hub, target_a, target_b = _pattern_workspace(tmp_path)
    exclude_a = _make_git_repo(target_a)
    exclude_b = _make_git_repo(target_b)
    _write(target_a / _NEW / "0001.md", "from-a")

    live.tick()

    assert _NEW in exclude_a.read_text().splitlines()
    assert _NEW in exclude_b.read_text().splitlines()


def test_literal_item_in_a_pattern_mapping_gets_no_exclude_from_apply(tmp_path: Path) -> None:
    """A declared literal item keeps today's behavior: apply never writes its exclude entry."""
    live, hub, target_a, target_b = _pattern_workspace(tmp_path)
    exclude_a = _make_git_repo(target_a)
    exclude_b = _make_git_repo(target_b)
    _write(hub / "notes.md", "literal")

    live.tick()

    assert (target_a / "notes.md").read_text() == "literal"
    assert (target_b / "notes.md").read_text() == "literal"
    assert "notes.md" not in exclude_a.read_text().splitlines()
    assert "notes.md" not in exclude_b.read_text().splitlines()


def test_pattern_with_no_match_at_start_is_not_an_error_and_later_match_appears(tmp_path: Path) -> None:
    """A pattern that matches nothing at start is fine; a later match is projected."""
    hub = tmp_path / "proj"
    target_a = tmp_path / "target-a"
    hub.mkdir()
    target_a.mkdir()
    config_path = tmp_path / "config.yml"
    config_path.write_text(f'proj:\n  - target: {target_a}\n    subpath:\n      - "{_PATTERN}"\n')
    live = _live_sync(config_path)
    live.tick()
    _write(hub / _NEW / "0001.md", "late")

    live.tick()

    assert (target_a / _NEW / "0001.md").read_text() == "late"


def test_second_mapping_with_a_different_entry_does_not_receive_the_new_match(tmp_path: Path) -> None:
    """Two mappings of one hub: the pattern mapping's targets get the item, the other mapping's do not."""
    hub = tmp_path / "proj"
    target_a = tmp_path / "target-a"
    target_b = tmp_path / "target-b"
    target_c = tmp_path / "target-c"
    for directory in (hub, target_a, target_b, target_c):
        directory.mkdir()
    _write(hub / "other" / "x.md", "other")
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f'proj:\n  - target: [{target_a}, {target_b}]\n    subpath:\n      - "{_PATTERN}"\n'
        f"  - target: {target_c}\n    subpath:\n      - other\n"
    )
    live = _live_sync(config_path)
    _write(hub / _NEW / "0001.md", "decision")

    live.tick()

    assert (target_a / _NEW / "0001.md").read_text() == "decision"
    assert (target_b / _NEW / "0001.md").read_text() == "decision"
    assert not (target_c / "module-new").exists()
    assert (target_c / "other" / "x.md").read_text() == "other"


def test_install_item_of_a_pattern_match_fans_out_only_to_the_pattern_mappings_targets(tmp_path: Path) -> None:
    """A named install of a path the pattern matches reaches the mapping's other target, not another mapping's."""
    hub = tmp_path / "proj"
    target_a = tmp_path / "target-a"
    target_b = tmp_path / "target-b"
    target_c = tmp_path / "target-c"
    for directory in (hub, target_a, target_b, target_c):
        directory.mkdir()
    _write(hub / "other" / "x.md", "other")
    config_path = tmp_path / "config.yml"
    config_path.write_text(
        f'proj:\n  - target: [{target_a}, {target_b}]\n    subpath:\n      - "{_PATTERN}"\n'
        f"  - target: {target_c}\n    subpath:\n      - other\n"
    )
    live = _live_sync(config_path)
    _write(target_a / _NEW / "0001.md", "adopt")

    live.install_item(target_a.resolve(), _NEW)

    assert (hub / _NEW / "0001.md").read_text() == "adopt"
    assert (target_b / _NEW / "0001.md").read_text() == "adopt"
    assert not (target_c / "module-new").exists()
