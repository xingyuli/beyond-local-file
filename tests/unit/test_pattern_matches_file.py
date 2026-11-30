"""``pattern-matches.yml``: the derived index of the items each item pattern last matched."""

from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

import pytest
import yaml

from beyond_local_file.config import Config
from beyond_local_file.configuration_set import ConfigurationSet
from beyond_local_file.daemon.catchup import run_catch_up
from beyond_local_file.daemon.live import LiveSync
from beyond_local_file.daemon.pattern_matches import PATTERN_MATCHES_NAME, load_pattern_matches, pattern_matches_path
from beyond_local_file.daemon.store import drop_removed_baseline_projects, load_baseline, path_state, save_baseline
from beyond_local_file.daemon.workers import WorkerUnit
from beyond_local_file.model.config import ConfigProject, Mapping
from tests.daemon_support import start_daemon, stop_daemon

_OLD_MTIME_NS = 1_000_000_000
_ADR = "module-*/docs/adr"
_DEVICE = "module-device/docs/adr"
_UC = "module-uc/docs/adr"


def _write(path: Path, text: str) -> None:
    """Write *text* to *path*, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _workspace(tmp_path: Path, patterns: tuple[str, ...] = (_ADR,), literals: tuple[str, ...] = ()) -> Path:
    """Write hub ``docs-hub`` with two ADR directories, one target, and the mapping file."""
    hub = tmp_path / "docs-hub"
    target = tmp_path / "target"
    target.mkdir(parents=True)
    _write(hub / _DEVICE / "0001.md", "device")
    _write(hub / _UC / "0001.md", "uc")
    _write(hub / "module-uc" / "GLOSSARY.md", "glossary")
    entries = "".join(f'      - "{entry}"\n' for entry in (*patterns, *literals))
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"docs-hub:\n  - target: {target}\n    subpath:\n{entries}")
    return config_path


def _projects(config_path: Path) -> dict[str, ConfigProject]:
    cfg = Config(config_path)
    cfg.load()
    return cfg.get_config_projects()


def _persist_after_catch_up(config_path: Path) -> dict[str, ConfigProject]:
    """Catch up the committed mappings and persist the baseline the way start does."""
    projects = _projects(config_path)
    trees = run_catch_up(projects, config_path.parent, None)
    save_baseline(config_path, trees, projects)
    return projects


def _matches_file(config_path: Path) -> Path:
    return ConfigurationSet(config_path).run_directory / "pattern-matches.yml"


def test_pattern_matches_path_sits_next_to_the_mapping_snapshot(tmp_path: Path) -> None:
    """The file lives in the set run directory under a fixed name."""
    config_path = tmp_path / "config.yml"

    assert PATTERN_MATCHES_NAME == "pattern-matches.yml"
    assert pattern_matches_path(config_path) == _matches_file(config_path)


def test_catch_up_persist_writes_the_items_each_pattern_matched(tmp_path: Path) -> None:
    """After catch-up and persist the file maps project to pattern to sorted item names."""
    config_path = _workspace(tmp_path)

    _persist_after_catch_up(config_path)

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {"docs-hub": {_ADR: [_DEVICE, _UC]}}


def test_a_pattern_with_a_leading_star_survives_a_yaml_round_trip(tmp_path: Path) -> None:
    """A quoted key such as ``*/GLOSSARY.md`` is read back as the declared pattern text."""
    config_path = _workspace(tmp_path, patterns=("*/GLOSSARY.md",))

    _persist_after_catch_up(config_path)

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {
        "docs-hub": {"*/GLOSSARY.md": ["module-uc/GLOSSARY.md"]}
    }
    assert load_pattern_matches(config_path) == {"docs-hub": {"*/GLOSSARY.md": ["module-uc/GLOSSARY.md"]}}


def test_a_pattern_without_matches_is_listed_with_an_empty_list(tmp_path: Path) -> None:
    """A declared pattern that matches nothing is present as ``[]``."""
    config_path = _workspace(tmp_path, patterns=(_ADR, "nothing-*/docs"))

    _persist_after_catch_up(config_path)

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {
        "docs-hub": {_ADR: [_DEVICE, _UC], "nothing-*/docs": []}
    }


def test_a_literal_only_config_never_creates_the_file(tmp_path: Path) -> None:
    """Without any item pattern no file is written and the literal items still persist."""
    config_path = _workspace(tmp_path, patterns=(), literals=(_UC,))

    _persist_after_catch_up(config_path)

    assert not _matches_file(config_path).exists()
    assert load_pattern_matches(config_path) == {}
    document = ConfigurationSet(config_path).run_directory / "baseline" / "docs-hub" / _UC / "files"
    assert document.is_file()


def _unit(config_path: Path, projects: dict[str, ConfigProject]) -> WorkerUnit:
    """Return a worker unit over a live observer seeded from the persisted catch-up baseline."""
    trees = load_baseline(config_path)
    assert trees is not None
    return WorkerUnit("docs-hub", LiveSync(projects, trees), config_path, threading.Event(), 0.0)


def test_a_new_matching_directory_is_listed_after_the_idle_persist(tmp_path: Path) -> None:
    """A directory the pattern starts to match joins the list in the persist that follows its tick."""
    config_path = _workspace(tmp_path)
    unit = _unit(config_path, _persist_after_catch_up(config_path))

    _write(tmp_path / "docs-hub" / "module-new" / "docs" / "adr" / "0001.md", "new")
    unit._idle()

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {
        "docs-hub": {_ADR: [_DEVICE, "module-new/docs/adr", _UC]}
    }


def test_a_deleted_and_applied_item_leaves_the_list(tmp_path: Path) -> None:
    """After a hub delete is applied, the next persist no longer lists that item."""
    config_path = _workspace(tmp_path)
    unit = _unit(config_path, _persist_after_catch_up(config_path))

    shutil.rmtree(tmp_path / "docs-hub" / _UC)
    unit._idle()

    assert not (tmp_path / "target" / _UC).exists()
    assert yaml.safe_load(_matches_file(config_path).read_text()) == {"docs-hub": {_ADR: [_DEVICE]}}


def test_persist_with_observer_names_does_not_expand_patterns_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Handing the observer's names to the persist step skips the disk expansion."""
    config_path = _workspace(tmp_path)
    projects = _persist_after_catch_up(config_path)
    live = LiveSync(projects, load_baseline(config_path) or {})

    def forbidden(*_args: object, **_kwargs: object) -> list[str]:
        raise AssertionError("pattern expanded on disk during persist")

    monkeypatch.setattr("beyond_local_file.daemon.pattern_matches.item_names", forbidden)
    _matches_file(config_path).unlink()
    save_baseline(config_path, live.baseline, projects, mapping_names=live.mapping_item_names())

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {"docs-hub": {_ADR: [_DEVICE, _UC]}}


