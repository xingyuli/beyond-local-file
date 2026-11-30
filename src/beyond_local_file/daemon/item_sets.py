"""Item sets: the item names each mapping watches, and the watch roots they imply.

Item patterns make the watched names change while the daemon runs, so the
observer asks this module to expand them again. A config with no item pattern
never pays for a re-expansion.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from beyond_local_file import item_pattern
from beyond_local_file.discovery import item_names
from beyond_local_file.model.config import ConfigProject
from beyond_local_file.model.processing import MappingUnit
from beyond_local_file.model.translator import translate_config_to_mapping_units

from .pattern_matches import MappingItemNames, MappingKey, mapping_key
from .store import BaselineTrees, is_present


@dataclass(frozen=True)
class WatchRoot:
    """One hub or replica directory the observer scans, with the items it holds there."""

    root: Path
    item_names: tuple[str, ...]
    is_hub: bool
    item_hubs: dict[str, Path]


class ItemSets:
    """Item names per mapping for the committed mappings, and the watch roots built from them."""

    def __init__(self) -> None:
        """Start empty; call :meth:`rebuild` before any other method."""
        self._units: list[MappingUnit] = []
        self._has_patterns = False
        self._names: MappingItemNames = {}
        self._stale = False
        self._suspended = False

    @property
    def units(self) -> list[MappingUnit]:
        """Return the mapping units of the committed mappings."""
        return self._units

    @property
    def has_patterns(self) -> bool:
        """Return whether any mapping declares an item pattern."""
        return self._has_patterns

    def rebuild(
        self, projects: dict[str, ConfigProject], baseline: BaselineTrees, last_seen: BaselineTrees
    ) -> list[WatchRoot]:
        """Recompute every mapping's item names from new mappings.

        Args:
            projects: Committed mappings.
            baseline: Last applied rows; names a pattern matched there stay watched.
            last_seen: Last scanned rows; same purpose.

        Returns:
            Watch roots for the new item names.
        """
        self._units = translate_config_to_mapping_units(projects)
        self._has_patterns = any(_pattern_entries(unit) for unit in self._units)
        self._names = _mapping_item_names(self._units, baseline, last_seen)
        return _build_watch_roots(self._units, self._names)

    def refreshed(
        self, baseline: BaselineTrees, last_seen: BaselineTrees, current: list[WatchRoot]
    ) -> list[WatchRoot] | None:
        """Re-expand item patterns and return new watch roots when an item set changed.

        Mappings with no item pattern are never expanded again.

        Args:
            baseline: Last applied rows.
            last_seen: Last scanned rows.
            current: Watch roots now in use.

        Returns:
            The new watch roots, or ``None`` when nothing changed, no mapping
            declares an item pattern, or re-expansion is suspended.
        """
        if not self._has_patterns or self._suspended:
            return None
        names = _mapping_item_names(self._units, baseline, last_seen)
        fresh = _build_watch_roots(self._units, names)
        self._names = names
        if _watch_signature(fresh) == _watch_signature(current):
            return None
        return fresh

    @contextmanager
    def refresh_suspended(self) -> Iterator[None]:
        """Make :meth:`refreshed` return ``None`` for the duration of the block."""
        self._suspended = True
        try:
            yield
        finally:
            self._suspended = False

    def mark_stale(self) -> None:
        """Record that what the observer recorded changed, so names need a fresh look."""
        self._stale = True

    def take_stale(self) -> bool:
        """Return whether names were marked stale, and clear the mark.

        Returns:
            True when :meth:`mark_stale` was called since the last take.
        """
        stale = self._stale
        self._stale = False
        return stale

    def pattern_mapping_names(self) -> MappingItemNames:
        """Return the item names of each mapping that declares an item pattern.

        Returns:
            Names keyed by ``mapping_key(project name, hub path, mapping index)``.
        """
        patterned = {_key_of(unit) for unit in self._units if _pattern_entries(unit)}
        return {key: names for key, names in self._names.items() if key in patterned}

    def pattern_target_roots(self, hub: Path, rel: str) -> list[Path]:
        """Return every target of the mappings of *hub* in which a pattern yields item *rel*.

        Args:
            hub: Managed project directory.
            rel: Item path relative to the hub.

        Returns:
            Distinct target directories, in mapping order.
        """
        roots: dict[str, Path] = {}
        for unit in self._units:
            if unit.managed_project_path != hub:
                continue
            if any(item_pattern.matches(entry, rel) for entry in _pattern_entries(unit)):
                roots.update({str(target): target for target in unit.mapping_targets})
        return list(roots.values())


def _key_of(unit: MappingUnit) -> MappingKey:
    """Return the :func:`mapping_key` of the mapping *unit* belongs to."""
    return mapping_key(unit.managed_project_name, unit.managed_project_path, unit.mapping_index)


def _pattern_entries(unit: MappingUnit) -> list[str]:
    """Return the item-pattern entries of *unit*'s mapping (empty for sync-all and literal-only)."""
    return item_pattern.patterns_in(unit.subpaths or ())


