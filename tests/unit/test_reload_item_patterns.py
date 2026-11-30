"""Reload and start classify item changes on items, not on raw entry strings (ADR 0040)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from beyond_local_file.config import Config
from beyond_local_file.daemon.catchup import run_catch_up
from beyond_local_file.daemon.ingest import (
    MappingChange,
    classify,
    format_removal_plan,
    prepare_ingest,
    prepare_reload,
)
from beyond_local_file.daemon.pattern_matches import pattern_matches_path, save_pattern_matches
from beyond_local_file.daemon.screen import removal_confirm_question
from beyond_local_file.daemon.store import load_baseline, load_snapshot, save_baseline, save_snapshot
from beyond_local_file.model.config import ConfigProject
from beyond_local_file.operations.result import ReloadResult, from_ipc, to_ipc

_PATTERN = "module-*/docs/adr"
_UC = "module-uc/docs/adr"
_DEVICE = "module-device/docs/adr"
_NET = "module-net/docs/adr"
_NOTES = "notes.md"
_PROJECT = "docs-hub"
_NARROWED = "module-u*/docs/adr"
_EMPTY = "nothing-*/docs"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _declare(tmp_path: Path, entries: list[str], targets: tuple[str, ...] = ("target",)) -> Path:
    """Write the one-mapping config for hub ``docs-hub`` and *targets* declaring *entries*."""
    declared = "".join(f'      - "{entry}"\n' for entry in entries)
    listed = ", ".join(str(tmp_path / name) for name in targets)
    config_path = tmp_path / "config.yml"
    config_path.write_text(f"{_PROJECT}:\n  - target: [{listed}]\n    subpath:\n{declared}")
    return config_path


def _projects(config_path: Path) -> dict[str, ConfigProject]:
    cfg = Config(config_path)
    cfg.load()
    return cfg.get_config_projects()


def _synced(tmp_path: Path, entries: list[str], items: tuple[str, ...] = (_UC, _DEVICE, _NET)) -> Path:
    """Hub and target hold *items* alike; the snapshot, baseline, and index are committed for *entries*."""
    for item in items:
        _write(tmp_path / _PROJECT / item / "0001.md", item)
        _write(tmp_path / "target" / item / "0001.md", item)
    _write(tmp_path / _PROJECT / _NOTES, "notes")
    _write(tmp_path / "target" / _NOTES, "notes")
    config_path = _declare(tmp_path, entries)
    projects = _projects(config_path)
    save_snapshot(config_path, projects)
    trees = run_catch_up(projects, config_path.parent, None)
    save_baseline(config_path, trees, projects)
    return config_path


def _snapshot_only(tmp_path: Path, entries: list[str]) -> Path:
    """Commit only the mapping snapshot for *entries*: no baseline and no pattern-matches index."""
    (tmp_path / _PROJECT).mkdir(exist_ok=True)
    (tmp_path / "target").mkdir(exist_ok=True)
    config_path = _declare(tmp_path, entries)
    save_snapshot(config_path, _projects(config_path))
    return config_path


def _edit(tmp_path: Path, entries: list[str]) -> None:
    """Rewrite the mapping file so it declares *entries*."""
    _declare(tmp_path, entries)


def _removals(config_path: Path) -> tuple[MappingChange, ...]:
    code, _file, _snapshot, diff = prepare_ingest(config_path, confirm=False)
    assert code == 0
    assert diff is not None
    return diff.removals


def _item_removes(removals: tuple[MappingChange, ...]) -> list[str]:
    return [change.item for change in removals if change.kind == "item-remove" and change.item is not None]


def _row(target: Path, item: str, label: str | None = None) -> str:
    suffix = "" if label is None else f" (pattern '{label}')"
    return f"  item-remove: {_PROJECT} -> {target.resolve()} : {item}{suffix}"


def test_two_literals_replaced_by_the_equivalent_pattern_change_no_item(tmp_path: Path) -> None:
    """The same items under a pattern are no item-add and no item-remove; disks stay as they are."""
    config_path = _synced(tmp_path, [_UC, _DEVICE], items=(_UC, _DEVICE))
    _edit(tmp_path, [_PATTERN])
    old = load_snapshot(config_path)
    assert old is not None

    diff = classify(old, _projects(config_path))
    result = prepare_reload(config_path, confirmed=False)

    assert (diff.removals, diff.additions) == ((), ())
    assert result == ReloadResult(0, (), None, (), ())
    assert [entry for mapping in load_snapshot(config_path)[_PROJECT].mappings for entry in mapping.subpaths] == [
        _PATTERN
    ]
    for item in (_UC, _DEVICE):
        assert (tmp_path / "target" / item / "0001.md").read_text() == item
        assert (tmp_path / _PROJECT / item / "0001.md").read_text() == item


def test_reordered_entries_change_no_item(tmp_path: Path) -> None:
    """A rewrite that only reorders entries is no item change."""
    config_path = _synced(tmp_path, [_UC, _DEVICE])
    _edit(tmp_path, [_DEVICE, _UC])
    old = load_snapshot(config_path)
    assert old is not None

    diff = classify(old, _projects(config_path))

    assert (diff.removals, diff.additions) == ((), ())


def test_narrowing_a_pattern_removes_only_the_items_it_no_longer_covers(tmp_path: Path) -> None:
    """Each uncovered item is one labelled item-remove; confirm drops the projection and keeps the hub copy."""
    config_path = _synced(tmp_path, [_PATTERN])
    _edit(tmp_path, [_NARROWED])

    removals = _removals(config_path)
    result = prepare_reload(config_path, confirmed=True)

    assert format_removal_plan(removals) == "\n".join(
        [
            "Mapping removals:",
            _row(tmp_path / "target", _DEVICE, _PATTERN),
            _row(tmp_path / "target", _NET, _PATTERN),
        ]
    )
    assert result.problem is None
    assert not (tmp_path / "target" / _DEVICE).exists()
    assert not (tmp_path / "target" / _NET).exists()
    assert (tmp_path / "target" / _UC / "0001.md").read_text() == _UC
    assert (tmp_path / _PROJECT / _DEVICE / "0001.md").read_text() == _DEVICE
    assert (tmp_path / _PROJECT / _NET / "0001.md").read_text() == _NET
    baseline = load_baseline(config_path) or {}
    rows = baseline.get(str((tmp_path / "target").resolve()), {})
    assert [rel for rel in rows if rel.endswith("0001.md")] == [f"{_UC}/0001.md"]


def test_removing_a_pattern_removes_every_item_it_yielded(tmp_path: Path) -> None:
    """Dropping the pattern lists all its items, each labelled with it."""
    config_path = _synced(tmp_path, [_NOTES, _PATTERN])
    _edit(tmp_path, [_NOTES])

    removals = _removals(config_path)

    assert format_removal_plan(removals) == "\n".join(
        [
            "Mapping removals:",
            _row(tmp_path / "target", _DEVICE, _PATTERN),
            _row(tmp_path / "target", _NET, _PATTERN),
            _row(tmp_path / "target", _UC, _PATTERN),
        ]
    )


def test_item_deleted_while_down_is_listed_from_the_pattern_matches_index(tmp_path: Path) -> None:
    """The index names an item neither disk nor the baseline shows any more."""
    config_path = _snapshot_only(tmp_path, [_PATTERN])
    for item in (_UC, _DEVICE):
        _write(tmp_path / _PROJECT / item / "0001.md", item)
        _write(tmp_path / "target" / item / "0001.md", item)
    save_pattern_matches(config_path, {_PROJECT: {_PATTERN: [_DEVICE, _NET, _UC]}})
    assert pattern_matches_path(config_path).exists()
    _edit(tmp_path, [_NARROWED])

    removals = _removals(config_path)

    assert _item_removes(removals) == [_DEVICE, _NET]
    assert {change.pattern for change in removals} == {_PATTERN}


def test_item_deleted_while_down_is_listed_from_a_baseline_row_when_the_index_lags(tmp_path: Path) -> None:
    """A present baseline row that matches the old pattern lists the item without any index."""
    config_path = _synced(tmp_path, [_PATTERN])
    pattern_matches_path(config_path).unlink()
    for side in (tmp_path / _PROJECT, tmp_path / "target"):
        shutil.rmtree(side / "module-net")
    _edit(tmp_path, [_NARROWED])

    removals = _removals(config_path)

    assert _item_removes(removals) == [_DEVICE, _NET]


def test_pattern_added_over_target_only_items_is_an_item_add_not_a_missing_hub_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A match found only on a target is adoptable, so it is neither rejected nor a warning."""
    config_path = _synced(tmp_path, [_NOTES], items=())
    capsys.readouterr()
    _write(tmp_path / "target" / _UC / "0001.md", "target only")
    _edit(tmp_path, [_NOTES, _PATTERN])
    old = load_snapshot(config_path)
    assert old is not None

    diff = classify(old, _projects(config_path))
    result = prepare_reload(config_path, confirmed=False)

    assert diff.additions == (MappingChange("item-add", _PROJECT, (tmp_path / "target").resolve(), _UC),)
    assert result == ReloadResult(0, (_PROJECT,), None, (), ())
    assert capsys.readouterr().out == ""


