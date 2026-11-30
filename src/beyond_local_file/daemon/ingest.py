"""Classify external mapping edits against the mapping snapshot."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import click

from beyond_local_file.configuration_set import ConfigurationSet
from beyond_local_file.contribution import echo_item_path_overlaps, find_item_path_overlaps
from beyond_local_file.discovery import item_names, rel_in_items
from beyond_local_file.item_expansion import expand_pattern
from beyond_local_file.item_pattern import is_item_pattern, item_of, patterns_in
from beyond_local_file.item_pattern import matches as pattern_matches
from beyond_local_file.model.config import ConfigProject
from beyond_local_file.operations.result import ReloadResult

from .catchup import run_catch_up
from .live import LiveSync
from .pattern_matches import PatternMatches, load_pattern_matches
from .store import (
    BaselineTrees,
    drop_removed_baseline_projects,
    is_present,
    load_baseline,
    load_snapshot,
    mappings_equal,
    save_baseline,
    save_snapshot,
)

type Subpaths = frozenset[str] | None


@dataclass(frozen=True)
class MappingChange:
    """One classified mapping change from a snapshot-vs-file diff."""

    kind: str
    project: str
    target: Path | None = None
    item: str | None = None
    pattern: str | None = None


@dataclass(frozen=True)
class MappingDiff:
    """Removals (coarse-to-fine, inner diffs subsumed) and automatic adds."""

    removals: tuple[MappingChange, ...]
    additions: tuple[MappingChange, ...]


@dataclass(frozen=True)
class RecordedItems:
    """Pattern-yielded items the daemon recorded, beyond what the disks show now.

    Both sources are hints that name an item deleted while the daemon was down:
    the pattern-matches index, and present baseline rows that match a pattern.

    Attributes:
        pattern_matches: Managed project name to pattern text to the item names
            the pattern last matched. Empty when no index was loaded.
        baseline: Baseline trees keyed by replica root, or ``None`` when none
            was loaded.
    """

    pattern_matches: PatternMatches = field(default_factory=dict)
    baseline: BaselineTrees | None = None

    def items(self, managed: str, entries: Subpaths, target: Path) -> frozenset[str]:
        """Return the items the item patterns in *entries* were recorded to yield.

        Args:
            managed: Managed project name.
            entries: Declared entries of the mapping on *target*, or None for sync-all.
            target: Target directory whose baseline rows are consulted.

        Returns:
            Recorded item names; empty when *entries* declares no item pattern.
        """
        found: set[str] = set()
        rows = self._present_rows(target)
        for pattern in sorted(patterns_in(entries or ())):
            found.update(self.pattern_matches.get(managed, {}).get(pattern, ()))
            found.update(name for rel in rows if (name := item_of(pattern, rel)) is not None)
        return frozenset(found)

    def _present_rows(self, target: Path) -> list[str]:
        trees = (self.baseline or {}).get(str(target), {})
        return [rel for rel, state in trees.items() if is_present(state)]


@dataclass(frozen=True)
class _ProjectIndex:
    managed: str
    hub: Path
    targets: dict[Path, Subpaths]
    peers: dict[Path, tuple[Path, ...]]


@dataclass(frozen=True)
class _Scope:
    """Where one target's items are expanded: its hub and the targets that share a mapping with it."""

    managed: str
    hub: Path
    target: Path
    replicas: tuple[Path, ...]


def stdin_is_tty() -> bool:
    """Return whether stdin can confirm mapping removals.

    Returns:
        True when stdin is a terminal.
    """
    try:
        return sys.stdin.isatty()
    except ValueError:
        return False


