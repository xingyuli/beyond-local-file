"""Plan a pattern add: which mapping owns an item pattern and which literal entries it consumes."""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from beyond_local_file.contribution import mapping_entries, project_entries, projects_targeting
from beyond_local_file.item_expansion import expand_pattern
from beyond_local_file.item_pattern import entries_overlap, is_item_pattern, matches, validate_entry
from beyond_local_file.model.config import ConfigProject, Mapping


class RefusalKind(Enum):
    """Why a pattern add is refused; the shell maps each kind to an exit code."""

    INVALID_PATTERN = "invalid-pattern"
    NO_MATCH = "no-match"
    SEVERAL_OWNERS = "several-owners"
    OVERLAP = "overlap"


@dataclass(frozen=True)
class PatternAddRefusal:
    """A pattern add that must change nothing.

    Attributes:
        kind: Which rule refused the request.
        message: Full user-facing text, starting with ``Error: ``.
    """

    kind: RefusalKind
    message: str


@dataclass(frozen=True)
class PatternAlreadyDeclared:
    """A pattern add that has nothing to do because a mapping already lists the pattern.

    Attributes:
        project_name: Name of the managed project that declares the pattern.
        mapping_index: Index of the declaring mapping in that project's mappings.
        pattern: The item pattern already declared.
    """

    project_name: str
    mapping_index: int
    pattern: str


@dataclass(frozen=True)
class _Owner:
    """One mapping on the target that holds literal entries the pattern matches."""

    project_name: str
    mapping_index: int
    consumed: tuple[str, ...]


@dataclass(frozen=True)
class PatternExtra:
    """An item the pattern matches on a replica of the mapping that is not declared today.

    Attributes:
        name: Relative item name, for example ``module-new/docs/adr``.
        found_on: Replica roots that hold it, hub first, then targets in declared order.
    """

    name: str
    found_on: tuple[Path, ...]


@dataclass(frozen=True)
class PatternAddPlan:
    """What a pattern add would change in the one mapping that owns the pattern.

    Attributes:
        project_name: Name of the owning managed project.
        mapping_index: Index of the owning mapping in that project's mappings.
        pattern: The item pattern to declare.
        consumed: Literal entries the pattern replaces, in declared order.
        absent: Consumed entries that exist on neither the hub nor any target, in declared order.
        extras: Items the pattern matches on a replica that are not declared today, sorted by name.
    """

    project_name: str
    mapping_index: int
    pattern: str
    consumed: tuple[str, ...]
    absent: tuple[str, ...] = ()
    extras: tuple[PatternExtra, ...] = ()


def project_named(projects: dict[str, ConfigProject], name: str) -> ConfigProject:
    """Return the managed project *name* names.

    A singleton mapping file keys *projects* by project name. A configuration set
    that combines mapping files keys it by the managed-project path, and so does
    the mapping snapshot saved from that set. The name on a plan is
    ``managed_project_name``, so it is not a dict key.

    Args:
        projects: Loaded configuration projects.
        name: Managed project name, for example ``docs-hub``.

    Returns:
        The first project in *projects* with that name. A repeated name keeps the
        first, which is the one ``projects_targeting`` keeps.

    Raises:
        KeyError: When no project has that name. The missing name is the key.
    """
    for project in projects.values():
        if project.managed_project_name == name:
            return project
    raise KeyError(name)