def _project(hub: Path, targets: list[Path], subpaths: list[str] | None, name: str = "docs-hub") -> ConfigProject:
    return ConfigProject(
        managed_project_name=name,
        managed_project_path=hub,
        mappings=[Mapping(targets=targets, subpaths=subpaths)],
    )


def test_the_same_pattern_in_two_mappings_has_its_items_unioned(tmp_path: Path) -> None:
    """Two mappings with different targets each match different items; the file lists both."""
    hub = tmp_path / "docs-hub"
    target_a = tmp_path / "target-a"
    target_b = tmp_path / "target-b"
    _write(hub / _UC / "0001.md", "uc")
    _write(target_b / "module-only-b" / "docs" / "adr" / "0001.md", "b")
    target_a.mkdir()
    config_path = tmp_path / "config.yml"
    project = ConfigProject(
        managed_project_name="docs-hub",
        managed_project_path=hub,
        mappings=[
            Mapping(targets=[target_a], subpaths=[_ADR]),
            Mapping(targets=[target_b], subpaths=[_ADR]),
        ],
    )

    save_baseline(config_path, {}, {"docs-hub": project})

    assert load_pattern_matches(config_path) == {"docs-hub": {_ADR: ["module-only-b/docs/adr", _UC]}}


def test_a_baseline_row_below_the_item_keeps_the_item_listed(tmp_path: Path) -> None:
    """An item recorded in the baseline is listed even when no disk shows it any more."""
    hub = tmp_path / "docs-hub"
    target = tmp_path / "target"
    hub.mkdir()
    target.mkdir()
    config_path = tmp_path / "config.yml"
    trees = {str(hub): {f"{_UC}/0001.md": path_state(True, "h1", 1)}}

    save_baseline(config_path, trees, {"docs-hub": _project(hub, [target], [_ADR])})

    assert load_pattern_matches(config_path) == {"docs-hub": {_ADR: [_UC]}}


def test_persisting_one_project_keeps_the_entries_of_another(tmp_path: Path) -> None:
    """A persist for project beta leaves the last entries of project alpha in place."""
    alpha = tmp_path / "alpha"
    beta = tmp_path / "beta"
    target = tmp_path / "target"
    _write(alpha / _UC / "0001.md", "a")
    _write(beta / _DEVICE / "0001.md", "b")
    target.mkdir()
    config_path = tmp_path / "config.yml"
    alpha_project = _project(alpha, [target], [_ADR], name="alpha")
    beta_project = _project(beta, [target], [_ADR], name="beta")
    save_baseline(config_path, {}, {"alpha": alpha_project, "beta": beta_project})

    shutil.rmtree(beta / _DEVICE)
    save_baseline(config_path, {}, {"beta": beta_project})

    assert load_pattern_matches(config_path) == {"alpha": {_ADR: [_UC]}, "beta": {_ADR: []}}


