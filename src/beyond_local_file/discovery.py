"""Item discovery: declared vs present names, and path membership.

Selective mappings contribute declared subpaths (on the hub or still missing).
Sync-all contributes present top-level hub entries. Distinct from mapping expansion.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from beyond_local_file.held import is_held_item_name
from beyond_local_file.item_expansion import expand_pattern
from beyond_local_file.item_pattern import is_item_pattern, patterns_in
from beyond_local_file.item_pattern import matches as item_pattern_matches


def item_names(hub: Path, subpaths: Sequence[str] | None, replicas: Sequence[Path] = ()) -> list[str]:
    """Return the names a mapping contributes.

    Args:
        hub: Managed-project directory.
        subpaths: Declared selective entries, or ``None`` for sync-all.
        replicas: Every target of the mapping. Item patterns expand against the
            hub and these roots; sync-all and literal entries ignore them.

    Returns:
        Selective: literal entries as declared and item-pattern matches (sorted
        per pattern), in entry order, each name once, held and empty dropped.
        Sync-all: present top-level hub entries, held-copy directory skipped,
        sorted. Missing hub yields an empty list.
    """
    if subpaths is not None:
        names: dict[str, None] = {}
        roots = (hub, *replicas)
        for subpath in subpaths:
            if not subpath:
                continue
            if is_item_pattern(subpath):
                names.update(dict.fromkeys(expand_pattern(subpath, roots)))
            elif not is_held_item_name(Path(subpath).parts[0]):
                names[subpath] = None
        return list(names)
    if not hub.is_dir():
        return []
    return sorted(path.name for path in hub.iterdir() if not is_held_item_name(path.name))


def supplying_patterns(names: Sequence[str], subpaths: Sequence[str] | None) -> dict[str, str]:
    """Return which item pattern supplied each pattern-yielded name.

    Args:
        names: Item names a mapping contributes (see :func:`item_names`).
        subpaths: Declared selective entries, or ``None`` for sync-all.

    Returns:
        Name to the first item pattern that matches it. Literal entries, names
        no pattern matches, and sync-all mappings are absent.
    """
    if subpaths is None:
        return {}
    literals = {subpath for subpath in subpaths if not is_item_pattern(subpath)}
    patterns = patterns_in(subpaths)
    supplied: dict[str, str] = {}
    for name in names:
        if name in literals:
            continue
        pattern = next((entry for entry in patterns if item_pattern_matches(entry, name)), None)
        if pattern is not None:
            supplied[name] = pattern
    return supplied


def item_covers_rel(item_name: str, rel: str) -> bool:
    """Return whether *rel* is *item_name* or a path under it.

    ``CONTEXT.md`` does not cover ``CONTEXT-MAP.md``: the prefix must be a
    full path component.

    Args:
        item_name: Declared or discovered item name (relative path).
        rel: Path relative to a replica or hub root.

    Returns:
        True when *rel* belongs to *item_name*.
    """
    return rel == item_name or rel.startswith(f"{item_name}/")


def rel_in_items(rel: str, names: Sequence[str]) -> bool:
    """Return whether *rel* is one of *names* or a path under one.

    Args:
        rel: Path relative to a replica or hub root.
        names: Item names that mapping contributes.

    Returns:
        True when *rel* belongs to a contributed item.
    """
    return any(item_covers_rel(name, rel) for name in names)