def classify(
    old: dict[str, ConfigProject],
    new: dict[str, ConfigProject],
    recorded: RecordedItems | None = None,
) -> MappingDiff:
    """Diff committed mappings against the config file.

    Removals are ordered project-remove, target-remove, item-remove, with
    inner diffs dropped when a coarser removal already implies them. Adds
    are ordered project-add, target-add, item-add the same way.

    Item changes are the difference between item sets, not between entry
    strings. The old items are the old entries expanded against the disks,
    plus the *recorded* items of the old item patterns. The new items are the
    new entries expanded against the disks, plus every old item a new entry
    still covers. An item-remove that an old item pattern yielded names it.

    Args:
        old: Mapping snapshot.
        new: Config file projects.
        recorded: Items the daemon recorded for the old item patterns, so an
            item deleted while the daemon was down is still listed.

    Returns:
        Classified removals and additions.
    """
    recorded = recorded or RecordedItems()
    old_index = _index_projects(old)
    new_index = _index_projects(new)
    removals: list[MappingChange] = []
    additions: list[MappingChange] = []

    for name in sorted(set(old_index) - set(new_index)):
        removals.append(MappingChange("project-remove", name))
    for name in sorted(set(new_index) - set(old_index)):
        additions.append(MappingChange("project-add", name))

    for name in sorted(set(old_index) & set(new_index)):
        old_targets = old_index[name].targets
        new_targets = new_index[name].targets
        for target in sorted(set(old_targets) - set(new_targets), key=str):
            removals.append(MappingChange("target-remove", name, target))
        for target in sorted(set(new_targets) - set(old_targets), key=str):
            additions.append(MappingChange("target-add", name, target))
        for target in sorted(set(old_targets) & set(new_targets), key=str):
            old_entries, new_entries = old_targets[target], new_targets[target]
            old_scope = _scope(old_index[name], target)
            for item in _item_removes(old_entries, new_entries, old_scope, recorded):
                removals.append(MappingChange("item-remove", name, target, item, _supplying_entry(old_entries, item)))
            for item in _item_adds(old_entries, new_entries, _scope(new_index[name], target), recorded):
                additions.append(MappingChange("item-add", name, target, item))

    return MappingDiff(tuple(removals), tuple(additions))


def format_removal_plan(removals: tuple[MappingChange, ...]) -> str:
    """Render removals as one coarse-to-fine plan.

    Args:
        removals: Classified removals already in classifier order.

    Returns:
        Multi-line plan text.
    """
    lines = ["Mapping removals:"]
    for change in removals:
        if change.kind == "project-remove":
            lines.append(f"  project-remove: {change.project}")
        elif change.kind == "target-remove":
            lines.append(f"  target-remove: {change.project} -> {change.target}")
        elif change.kind == "item-remove":
            label = "" if change.pattern is None else f" (pattern '{change.pattern}')"
            lines.append(f"  item-remove: {change.project} -> {change.target} : {change.item}{label}")
    return "\n".join(lines)


def prepare_ingest(
    config_path: Path,
    *,
    confirm: bool = True,
) -> tuple[int, dict[str, ConfigProject] | None, dict[str, ConfigProject] | None, MappingDiff | None]:
    """Classify the config file against the snapshot and confirm removals.

    Args:
        config_path: Path to the loaded config file.
        confirm: When True, print the plan and require yes on a TTY. When False,
            return the diff so the shell screen can ask.

    Returns:
        Exit code, file projects, snapshot projects, and the diff when ingest
        should commit. A ``None`` diff means there is nothing to apply.
    """
    file_projects, snapshot_projects = _load_file_and_snapshot(config_path)
    if echo_item_path_overlaps(file_projects):
        return 1, None, None, None
    echo_empty_item_patterns(file_projects)
    if snapshot_projects is None or mappings_equal(file_projects, snapshot_projects):
        return 0, file_projects, snapshot_projects, None
    diff = classify(snapshot_projects, file_projects, load_recorded_items(config_path, snapshot_projects))
    missing = missing_hub_item_adds(file_projects, diff)
    if missing:
        for path in missing:
            click.echo(f"Error: hub file does not exist: {path}")
        return 1, None, None, None
    if diff.removals and confirm:
        click.echo(format_removal_plan(diff.removals))
        if not confirm_removals():
            click.echo("Mapping changes were not applied")
            return 1, None, None, None
    return 0, file_projects, snapshot_projects, diff