def plan_pattern_add(
    projects: dict[str, ConfigProject], target: Path, pattern: str
) -> PatternAddPlan | PatternAlreadyDeclared | PatternAddRefusal:
    """Decide what adding *pattern* to the mappings on *target* would do, writing nothing.

    Args:
        projects: Loaded configuration projects.
        target: Target project root the pattern add is scoped to.
        pattern: Item pattern the user typed.

    Returns:
        ``PatternAlreadyDeclared`` when a mapping on *target* lists *pattern*. ``PatternAddPlan``
        for the one mapping that holds literal entries *pattern* matches. Otherwise a
        ``PatternAddRefusal``: invalid pattern, no matching literal, matching literals in several
        mappings, or an entry the pattern would overlap.
    """
    refusal = _invalid_pattern_refusal(pattern)
    if refusal is not None:
        return refusal
    declared = _already_declared(projects, target, pattern)
    if declared is not None:
        return declared
    owners = _owners(projects, target, pattern)
    if not owners:
        return _no_match_refusal(target, pattern)
    if len(owners) > 1:
        return _several_owners_refusal(owners, target, pattern)
    owner = owners[0]
    overlap = _overlap_refusal(projects, target, owner, pattern)
    if overlap is not None:
        return overlap
    project = project_named(projects, owner.project_name)
    roots = _replica_roots(project, project.mappings[owner.mapping_index])
    return PatternAddPlan(
        owner.project_name,
        owner.mapping_index,
        pattern,
        owner.consumed,
        absent=_absent_everywhere(owner.consumed, roots),
        extras=_extras(pattern, owner.consumed, roots),
    )


def owning_project_names(projects: dict[str, ConfigProject], target: Path, pattern: str) -> tuple[str, ...]:
    """Name the managed projects holding literal entries on *target* that *pattern* matches.

    Reads the declared entries only, never the disk, so the accept thread can route on it.

    Args:
        projects: Loaded configuration projects.
        target: Target project root.
        pattern: Item pattern the user typed.

    Returns:
        Each such project once, ordered by name.
    """
    return tuple(dict.fromkeys(owner.project_name for owner in _owners(projects, target, pattern)))


def _invalid_pattern_refusal(pattern: str) -> PatternAddRefusal | None:
    """Refuse *pattern* when it is not a well-formed item pattern.

    Args:
        pattern: Item pattern the user typed.

    Returns:
        A refusal naming the problem, or ``None`` when *pattern* is a valid item pattern.
    """
    if not is_item_pattern(pattern):
        return PatternAddRefusal(
            RefusalKind.INVALID_PATTERN, f"Error: '{pattern}' is not an item pattern: it contains no '*'."
        )
    reason = validate_entry(pattern)
    if reason is not None:
        return PatternAddRefusal(RefusalKind.INVALID_PATTERN, f"Error: invalid item pattern '{pattern}': {reason}")
    return None


def _already_declared(projects: dict[str, ConfigProject], target: Path, pattern: str) -> PatternAlreadyDeclared | None:
    """Find the first mapping on *target* that already lists *pattern*.

    Args:
        projects: Loaded configuration projects.
        target: Target project root.
        pattern: Valid item pattern.

    Returns:
        The declaring mapping, or ``None`` when no mapping on *target* lists *pattern*.
    """
    for project in projects_targeting(projects, target):
        for index, mapping in enumerate(project.mappings):
            if target in mapping.targets and pattern in mapping_entries(project, mapping):
                return PatternAlreadyDeclared(project.managed_project_name, index, pattern)
    return None


def _owners(projects: dict[str, ConfigProject], target: Path, pattern: str) -> list[_Owner]:
    """Collect the mappings on *target* that hold literal entries *pattern* matches.

    Args:
        projects: Loaded configuration projects.
        target: Target project root.
        pattern: Valid item pattern.

    Returns:
        One owner per such mapping, ordered by project name, then mapping index.
    """
    owners: list[_Owner] = []
    for project in projects_targeting(projects, target):
        for index, mapping in enumerate(project.mappings):
            consumed = _consumed_literals(project, mapping, target, pattern)
            if consumed:
                owners.append(_Owner(project.managed_project_name, index, consumed))
    return owners


def _no_match_refusal(target: Path, pattern: str) -> PatternAddRefusal:
    """Refuse a pattern that replaces no declared entry.

    Args:
        target: Target project root.
        pattern: Valid item pattern.

    Returns:
        A refusal that points to the manual edit for declaring a new pattern.
    """
    return PatternAddRefusal(
        RefusalKind.NO_MATCH,
        f"Error: no entry declared for {target} matches {pattern}.\n"
        "`pattern add` replaces declared entries with a pattern. "
        "To declare a new pattern, edit the mapping file and run `blf daemon reload`.",
    )


