"""What a pattern add's tick did to the replicas: copies made and git exclude entries added.

``LiveSync.tick`` reports no facts, so the commit compares what the targets hold
before and after it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from beyond_local_file.git_manager import GitExcludeManager


@dataclass(frozen=True)
class ReplicaView:
    """What the targets hold of a set of item names at one moment.

    Attributes:
        hub: Item names the managed project holds, a broken symlink included.
        copies: ``(target, item name)`` pairs where the item exists, a broken symlink included.
        excludes: ``(target, item name)`` pairs where ``.git/info/exclude`` lists the item.
    """

    hub: frozenset[str]
    copies: frozenset[tuple[Path, str]]
    excludes: frozenset[tuple[Path, str]]


def view_replicas(hub: Path, targets: tuple[Path, ...], names: tuple[str, ...]) -> ReplicaView:
    """Read which of *names* the hub and each target hold, and which each target excludes.

    Args:
        hub: Root of the managed project.
        targets: Target roots of one mapping.
        names: Item names to look for.

    Returns:
        The copies and git exclude entries found.
    """
    excluded = {target: GitExcludeManager(target).read_entries() for target in targets}
    return ReplicaView(
        hub=frozenset(name for name in names if os.path.lexists(hub / name)),
        copies=frozenset((target, name) for target in targets for name in names if os.path.lexists(target / name)),
        excludes=frozenset((target, name) for target in targets for name in names if name in excluded[target]),
    )


def copies_made(
    before: ReplicaView, after: ReplicaView, targets: tuple[Path, ...], names: tuple[str, ...]
) -> tuple[tuple[str, bool, int], ...]:
    """Tell, per item, whether the hub received it and how many targets did.

    Args:
        before: View taken before the tick.
        after: View taken after the tick.
        targets: Target roots of the mapping.
        names: Item names that were watched.

    Returns:
        ``(item name, copied to the hub, number of targets it reached)`` in *names* order.
    """
    arrived = after.copies - before.copies
    reached_hub = after.hub - before.hub
    return tuple((name, name in reached_hub, sum((target, name) in arrived for target in targets)) for name in names)


def excludes_added(
    before: ReplicaView, after: ReplicaView, targets: tuple[Path, ...], names: tuple[str, ...]
) -> tuple[tuple[str, str], ...]:
    """List the git exclude entries that appeared between two views.

    Args:
        before: View taken before the tick.
        after: View taken after the tick.
        targets: Target roots of the mapping.
        names: Item names that were watched.

    Returns:
        ``(item name, target root)`` per new entry, by item name then target order.
    """
    added = after.excludes - before.excludes
    return tuple((name, str(target)) for name in names for target in targets if (target, name) in added)