def ingest_before_start(config_path: Path) -> int:
    """Classify a differing config file in the start foreground.

    Matching snapshot (or first start) is a no-op. Removals print one plan
    and require yes; decline or a non-TTY leaves the snapshot unchanged.

    Args:
        config_path: Path to the loaded config file.

    Returns:
        0 when start may background, 1 when ingest aborted.
    """
    code, file_projects, snapshot_projects, diff = prepare_ingest(config_path)
    if code != 0:
        return code
    return commit_ingest(config_path, file_projects, snapshot_projects, diff)


def commit_ingest(
    config_path: Path,
    file_projects: dict[str, ConfigProject] | None,
    snapshot_projects: dict[str, ConfigProject] | None,
    diff: MappingDiff | None,
) -> int:
    """Apply a classified start ingest after confirmation.

    Args:
        config_path: Path to the loaded config file.
        file_projects: Config file projects.
        snapshot_projects: Mapping snapshot.
        diff: Classified diff, or None when there is nothing to apply.

    Returns:
        0 after the snapshot is saved, or when there is nothing to apply.
    """
    if diff is None or file_projects is None or snapshot_projects is None:
        return 0
    apply_removals(snapshot_projects, diff.removals)
    save_snapshot(config_path, file_projects)
    _persist_pruned_baseline(config_path, snapshot_projects, diff.removals)
    return 0


def affected_unit_names(
    old: dict[str, ConfigProject],
    new: dict[str, ConfigProject],
    diff: MappingDiff,
) -> frozenset[str]:
    """Return managed-project names whose mappings changed.

    Args:
        old: Mapping snapshot.
        new: Config file projects.
        diff: Classified additions and removals.

    Returns:
        Worker-unit names that need catch-up, start, or stop.
    """
    names: set[str] = set()
    lookup = {**old, **new}
    for change in (*diff.removals, *diff.additions):
        project = lookup.get(change.project)
        names.add(project.managed_project_name if project is not None else change.project)
    return frozenset(names)


def prepare_reload(config_path: Path, *, confirmed: bool) -> ReloadResult:
    """Validate and persist a reload snapshot without catch-up.

    Args:
        config_path: Path to the loaded config file.
        confirmed: True when the shell already confirmed removals.

    Returns:
        Reload outcome, including worker-unit names whose mappings changed.
    """
    file_projects, snapshot_projects = _load_file_and_snapshot(config_path)
    if snapshot_projects is None:
        return ReloadResult(1, (), "snapshot_missing", (), ())
    overlaps = tuple(find_item_path_overlaps(file_projects))
    if overlaps:
        return ReloadResult(1, (), "overlap", overlaps, ())
    if mappings_equal(file_projects, snapshot_projects):
        return ReloadResult(0, (), None, (), ())
    diff = classify(snapshot_projects, file_projects, load_recorded_items(config_path, snapshot_projects))
    missing = missing_hub_item_adds(file_projects, diff)
    if missing:
        return ReloadResult(1, (), "missing_hub", (), tuple(path.as_posix() for path in missing))
    if diff.removals and not confirmed:
        return ReloadResult(1, (), "unconfirmed", (), ())
    affected = tuple(sorted(affected_unit_names(snapshot_projects, file_projects, diff)))
    apply_removals(snapshot_projects, diff.removals)
    save_snapshot(config_path, file_projects)
    if diff.removals:
        _persist_pruned_baseline(config_path, snapshot_projects, diff.removals)
    keep = {project.managed_project_name for project in file_projects.values()}
    drop_removed_baseline_projects(config_path, keep)
    return ReloadResult(0, affected, None, (), ())


def commit_reload(config_path: Path, *, confirmed: bool) -> ReloadResult:
    """Apply the config file as the new snapshot inside the running daemon.

    Args:
        config_path: Path to the loaded config file.
        confirmed: True when the shell already confirmed removals.

    Returns:
        Reload outcome after commit and catch-up, or the prepare problem.
    """
    result = prepare_reload(config_path, confirmed=confirmed)
    if result.problem is not None or not result.affected:
        return result
    file_projects = ConfigurationSet(config_path).projects()
    subset = {key: project for key, project in file_projects.items() if project.managed_project_name in result.affected}
    if subset:
        trees = run_catch_up(subset, ConfigurationSet(config_path).run_directory, load_baseline(config_path))
        save_baseline(config_path, trees, subset)
    return result


