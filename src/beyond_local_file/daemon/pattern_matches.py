"""Pattern-matches index: which items each item pattern last matched, kept in the set run directory.

The index is a hint that names items deleted while the daemon was down. It is
derived from the observer's item names and the baseline, never trusted over the
disks. Also holds the per-mapping item-name keys the observer shares with the
baseline writer.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from beyond_local_file.configuration_set import ConfigurationSet
from beyond_local_file.discovery import item_names
from beyond_local_file.item_pattern import item_of, patterns_in
from beyond_local_file.item_pattern import matches as pattern_matches
from beyond_local_file.model.config import ConfigProject, Mapping

if TYPE_CHECKING:
    from .store import BaselineTrees

PATTERN_MATCHES_NAME = "pattern-matches.yml"

type MappingKey = tuple[str, str, int]
type MappingItemNames = dict[MappingKey, tuple[str, ...]]
type PatternMatches = dict[str, dict[str, list[str]]]

# Last pattern-matches content written or read per set. None marks a file that was
# unreadable or mis-shaped: the next persist rewrites it whatever it derives.
_pattern_memory: dict[Path, PatternMatches | None] = {}


def pattern_matches_path(config_path: Path) -> Path:
    """Return the pattern-matches index path in the set run directory.

    Args:
        config_path: Path to the loaded mapping file.

    Returns:
        Path to ``pattern-matches.yml``.
    """
    return ConfigurationSet(config_path).run_directory / PATTERN_MATCHES_NAME


def mapping_key(managed_project_name: str, managed_project_path: Path, index: int) -> MappingKey:
    """Return the key that names one mapping in :data:`MappingItemNames`.

    Args:
        managed_project_name: Managed project name.
        managed_project_path: Managed project (hub) directory.
        index: Position of the mapping in the project's ``mappings``.

    Returns:
        The three parts as a hashable key.
    """
    return (managed_project_name, str(managed_project_path), index)


def mapping_item_names_of(
    project: ConfigProject,
    index: int,
    mapping: Mapping,
    provided: MappingItemNames | None,
) -> tuple[str, ...]:
    """Return the item names of one mapping: the observer's when provided, else a fresh disk discovery.

    Args:
        project: Managed project that owns the mapping.
        index: Position of *mapping* in the project's ``mappings``.
        mapping: The mapping whose names are wanted.
        provided: Observer item names per mapping, or ``None`` when the caller has none.

    Returns:
        The names the mapping contributes.
    """
    key = _key_of(project, index)
    if provided is not None and key in provided:
        return provided[key]
    return tuple(item_names(project.managed_project_path, mapping.subpaths, mapping.targets))


def derive_pattern_matches(
    projects: dict[str, ConfigProject],
    mapping_names: MappingItemNames,
    trees: BaselineTrees,
) -> PatternMatches:
    """Derive which items each declared item pattern matches.

    An item belongs to a pattern when its name is one the observer holds for
    that mapping, or a baseline row on the mapping's hub or a target sits at or
    under it. Names are matched with :func:`item_pattern.item_of`. The same
    pattern declared in two mappings of one project has its items unioned. A
    pattern with no match is kept with an empty list.

    Args:
        projects: Committed mappings.
        mapping_names: Observer item names per mapping (see :func:`mapping_key`).
            A mapping without a key contributes only its baseline rows.
        trees: Normalized baseline trees (present rows only) keyed by replica root.

    Returns:
        Managed project name to pattern text to sorted unique item names.
        Projects without any item pattern are absent.
    """
    found: dict[str, dict[str, set[str]]] = {}
    for project in projects.values():
        for index, mapping in enumerate(project.mappings):
            patterns = _patterns_of(mapping)
            if not patterns:
                continue
            roots = [str(project.managed_project_path), *(str(target) for target in mapping.targets)]
            names = mapping_names.get(_key_of(project, index), ())
            rows = [rel for root in roots for rel in trees.get(root, {})]
            slot = found.setdefault(project.managed_project_name, {})
            for pattern in patterns:
                matched = slot.setdefault(pattern, set())
                matched.update(name for name in names if pattern_matches(pattern, name))
                matched.update(name for rel in rows if (name := item_of(pattern, rel)) is not None)
    return {
        project: {pattern: sorted(items) for pattern, items in sorted(by_pattern.items())}
        for project, by_pattern in sorted(found.items())
    }


def save_pattern_matches(config_path: Path, matches: PatternMatches) -> None:
    """Write the pattern-matches index atomically, or remove it when empty.

    Args:
        config_path: Path to the loaded mapping file.
        matches: Content from :func:`derive_pattern_matches`.
    """
    path = pattern_matches_path(config_path)
    key = config_path.resolve()
    if not matches:
        path.unlink(missing_ok=True)
        _pattern_memory[key] = {}
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{PATTERN_MATCHES_NAME}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            yaml.safe_dump(matches, stream, default_flow_style=False, sort_keys=True)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise
    _pattern_memory[key] = _copy_matches(matches)


def load_pattern_matches(config_path: Path) -> PatternMatches:
    """Read the pattern-matches index as a hint; never raises.

    A missing file is an empty index. An unreadable, corrupt, or mis-shaped
    file also yields an empty index and marks the next persist to rewrite it.

    Args:
        config_path: Path to the loaded mapping file.

    Returns:
        Managed project name to pattern text to item names, or ``{}``.
    """
    path = pattern_matches_path(config_path)
    key = config_path.resolve()
    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except FileNotFoundError:
        _pattern_memory[key] = {}
        return {}
    except (OSError, yaml.YAMLError, UnicodeDecodeError):
        _pattern_memory[key] = None
        return {}
    if not _is_pattern_matches(data):
        _pattern_memory[key] = None
        return {}
    _pattern_memory[key] = _copy_matches(data)
    return data


def refresh_pattern_matches_memory(config_path: Path) -> None:
    """Re-read the index file so the next persist compares against what is on disk now.

    A missing, corrupt, or mis-shaped file never raises: it is remembered as
    "to rewrite", and the next :func:`persist_pattern_matches` rewrites it.

    Args:
        config_path: Path to the loaded mapping file.
    """
    load_pattern_matches(config_path)


def persist_pattern_matches(
    config_path: Path,
    projects: dict[str, ConfigProject],
    trees: BaselineTrees,
    mapping_names: MappingItemNames | None = None,
) -> None:
    """Rewrite the pattern-matches index when the derived content changed.

    Only the managed projects in *projects* are replaced; other projects keep
    the entries last written. With *mapping_names*, a project whose pattern
    mapping has no key is left alone instead of being expanded on disk.
    Without it, every pattern mapping expands against the disks. A config
    without any item pattern costs one dictionary lookup. A failed write is
    reported on stdout and retried by the next persist.

    Args:
        config_path: Path to the loaded mapping file.
        projects: Committed mappings being persisted.
        trees: Normalized baseline trees (present rows only).
        mapping_names: Observer item names per mapping, when the caller has them.
    """
    last = _last_known(config_path)
    if _has_nothing_to_derive(last, projects):
        return
    scope = _projects_in_scope(projects, mapping_names)
    names = _names_for_scope(scope, mapping_names)
    fresh = derive_pattern_matches(scope, names, trees)
    scoped = {project.managed_project_name for project in scope.values()}
    merged = {project: by for project, by in (last or {}).items() if project not in scoped}
    merged.update(fresh)
    if _is_already_stored(config_path, last, merged):
        return
    try:
        save_pattern_matches(config_path, merged)
    except OSError as error:
        _pattern_memory[config_path.resolve()] = None
        print(f"pattern-matches: write failed: {error}", flush=True)


def drop_removed_pattern_projects(config_path: Path, keep: set[str]) -> None:
    """Remove index entries of managed projects that no longer have mappings.

    Args:
        config_path: Path to the loaded mapping file.
        keep: Managed project names that still have mappings.
    """
    current = load_pattern_matches(config_path)
    kept = {project: by for project, by in current.items() if project in keep}
    if kept != current:
        save_pattern_matches(config_path, kept)


def _last_known(config_path: Path) -> PatternMatches | None:
    """Return the index last written or read for this set, reading the file on first use.

    ``None`` means the file was unreadable or mis-shaped.
    """
    key = config_path.resolve()
    if key not in _pattern_memory:
        load_pattern_matches(config_path)
    return _pattern_memory[key]


def _has_nothing_to_derive(last: PatternMatches | None, projects: dict[str, ConfigProject]) -> bool:
    """Return whether persisting *projects* cannot change the index.

    True when the last known index is readable, holds no entry for any of
    *projects*, and none of them declares an item pattern.
    """
    managed = {project.managed_project_name for project in projects.values()}
    return last is not None and not last.keys() & managed and not any(_declares_patterns(p) for p in projects.values())


def _is_already_stored(config_path: Path, last: PatternMatches | None, merged: PatternMatches) -> bool:
    """Return whether the file on disk already holds *merged*, so a write would change nothing.

    True when the last known index is readable and equal to *merged*, and the
    file exists unless *merged* is empty (an empty index is the absent file).
    """
    if last is None or merged != last:
        return False
    return not merged or pattern_matches_path(config_path).exists()


def _copy_matches(matches: PatternMatches) -> PatternMatches:
    """Return a copy of *matches* that shares no list with it."""
    return {project: {pattern: list(items) for pattern, items in by.items()} for project, by in matches.items()}


def _is_pattern_matches(data: object) -> bool:
    """Return whether *data* is project -> pattern -> list of item-name strings."""
    return isinstance(data, dict) and all(
        isinstance(project, str)
        and isinstance(by_pattern, dict)
        and all(
            isinstance(pattern, str) and isinstance(items, list) and all(isinstance(item, str) for item in items)
            for pattern, items in by_pattern.items()
        )
        for project, by_pattern in data.items()
    )


def _patterns_of(mapping: Mapping) -> list[str]:
    """Return the item-pattern entries *mapping* declares, in declared order."""
    return patterns_in(mapping.subpaths or ())


def _declares_patterns(project: ConfigProject) -> bool:
    """Return whether any mapping of *project* declares an item pattern."""
    return any(_patterns_of(mapping) for mapping in project.mappings)


def _key_of(project: ConfigProject, index: int) -> MappingKey:
    """Return the :func:`mapping_key` of mapping *index* of *project*."""
    return mapping_key(project.managed_project_name, project.managed_project_path, index)


def _projects_in_scope(
    projects: dict[str, ConfigProject],
    mapping_names: MappingItemNames | None,
) -> dict[str, ConfigProject]:
    """Return the projects whose pattern mappings can be derived without a disk expansion."""
    if mapping_names is None:
        return projects
    return {
        key: project
        for key, project in projects.items()
        if all(
            _key_of(project, index) in mapping_names
            for index, mapping in enumerate(project.mappings)
            if _patterns_of(mapping)
        )
    }


def _names_for_scope(scope: dict[str, ConfigProject], mapping_names: MappingItemNames | None) -> MappingItemNames:
    """Return item names for every pattern mapping in *scope*: observer names, else a disk expansion."""
    names: MappingItemNames = {}
    for project in scope.values():
        for index, mapping in enumerate(project.mappings):
            if _patterns_of(mapping):
                names[_key_of(project, index)] = mapping_item_names_of(project, index, mapping, mapping_names)
    return names
