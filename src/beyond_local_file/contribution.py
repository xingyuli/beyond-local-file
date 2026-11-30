"""Runtime contribution source: which managed project owns an item on a target.

Derived from committed mappings. Overlap and ownership are decided on the
mapping entries (literal subpaths, item patterns, and present sync-all names),
never on what the hub holds for a pattern. Not persisted.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import click

from beyond_local_file.discovery import item_names
from beyond_local_file.held import is_held_item_name
from beyond_local_file.item_pattern import covers, entries_overlap, is_item_pattern, patterns_in
from beyond_local_file.model.config import ConfigProject, Mapping


@dataclass(frozen=True)
class ItemOverlap:
    """Two entries on one target whose paths are equal, nested, or can match a common path.

    ``witness`` is a path both entries match when either entry is an item
    pattern; it is ``None`` for two literals.
    """

    target: Path
    project_a: str
    item_a: str
    project_b: str
    item_b: str
    witness: str | None = None


def item_paths_overlap(left: str, right: str) -> bool:
    """Return whether two entries are equal, nested, or can match a common path.

    Args:
        left: First entry: a relative path or an item pattern.
        right: Second entry: a relative path or an item pattern.

    Returns:
        True when the entries collide on a target tree.
    """
    return entries_overlap(left, right) is not None


def projects_targeting(projects: dict[str, ConfigProject], cwd: Path) -> list[ConfigProject]:
    """Return managed projects whose mappings include *cwd*, sorted by name.

    Args:
        projects: Loaded configuration projects.
        cwd: Target directory to match.

    Returns:
        Unique matching projects in stable name order.
    """
    matches: list[ConfigProject] = []
    seen: set[str] = set()
    for project in projects.values():
        if not any(cwd in mapping.targets for mapping in project.mappings):
            continue
        name = project.managed_project_name
        if name in seen:
            continue
        seen.add(name)
        matches.append(project)
    matches.sort(key=lambda project: project.managed_project_name)
    return matches


def mapping_entries(project: ConfigProject, mapping: Mapping) -> list[str]:
    """Return the entries one mapping declares, without consulting the hub for patterns.

    Selective mappings yield their raw subpaths (literals and item patterns) in
    declared order, each once, with empty and held-copy entries dropped.
    Sync-all mappings yield the present top-level hub names.

    Args:
        project: Managed project that owns the mapping.
        mapping: One mapping of *project*.

    Returns:
        Entries in mapping order.
    """
    if mapping.subpaths is None:
        return item_names(project.managed_project_path, None)
    entries: dict[str, None] = {}
    for subpath in mapping.subpaths:
        if not subpath:
            continue
        if is_item_pattern(subpath) or not is_held_item_name(Path(subpath).parts[0]):
            entries[subpath] = None
    return list(entries)


def project_entries(project: ConfigProject, cwd: Path) -> list[str]:
    """Return the entries *project* contributes to *cwd*.

    Args:
        project: One managed project.
        cwd: Target directory whose mappings are inspected.

    Returns:
        Entries of every mapping that targets *cwd*, in mapping order.
    """
    entries: list[str] = []
    for mapping in project.mappings:
        if cwd in mapping.targets:
            entries.extend(mapping_entries(project, mapping))
    return entries


def contribution_owner(
    projects: dict[str, ConfigProject],
    cwd: Path,
    rel: str,
) -> ConfigProject | None:
    """Return the unique managed project whose entry covers *rel* on *cwd*.

    Decided on entries, so a path under an item-pattern match resolves to its
    owner even when the hub does not hold it yet.

    Args:
        projects: Loaded configuration projects.
        cwd: Target directory.
        rel: Path relative to *cwd* (posix).

    Returns:
        The unique owner, or ``None`` when no contributor or more than one
        contributor covers *rel*.
    """
    owners = [
        project
        for project in projects_targeting(projects, cwd)
        if any(covers(entry, rel) for entry in project_entries(project, cwd))
    ]
    if len(owners) == 1:
        return owners[0]
    return None


def find_item_path_overlaps(projects: dict[str, ConfigProject]) -> list[ItemOverlap]:
    """Find item path overlaps across all contributors to each target.

    Args:
        projects: Committed mappings.

    Returns:
        One overlap per colliding pair, sorted by target then item names.
    """
    grouped: dict[Path, list[tuple[str, str]]] = {}
    for project in projects.values():
        for mapping in project.mappings:
            entries = mapping_entries(project, mapping)
            for target in mapping.targets:
                slot = grouped.setdefault(target.resolve(), [])
                for entry in entries:
                    slot.append((project.managed_project_name, entry))

    overlaps: list[ItemOverlap] = []
    for target, entries in grouped.items():
        for index, (project_a, item_a) in enumerate(entries):
            for project_b, item_b in entries[index + 1 :]:
                witness = entries_overlap(item_a, item_b)
                if witness is not None:
                    overlaps.append(
                        ItemOverlap(
                            target=target,
                            project_a=project_a,
                            item_a=item_a,
                            project_b=project_b,
                            item_b=item_b,
                            witness=witness if is_item_pattern(item_a) or is_item_pattern(item_b) else None,
                        )
                    )
    overlaps.sort(key=lambda row: (str(row.target), row.item_a, row.item_b, row.project_a, row.project_b))
    return overlaps


def format_item_overlap(overlap: ItemOverlap) -> str:
    """Render one overlap as an error clause.

    Args:
        overlap: A colliding pair on one target.

    Returns:
        Text after ``Error:``. Ends with ``(both match '<witness>')`` when
        either entry is an item pattern.
    """
    text = (
        f"overlapping items on {overlap.target}: "
        f"{overlap.project_a} '{overlap.item_a}' and "
        f"{overlap.project_b} '{overlap.item_b}'"
    )
    if is_item_pattern(overlap.item_a) or is_item_pattern(overlap.item_b):
        text += f" (both match '{overlap.witness}')"
    return text


def echo_item_path_overlaps(projects: dict[str, ConfigProject]) -> bool:
    """Print overlap errors. Return True when any overlap exists.

    Args:
        projects: Committed mappings to check.

    Returns:
        True when start/reload must abort.
    """
    overlaps = find_item_path_overlaps(projects)
    for overlap in overlaps:
        click.echo(f"Error: {format_item_overlap(overlap)}")
    return bool(overlaps)


def pattern_overlap_error(projects: dict[str, ConfigProject], cwd: Path, rel: str) -> str | None:
    """Explain why ``revlink create`` must refuse *rel* because an item pattern overlaps it.

    Every contributor of *cwd* is checked, in name order, so the answer does not
    depend on which hub a create would pick. An overlap is *rel* matched by a
    pattern, under a match, or a prefix of a match.

    Args:
        projects: Loaded configuration projects.
        cwd: Target directory.
        rel: Path relative to *cwd* (posix).

    Returns:
        The ``Error:`` line naming the first overlapping pattern and its project,
        or ``None`` when no item pattern overlaps *rel*.
    """
    for project in projects_targeting(projects, cwd):
        for pattern in patterns_in(project_entries(project, cwd)):
            if entries_overlap(pattern, rel) is not None:
                return (
                    f"Error: '{rel}' is covered by pattern '{pattern}' in {project.managed_project_name};"
                    " the daemon already projects it."
                    " Create or edit files under it in the managed project or any target project."
                )
    return None


def pattern_supply_error(projects: dict[str, ConfigProject], cwd: Path, rel: str) -> str | None:
    """Explain why restore and remove must refuse *rel* because only an item pattern supplies it.

    A mapping that lists *rel* literally supplies it itself, so its patterns are
    not consulted.

    Args:
        projects: Loaded configuration projects.
        cwd: Target directory.
        rel: Path relative to *cwd* (posix).

    Returns:
        The ``Error:`` line naming the first pattern that covers *rel* and its
        project, or ``None`` when no pattern supplies *rel*.
    """
    for project in projects_targeting(projects, cwd):
        for mapping in project.mappings:
            pattern = _supplying_pattern(project, mapping, cwd, rel)
            if pattern is not None:
                return (
                    f"Error: '{rel}' is supplied by pattern '{pattern}' in {project.managed_project_name}."
                    " Delete it in the managed project or any target project to stop projecting it,"
                    " or edit the pattern."
                )
    return None


def _supplying_pattern(project: ConfigProject, mapping: Mapping, cwd: Path, rel: str) -> str | None:
    """Return the first item pattern of *mapping* that covers *rel*, when only a pattern supplies it.

    A mapping that does not target *cwd*, is sync-all, or lists *rel* literally
    yields ``None``.
    """
    if cwd not in mapping.targets or mapping.subpaths is None:
        return None
    entries = mapping_entries(project, mapping)
    if rel in entries:
        return None
    return next((pattern for pattern in patterns_in(entries) if covers(pattern, rel)), None)