def missing_hub_item_adds(new: dict[str, ConfigProject], diff: MappingDiff) -> list[Path]:
    """Return hub paths for item-adds that do not exist on disk.

    Only a literal entry must exist on the hub. An item a pattern yields may
    exist on a target alone, because catch-up adopts it.

    Args:
        new: Config file projects.
        diff: Classified mapping changes.

    Returns:
        Missing hub paths in classifier order.
    """
    index = _index_projects(new)
    missing: list[Path] = []
    for change in diff.additions:
        if change.kind != "item-add" or change.item is None or change.target is None:
            continue
        entries = index[change.project].targets[change.target]
        if entries is not None and change.item not in entries:
            continue
        path = index[change.project].hub / change.item
        if not path.exists() and not path.is_symlink():
            missing.append(path)
    return missing


def prune_removed_replicas(
    baseline: BaselineTrees | None,
    old: dict[str, ConfigProject],
    removals: tuple[MappingChange, ...],
) -> BaselineTrees | None:
    """Drop baseline trees for replicas removed from mappings.

    Args:
        baseline: Current baseline, or None.
        old: Mapping snapshot before the commit.
        removals: Classified removals.

    Returns:
        Baseline without removed replica roots, or None when *baseline* is None.
    """
    if baseline is None:
        return None
    index = _index_projects(old)
    drop: set[str] = set()
    for change in removals:
        if change.kind == "project-remove":
            drop.update(str(target) for target in index[change.project].targets)
        elif change.kind == "target-remove" and change.target is not None:
            drop.add(str(change.target))
    kept = {root: dict(tree) for root, tree in baseline.items() if root not in drop}
    for change in removals:
        if change.kind != "item-remove" or change.target is None or change.item is None:
            continue
        slot = kept.get(str(change.target))
        if slot is None:
            continue
        for rel in [path for path in slot if rel_in_items(path, [change.item])]:
            del slot[rel]
    return kept


def apply_removals(old: dict[str, ConfigProject], removals: tuple[MappingChange, ...]) -> None:
    """Delete target copies for confirmed removals. Hub content is kept.

    Yaml is already committed; only the LiveSync disk job runs. Git exclude
    is stripped on retracted replicas.

    Args:
        old: Mapping snapshot before the commit.
        removals: Classified removals to apply.
    """
    if not removals:
        return
    live = LiveSync(old, {}, last_seen_from_baseline=True)
    index = _index_projects(old)
    for change in removals:
        project = index[change.project]
        if change.kind == "project-remove":
            for target, subpaths in project.targets.items():
                for name in _projected_item_names(project.hub, subpaths, project.peers[target]):
                    live.drop_replica(target, name)
        elif change.kind == "target-remove" and change.target is not None:
            target = change.target
            for name in _projected_item_names(project.hub, project.targets[target], project.peers[target]):
                live.drop_replica(target, name)
        elif change.kind == "item-remove" and change.target is not None and change.item is not None:
            live.drop_replica(change.target, change.item)


def confirm_removals() -> bool:
    """Prompt once for the printed removal plan.

    Returns:
        True when the user confirmed on a TTY.
    """
    if not stdin_is_tty():
        click.echo("Error: mapping removals require interactive confirmation")
        return False
    return click.confirm("Apply these mapping removals?", default=False)


def _persist_pruned_baseline(
    config_path: Path,
    old: dict[str, ConfigProject],
    removals: tuple[MappingChange, ...],
) -> None:
    pruned = prune_removed_replicas(load_baseline(config_path), old, removals)
    if pruned is not None:
        save_baseline(config_path, pruned, old)


def _load_file_and_snapshot(
    config_path: Path,
) -> tuple[dict[str, ConfigProject], dict[str, ConfigProject] | None]:
    return ConfigurationSet(config_path).projects(), load_snapshot(config_path)


