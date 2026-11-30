"""Item pattern expansion: match a pattern against present entries on disk.

The pattern grammar lives in :mod:`beyond_local_file.item_pattern`. This module
walks real directories segment by segment from each root. Intermediate segments
match real directories only (a symlink to a directory is never followed). The
final segment matches any entry kind, including a broken symlink. A missing or
unreadable directory yields no match and is not an error.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from beyond_local_file.held import is_held_item_name
from beyond_local_file.item_pattern import is_item_pattern, segment_matches

_SEPARATOR = "/"


def expand_pattern(pattern: str, roots: Iterable[Path]) -> list[str]:
    """Return the sorted unique relative names *pattern* matches under *roots*.

    Args:
        pattern: Item pattern (an entry containing ``*``).
        roots: Hub and replica directories to expand against.

    Returns:
        Posix relative names matched on at least one root, sorted.
    """
    segments = pattern.split(_SEPARATOR)
    matched: set[str] = set()
    for root in roots:
        matched.update(_SEPARATOR.join(parts) for parts in _expand_on_root(root, segments))
    return sorted(matched)


def _expand_on_root(root: Path, segments: list[str]) -> list[tuple[str, ...]]:
    """Return relative path parts matched by *segments* under one *root*."""
    frontier: list[tuple[str, ...]] = [()]
    last = len(segments) - 1
    for index, segment in enumerate(segments):
        final = index == last
        following: list[tuple[str, ...]] = []
        for parts in frontier:
            parent = root.joinpath(*parts)
            following.extend((*parts, name) for name in _child_names(parent, segment, final=final))
        frontier = following
        if not frontier:
            break
    return frontier


def _child_names(parent: Path, segment: str, *, final: bool) -> list[str]:
    """Return the names under *parent* that *segment* selects.

    A literal segment is checked by existence, a wildcard segment by listing.
    """
    if not is_item_pattern(segment):
        return [segment] if _qualifies(parent / segment, final=final) else []
    try:
        with os.scandir(parent) as entries:
            return [
                entry.name
                for entry in entries
                if not is_held_item_name(entry.name)
                and segment_matches(segment, entry.name)
                and (final or entry.is_dir(follow_symlinks=False))
            ]
    except OSError:
        return []


def _qualifies(path: Path, *, final: bool) -> bool:
    """Return whether *path* can be the final item or a directory to descend into."""
    if is_held_item_name(path.name):
        return False
    try:
        if final:
            return os.path.lexists(path)
        return path.is_dir() and not path.is_symlink()
    except OSError:
        return False