def test_a_corrupt_file_loads_as_empty_and_is_rewritten_by_the_next_persist(tmp_path: Path) -> None:
    """Unreadable yaml never raises; the persist that follows replaces it with derived content."""
    config_path = _workspace(tmp_path)
    _write(_matches_file(config_path), "::: not yaml\n  - [")

    assert load_pattern_matches(config_path) == {}
    _persist_after_catch_up(config_path)

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {"docs-hub": {_ADR: [_DEVICE, _UC]}}


def test_a_wrong_shape_file_loads_as_empty_and_is_rewritten(tmp_path: Path) -> None:
    """A yaml list, or a mapping of the wrong depth, is not an index."""
    config_path = _workspace(tmp_path)
    for text in ("- docs-hub\n", "docs-hub: [a]\n", "docs-hub:\n  pat: {x: y}\n", "docs-hub:\n  pat: [1]\n", ""):
        _write(_matches_file(config_path), text)
        assert load_pattern_matches(config_path) == {}

    _persist_after_catch_up(config_path)

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {"docs-hub": {_ADR: [_DEVICE, _UC]}}


def test_a_corrupt_file_of_a_literal_only_config_is_removed(tmp_path: Path) -> None:
    """With nothing to derive, a bad file is deleted rather than left behind."""
    config_path = _workspace(tmp_path, patterns=(), literals=(_UC,))
    _write(_matches_file(config_path), "::: not yaml\n  - [")
    load_pattern_matches(config_path)

    _persist_after_catch_up(config_path)

    assert not _matches_file(config_path).exists()


def test_a_stale_file_that_disagrees_with_the_disks_is_rewritten(tmp_path: Path) -> None:
    """Disks win: a listed item that is gone and a missing item are both corrected."""
    config_path = _workspace(tmp_path)
    _write(
        _matches_file(config_path),
        yaml.safe_dump({"docs-hub": {_ADR: ["module-gone/docs/adr"]}, "other": {"x-*/y": ["x-1/y"]}}),
    )
    load_pattern_matches(config_path)

    _persist_after_catch_up(config_path)

    assert yaml.safe_load(_matches_file(config_path).read_text()) == {
        "docs-hub": {_ADR: [_DEVICE, _UC]},
        "other": {"x-*/y": ["x-1/y"]},
    }


def test_the_write_leaves_no_temporary_file_behind(tmp_path: Path) -> None:
    """Only the final file remains in the run directory after a write."""
    config_path = _workspace(tmp_path)

    _persist_after_catch_up(config_path)

    leftovers = [path.name for path in _matches_file(config_path).parent.iterdir() if "pattern-matches" in path.name]
    assert leftovers == ["pattern-matches.yml"]


def test_unchanged_content_is_not_rewritten(tmp_path: Path) -> None:
    """A second persist with the same derived content leaves the file untouched."""
    config_path = _workspace(tmp_path)
    projects = _persist_after_catch_up(config_path)
    path = _matches_file(config_path)
    os.utime(path, ns=(_OLD_MTIME_NS, _OLD_MTIME_NS))

    save_baseline(config_path, load_baseline(config_path) or {}, projects)

    assert path.stat().st_mtime_ns == _OLD_MTIME_NS


def test_pattern_item_documents_use_the_layout_of_the_same_item_declared_literally(tmp_path: Path) -> None:
    """A pattern changes how an item is found, not where its baseline documents go."""
    pattern_config = _workspace(tmp_path / "p")
    literal_config = _workspace(tmp_path / "l", patterns=(), literals=(_DEVICE, _UC))

    _persist_after_catch_up(pattern_config)
    _persist_after_catch_up(literal_config)

    def documents(config_path: Path) -> list[str]:
        root = ConfigurationSet(config_path).run_directory / "baseline"
        return sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())

    assert documents(pattern_config) == [f"docs-hub/{_DEVICE}/files", f"docs-hub/{_UC}/files"]
    assert documents(literal_config) == documents(pattern_config)