def echo_empty_item_patterns(projects: dict[str, ConfigProject]) -> None:
    """Print one WARNING per item pattern that matches no item on any root.

    A pattern declared in several mappings of one project is warned about once,
    and only when none of those mappings finds a match.

    Args:
        projects: Config file projects.
    """
    for managed, pattern in _empty_item_patterns(projects):
        click.echo(f"WARNING: item pattern '{pattern}' in {managed} matches no item")


def load_recorded_items(config_path: Path, old: dict[str, ConfigProject]) -> RecordedItems:
    """Load what the daemon recorded for the item patterns the snapshot declares.

    Args:
        config_path: Path to the loaded config file.
        old: Mapping snapshot.

    Returns:
        The pattern-matches index and the baseline, or empty records when the
        snapshot declares no item pattern.
    """
    declares = any(patterns_in(mapping.subpaths or ()) for project in old.values() for mapping in project.mappings)
    if not declares:
        return RecordedItems()
    return RecordedItems(load_pattern_matches(config_path), load_baseline(config_path))


def _empty_item_patterns(projects: dict[str, ConfigProject]) -> list[tuple[str, str]]:
    found: dict[tuple[str, str], bool] = {}
    for project in projects.values():
        for mapping in project.mappings:
            roots = (project.managed_project_path, *mapping.targets)
            for entry in mapping.subpaths or ():
                if is_item_pattern(entry):
                    key = (project.managed_project_name, entry)
                    found[key] = found.get(key, False) or bool(expand_pattern(entry, roots))
    return [key for key, matched in found.items() if not matched]


def _index_projects(projects: dict[str, ConfigProject]) -> dict[str, _ProjectIndex]:
    indexed: dict[str, _ProjectIndex] = {}
    for name, project in projects.items():
        targets: dict[Path, Subpaths] = {}
        peers: dict[Path, list[Path]] = {}
        for mapping in project.mappings:
            incoming: Subpaths = None if mapping.subpaths is None else frozenset(mapping.subpaths)
            keys = [target.resolve() for target in mapping.targets]
            for key in keys:
                group = peers.setdefault(key, [])
                group.extend(other for other in keys if other not in group)
                if key not in targets:
                    targets[key] = incoming
                    continue
                current = targets[key]
                if current is None or incoming is None:
                    targets[key] = None
                else:
                    targets[key] = current | incoming
        indexed[name] = _ProjectIndex(
            managed=project.managed_project_name,
            hub=project.managed_project_path,
            targets=targets,
            peers={key: tuple(group) for key, group in peers.items()},
        )
    return indexed


def _scope(index: _ProjectIndex, target: Path) -> _Scope:
    return _Scope(index.managed, index.hub, target, index.peers[target])


def _old_items(entries: Subpaths, scope: _Scope, recorded: RecordedItems) -> set[str]:
    present = set(_projected_item_names(scope.hub, entries, scope.replicas))
    return present | recorded.items(scope.managed, entries, scope.target)


def _covered(entries: frozenset[str], item: str) -> bool:
    return any(pattern_matches(entry, item) for entry in entries)


def _item_removes(old: Subpaths, new: Subpaths, scope: _Scope, recorded: RecordedItems) -> list[str]:
    if new is None or old == new:
        return []
    old_items = _old_items(old, scope, recorded)
    still_items = set(_projected_item_names(scope.hub, new, scope.replicas))
    still_items |= {item for item in old_items if _covered(new, item)}
    return sorted(old_items - still_items)


def _item_adds(old: Subpaths, new: Subpaths, scope: _Scope, recorded: RecordedItems) -> list[str]:
    if old is None or old == new:
        return []
    old_items = _old_items(old, scope, recorded)
    return sorted(set(_projected_item_names(scope.hub, new, scope.replicas)) - old_items)


def _supplying_entry(old: Subpaths, item: str) -> str | None:
    """Return the old item pattern that yielded *item*, or None for a declared literal."""
    if old is None or item in old:
        return None
    return next((entry for entry in sorted(old) if is_item_pattern(entry) and pattern_matches(entry, item)), None)


def _projected_item_names(hub: Path, subpaths: Subpaths, replicas: tuple[Path, ...]) -> frozenset[str]:
    return frozenset(item_names(hub, None if subpaths is None else list(subpaths), replicas))
