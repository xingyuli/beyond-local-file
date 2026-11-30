"""``ItemSets``: per-mapping item names, stale mark, and watch-root refresh."""

from __future__ import annotations

from pathlib import Path

from beyond_local_file.daemon.item_sets import ItemSets
from beyond_local_file.daemon.pattern_matches import mapping_key
from beyond_local_file.model.config import ConfigProject, Mapping

_PATTERN = "module-*/docs/adr"


def _project(tmp_path: Path, *subpaths: str) -> dict[str, ConfigProject]:
    """One hub with one target and the given entries."""
    hub = tmp_path / "hub"
    target = tmp_path / "target"
    hub.mkdir(exist_ok=True)
    target.mkdir(exist_ok=True)
    mapping = Mapping(targets=[target], subpaths=list(subpaths))
    return {"p": ConfigProject(managed_project_name="p", managed_project_path=hub, mappings=[mapping])}


def test_literal_only_mappings_have_no_patterns_and_never_refresh(tmp_path: Path) -> None:
    """Without an item pattern nothing is re-expanded, even after the disks change."""
    projects = _project(tmp_path, "notes.md")
    (tmp_path / "hub" / "notes.md").write_text("x")
    sets = ItemSets()
    roots = sets.rebuild(projects, {}, {})

    (tmp_path / "hub" / "notes.md").unlink()

    assert not sets.has_patterns
    assert sets.refreshed({}, {}, roots) is None
    assert sets.pattern_mapping_names() == {}


def test_refreshed_returns_new_roots_only_when_the_item_set_changed(tmp_path: Path) -> None:
    """A new match yields fresh roots once; a second refresh sees no change."""
    projects = _project(tmp_path, _PATTERN)
    (tmp_path / "hub" / "module-a/docs/adr").mkdir(parents=True)
    sets = ItemSets()
    roots = sets.rebuild(projects, {}, {})
    assert sets.has_patterns
    assert sets.refreshed({}, {}, roots) is None

    (tmp_path / "hub" / "module-b/docs/adr").mkdir(parents=True)
    fresh = sets.refreshed({}, {}, roots)

    assert fresh is not None
    assert {name for watch in fresh for name in watch.item_names} == {"module-a/docs/adr", "module-b/docs/adr"}
    assert sets.refreshed({}, {}, fresh) is None


def test_refresh_suspended_blocks_refreshing_for_the_block_only(tmp_path: Path) -> None:
    """Inside the block nothing is re-expanded; afterwards the new item shows up."""
    projects = _project(tmp_path, _PATTERN)
    sets = ItemSets()
    roots = sets.rebuild(projects, {}, {})
    (tmp_path / "hub" / "module-a/docs/adr").mkdir(parents=True)

    with sets.refresh_suspended():
        assert sets.refreshed({}, {}, roots) is None

    assert sets.refreshed({}, {}, roots) is not None


def test_take_stale_reports_a_mark_once() -> None:
    """The stale mark is cleared by taking it."""
    sets = ItemSets()
    assert sets.take_stale() is False

    sets.mark_stale()

    assert sets.take_stale() is True
    assert sets.take_stale() is False


def test_pattern_mapping_names_are_keyed_by_mapping_and_skip_literal_mappings(tmp_path: Path) -> None:
    """Only a mapping that declares a pattern is reported, under its mapping key."""
    projects = _project(tmp_path, _PATTERN)
    (tmp_path / "hub" / "module-a/docs/adr").mkdir(parents=True)
    sets = ItemSets()
    sets.rebuild(projects, {}, {})

    key = mapping_key("p", tmp_path / "hub", 0)

    assert sets.pattern_mapping_names() == {key: ("module-a/docs/adr",)}


def test_pattern_target_roots_lists_targets_of_mappings_whose_pattern_yields_the_item(tmp_path: Path) -> None:
    """A matching item maps to the mapping's targets; a non-matching one to none."""
    projects = _project(tmp_path, _PATTERN)
    sets = ItemSets()
    sets.rebuild(projects, {}, {})

    assert sets.pattern_target_roots(tmp_path / "hub", "module-a/docs/adr") == [tmp_path / "target"]
    assert sets.pattern_target_roots(tmp_path / "hub", "other") == []