def test_documents_of_a_deleted_pattern_item_are_cleaned(tmp_path: Path) -> None:
    """Once an item's rows are gone, its baseline documents are deleted on the next scoped persist."""
    config_path = _workspace(tmp_path)
    projects = _persist_after_catch_up(config_path)
    live = LiveSync(projects, load_baseline(config_path) or {})
    names = live.mapping_item_names()
    document = ConfigurationSet(config_path).run_directory / "baseline" / "docs-hub" / _UC / "files"
    assert document.is_file()

    trees = load_baseline(config_path) or {}
    for slot in trees.values():
        for rel in [rel for rel in slot if rel.startswith("module-uc/")]:
            del slot[rel]
    shutil.rmtree(tmp_path / "docs-hub" / _UC)
    save_baseline(config_path, trees, projects, changed_rels=[_UC], mapping_names=names)

    assert not document.exists()
    assert (document.parent.parent.parent.parent / "module-device" / "docs" / "adr" / "files").is_file()


def test_removing_the_pattern_from_the_mappings_deletes_the_file(tmp_path: Path) -> None:
    """The persist after a reload without the pattern removes the index."""
    config_path = _workspace(tmp_path)
    _persist_after_catch_up(config_path)
    assert _matches_file(config_path).exists()
    literal_projects = _projects(_workspace(tmp_path / "again", patterns=(), literals=(_UC,)))

    save_baseline(config_path, load_baseline(config_path) or {}, literal_projects)

    assert not _matches_file(config_path).exists()


def test_removing_one_pattern_drops_only_its_entry(tmp_path: Path) -> None:
    """A project that keeps one pattern loses the entry of the pattern it dropped."""
    config_path = _workspace(tmp_path, patterns=(_ADR, "*/GLOSSARY.md"))
    _persist_after_catch_up(config_path)
    narrowed = _projects(_workspace(tmp_path / "again", patterns=(_ADR,)))

    save_baseline(config_path, load_baseline(config_path) or {}, narrowed)

    assert load_pattern_matches(config_path) == {"docs-hub": {_ADR: [_DEVICE, _UC]}}


def test_dropping_a_project_from_the_set_removes_its_entries(tmp_path: Path) -> None:
    """A project that no longer has mappings leaves the index with its baseline documents."""
    config_path = _workspace(tmp_path)
    _persist_after_catch_up(config_path)

    drop_removed_baseline_projects(config_path, keep=set())

    assert not _matches_file(config_path).exists()


def test_daemon_start_rewrites_a_corrupt_file_from_the_disks(isolated_home: dict[str, str], tmp_path: Path) -> None:
    """A bad file never blocks start; once catch-up is done the file holds the derived content."""
    config_path = _workspace(tmp_path)
    _write(_matches_file(config_path), "::: not yaml\n  - [")
    start_daemon(config_path, isolated_home)
    try:
        assert yaml.safe_load(_matches_file(config_path).read_text()) == {"docs-hub": {_ADR: [_DEVICE, _UC]}}
    finally:
        stop_daemon(config_path, isolated_home)


def test_daemon_start_corrects_a_stale_file(isolated_home: dict[str, str], tmp_path: Path) -> None:
    """A file that lists an item no disk has is corrected at start."""
    config_path = _workspace(tmp_path)
    _write(_matches_file(config_path), yaml.safe_dump({"docs-hub": {_ADR: ["module-gone/docs/adr"]}}))
    start_daemon(config_path, isolated_home)
    try:
        assert yaml.safe_load(_matches_file(config_path).read_text()) == {"docs-hub": {_ADR: [_DEVICE, _UC]}}
    finally:
        stop_daemon(config_path, isolated_home)


def test_daemon_start_creates_no_file_for_a_literal_only_config(isolated_home: dict[str, str], tmp_path: Path) -> None:
    """Literal-only mappings leave the run directory without a pattern-matches file."""
    config_path = _workspace(tmp_path, patterns=(), literals=(_UC,))
    start_daemon(config_path, isolated_home)
    try:
        assert not _matches_file(config_path).exists()
    finally:
        stop_daemon(config_path, isolated_home)


def test_the_idle_persist_takes_item_names_from_the_observer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker's persist after a tick never expands the patterns on disk a second time."""
    config_path = _workspace(tmp_path)
    unit = _unit(config_path, _persist_after_catch_up(config_path))

    def forbidden(*_args: object, **_kwargs: object) -> list[str]:
        raise AssertionError("pattern expanded on disk during persist")

    monkeypatch.setattr("beyond_local_file.daemon.pattern_matches.item_names", forbidden)
    _write(tmp_path / "docs-hub" / "module-new" / "docs" / "adr" / "0001.md", "new")
    unit._idle()

    assert load_pattern_matches(config_path) == {"docs-hub": {_ADR: [_DEVICE, "module-new/docs/adr", _UC]}}