def _several_owners_refusal(owners: list[_Owner], target: Path, pattern: str) -> PatternAddRefusal:
    """Refuse a pattern whose matching literals sit in more than one mapping.

    Args:
        owners: Mappings with matching literals, at least two, in name then index order.
        target: Target project root.
        pattern: Valid item pattern.

    Returns:
        A refusal that names each mapping (1-based) with the entries it would lose.
    """
    named = "; ".join(
        f"{owner.project_name} mapping {owner.mapping_index + 1} ({', '.join(owner.consumed)})" for owner in owners
    )
    return PatternAddRefusal(
        RefusalKind.SEVERAL_OWNERS,
        f"Error: '{pattern}' matches entries of more than one mapping on {target}: {named}. "
        "One mapping must own the pattern. Narrow the pattern.",
    )


def _overlap_refusal(
    projects: dict[str, ConfigProject], target: Path, owner: _Owner, pattern: str
) -> PatternAddRefusal | None:
    """Refuse *pattern* when an entry it would not consume can match a path the pattern matches.

    Args:
        projects: Loaded configuration projects.
        target: Target project root.
        owner: The one mapping that would declare the pattern.
        pattern: Valid item pattern.

    Returns:
        A refusal naming the first overlapping entry, its managed project and a path both match,
        or ``None``.
    """
    for project in projects_targeting(projects, target):
        for entry in project_entries(project, target):
            if entry in owner.consumed:
                continue
            witness = entries_overlap(pattern, entry)
            if witness is not None:
                return PatternAddRefusal(
                    RefusalKind.OVERLAP,
                    f"Error: '{pattern}' overlaps '{entry}' in {project.managed_project_name} "
                    f"(both match '{witness}'). Remove or narrow one of them.",
                )
    return None


def _replica_roots(project: ConfigProject, mapping: Mapping) -> tuple[Path, ...]:
    """Return the replica roots of one mapping: the hub first, then each target.

    Args:
        project: Managed project that owns *mapping*.
        mapping: One mapping of *project*.

    Returns:
        The hub path followed by the targets of *mapping* in declared order.
    """
    return (project.managed_project_path, *mapping.targets)


def _absent_everywhere(entries: tuple[str, ...], roots: tuple[Path, ...]) -> tuple[str, ...]:
    """Return the entries that exist under none of *roots*.

    A broken symlink counts as present.

    Args:
        entries: Relative entry names, in declared order.
        roots: Replica roots to look under.

    Returns:
        The entries found on no root, in the order given.
    """
    return tuple(entry for entry in entries if not any(os.path.lexists(root / entry) for root in roots))


def _extras(pattern: str, consumed: tuple[str, ...], roots: tuple[Path, ...]) -> tuple[PatternExtra, ...]:
    """Return the items *pattern* matches on *roots* that the plan does not consume.

    Args:
        pattern: Valid item pattern.
        consumed: Literal entries the pattern replaces.
        roots: Replica roots, hub first.

    Returns:
        One extra per matched name outside *consumed*, sorted by name, each with the roots that
        hold it in *roots* order.
    """
    matched_by_root = [(root, set(expand_pattern(pattern, [root]))) for root in roots]
    names = sorted(set(expand_pattern(pattern, roots)) - set(consumed))
    return tuple(
        PatternExtra(name, tuple(root for root, matched in matched_by_root if name in matched)) for name in names
    )


def _consumed_literals(project: ConfigProject, mapping: Mapping, target: Path, pattern: str) -> tuple[str, ...]:
    """Return the literal entries of one selective mapping on *target* that *pattern* matches.

    Args:
        project: Managed project that owns *mapping*.
        mapping: One mapping of *project*.
        target: Target project root.
        pattern: Item pattern to match at full depth.

    Returns:
        Matching literal entries in declared order; empty for a sync-all mapping or another target.
    """
    if mapping.subpaths is None or target not in mapping.targets:
        return ()
    return tuple(
        entry for entry in mapping_entries(project, mapping) if not is_item_pattern(entry) and matches(pattern, entry)
    )