def _recorded_pattern_names(patterns: list[str], roots: list[str], *trees: BaselineTrees) -> set[str]:
    """Return item names that *patterns* match among the rows recorded on *roots*.

    A name is recorded while any tree still has a row at or under it.
    """
    rels = [rel for tree in trees for root in roots for rel, state in tree.get(root, {}).items() if is_present(state)]
    return {name for rel in rels for pattern in patterns if (name := item_pattern.item_of(pattern, rel)) is not None}


def _unit_item_names(unit: MappingUnit, baseline: BaselineTrees, last_seen: BaselineTrees) -> tuple[str, ...]:
    """Return the item names one mapping unit watches.

    Fresh discovery on the hub and every target of the mapping, plus names a
    pattern of the mapping matches that the baseline or last scan still
    records, so a delete is observed before the name leaves the watch.
    """
    fresh = item_names(unit.managed_project_path, unit.subpaths, unit.mapping_targets)
    patterns = _pattern_entries(unit)
    if not patterns:
        return tuple(fresh)
    roots = [str(unit.managed_project_path), *(str(target) for target in unit.mapping_targets)]
    recorded = _recorded_pattern_names(patterns, roots, baseline, last_seen)
    return (*fresh, *sorted(recorded.difference(fresh)))


def _mapping_item_names(
    units: list[MappingUnit], baseline: BaselineTrees, last_seen: BaselineTrees
) -> MappingItemNames:
    """Return the item names of every mapping, discovered once per mapping."""
    names: MappingItemNames = {}
    for unit in units:
        key = _key_of(unit)
        if key not in names:
            names[key] = _unit_item_names(unit, baseline, last_seen)
    return names


def _watch_signature(watches: list[WatchRoot]) -> list[tuple[str, tuple[str, ...], bool, tuple[tuple[str, str], ...]]]:
    """Return an order-insensitive comparison key of *watches* (names, hub flag, owners)."""
    return [
        (
            str(watch.root),
            tuple(sorted(watch.item_names)),
            watch.is_hub,
            tuple(sorted((name, str(hub)) for name, hub in watch.item_hubs.items())),
        )
        for watch in watches
    ]


def _merge_watch(
    current: WatchRoot | None,
    root: Path,
    names: tuple[str, ...],
    is_hub: bool,
    item_hubs: dict[str, Path],
) -> WatchRoot:
    """Union item names and owners onto one watch root.

    Args:
        current: Existing watch, or None.
        root: Directory being watched.
        names: Item names from one mapping unit.
        is_hub: True when *root* is a managed project.
        item_hubs: Item name to hub directory.

    Returns:
        Combined watch root.
    """
    if current is None:
        return WatchRoot(root, names, is_hub, dict(item_hubs))
    merged_names = tuple(sorted(set(current.item_names) | set(names)))
    merged_hubs = dict(current.item_hubs)
    merged_hubs.update(item_hubs)
    return WatchRoot(root, merged_names, is_hub, merged_hubs)


def _build_watch_roots(units: list[MappingUnit], mapping_names: MappingItemNames) -> list[WatchRoot]:
    """Return one watch root per hub and per replica, each holding the names of its mappings."""
    hubs: dict[str, WatchRoot] = {}
    replicas: dict[str, WatchRoot] = {}
    for unit in units:
        names = mapping_names[_key_of(unit)]
        if not names:
            continue
        item_hubs = dict.fromkeys(names, unit.managed_project_path)
        hub_key = str(unit.managed_project_path)
        hubs[hub_key] = _merge_watch(hubs.get(hub_key), unit.managed_project_path, names, True, item_hubs)
        replica_key = str(unit.target_project_path)
        replicas[replica_key] = _merge_watch(
            replicas.get(replica_key), unit.target_project_path, names, False, item_hubs
        )
    return sorted([*hubs.values(), *replicas.values()], key=lambda watch: str(watch.root))