def test_pattern_with_no_match_is_accepted_and_warned_once(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Zero matches never fails the edit: one WARNING line, then the new mappings are committed."""
    config_path = _synced(tmp_path, [_NOTES], items=())
    capsys.readouterr()
    _edit(tmp_path, [_NOTES, _EMPTY])

    code, _file, _snapshot, diff = prepare_ingest(config_path, confirm=False)
    result = prepare_reload(config_path, confirmed=False)

    assert code == 0
    assert diff is not None
    assert result == ReloadResult(0, (), None, (), ())
    assert capsys.readouterr().out == f"WARNING: item pattern '{_EMPTY}' in {_PROJECT} matches no item\n"
    assert [entry for mapping in load_snapshot(config_path)[_PROJECT].mappings for entry in mapping.subpaths] == [
        _NOTES,
        _EMPTY,
    ]


def test_start_warns_for_each_pattern_that_matches_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Foreground ingest with no snapshot names every empty pattern and none that matches."""
    other = "gone-*/adr"
    (tmp_path / _PROJECT / "module-uc" / "docs" / "adr").mkdir(parents=True)
    (tmp_path / "target").mkdir()
    config_path = _declare(tmp_path, [_PATTERN, _EMPTY, other])

    code, _file, snapshot, diff = prepare_ingest(config_path, confirm=False)

    assert (code, snapshot, diff) == (0, None, None)
    assert capsys.readouterr().out == (
        f"WARNING: item pattern '{_EMPTY}' in {_PROJECT} matches no item\n"
        f"WARNING: item pattern '{other}' in {_PROJECT} matches no item\n"
    )


def test_start_prints_no_warning_when_every_pattern_matches(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A pattern with a match, on the hub or on a target, prints nothing."""
    config_path = _synced(tmp_path, [_PATTERN])
    capsys.readouterr()

    code, _file, _snapshot, diff = prepare_ingest(config_path, confirm=False)

    assert (code, diff) == (0, None)
    assert capsys.readouterr().out == ""


def test_new_literal_missing_on_the_hub_is_still_rejected(tmp_path: Path) -> None:
    """The missing-hub rejection stays for a literal entry, even one that a target holds."""
    config_path = _synced(tmp_path, [_NOTES], items=())
    _write(tmp_path / "target" / "only-target.md", "target")
    _edit(tmp_path, [_NOTES, "only-target.md"])

    result = prepare_reload(config_path, confirmed=False)

    assert result == ReloadResult(1, (), "missing_hub", (), (str(tmp_path / _PROJECT / "only-target.md"),))


def test_removing_a_target_deletes_the_pattern_items_only_it_holds(tmp_path: Path) -> None:
    """A target-remove covers a pattern item that exists on that target alone; the hub keeps its items."""
    for name in ("target", "solo"):
        (tmp_path / name).mkdir()
    _write(tmp_path / _PROJECT / _UC / "0001.md", "uc")
    _write(tmp_path / "solo" / _NET / "0001.md", "solo only")
    config_path = _declare(tmp_path, [_PATTERN], ("target", "solo"))
    save_snapshot(config_path, _projects(config_path))
    _declare(tmp_path, [_PATTERN])

    result = prepare_reload(config_path, confirmed=True)

    assert result.problem is None
    assert not (tmp_path / "solo" / _NET).exists()
    assert (tmp_path / _PROJECT / _UC / "0001.md").read_text() == "uc"


def test_narrowing_ignores_items_that_only_another_mapping_holds(tmp_path: Path) -> None:
    """A target is judged against the targets it shares a mapping with, not every target of the project."""
    for name in ("target", "elsewhere"):
        (tmp_path / name).mkdir()
    _write(tmp_path / _PROJECT / _UC / "0001.md", "uc")
    _write(tmp_path / "elsewhere" / _NET / "0001.md", "elsewhere only")
    config_path = tmp_path / "config.yml"

    def declare(first: str) -> None:
        config_path.write_text(
            f'{_PROJECT}:\n  - target: {tmp_path / "target"}\n    subpath:\n      - "{first}"\n'
            f"  - target: {tmp_path / 'elsewhere'}\n    subpath:\n      - {_NOTES}\n"
        )

    declare(_PATTERN)
    save_snapshot(config_path, _projects(config_path))
    declare(_NARROWED)

    assert _item_removes(_removals(config_path)) == []


def test_literal_plan_row_has_no_label(tmp_path: Path) -> None:
    """A literal item-remove prints exactly as before."""
    config_path = _synced(tmp_path, [_UC, _DEVICE])
    _edit(tmp_path, [_UC])

    removals = _removals(config_path)

    assert removals == (MappingChange("item-remove", _PROJECT, (tmp_path / "target").resolve(), _DEVICE),)
    assert format_removal_plan(removals) == f"Mapping removals:\n{_row(tmp_path / 'target', _DEVICE)}"


def test_plan_label_reaches_the_shell_screen_question_and_legacy_rows_still_render(tmp_path: Path) -> None:
    """The plan is text: the label rides in the row, and a change built without it renders as a literal row."""
    target = tmp_path / "target"
    labelled = MappingChange("item-remove", _PROJECT, target, _DEVICE, _PATTERN)
    legacy = MappingChange("item-remove", _PROJECT, target, _NOTES)

    plan = format_removal_plan((labelled, legacy))

    assert removal_confirm_question(plan).lines == (
        "Mapping removals:",
        f"  item-remove: {_PROJECT} -> {target} : {_DEVICE} (pattern '{_PATTERN}')",
        f"  item-remove: {_PROJECT} -> {target} : {_NOTES}",
        "Apply these mapping removals?",
    )
    assert legacy.pattern is None


def test_reload_result_payload_without_new_fields_still_parses() -> None:
    """The reload envelope is unchanged: a legacy payload round-trips."""
    result = ReloadResult(0, (_PROJECT,), None, (), ())
    payload = to_ipc(result)

    assert payload == {
        "affected": [_PROJECT],
        "exit_code": 0,
        "kind": "reload",
        "missing_hubs": [],
        "overlaps": [],
        "problem": None,
    }
    assert from_ipc(payload) == result
