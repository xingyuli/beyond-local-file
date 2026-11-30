"""Live observe: mailbox, hub apply, generation, and fan-out."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from beyond_local_file import item_pattern
from beyond_local_file.discovery import rel_in_items
from beyond_local_file.git_manager import GitExcludeManager
from beyond_local_file.held import (
    HELD_DIR,
    REASON_CREATE_OVERWRITE,
    REASON_DELETE_GAP,
    REASON_DELETE_OVERWRITE,
    REASON_KIND_CHANGE,
    reason_clause,
    store_held_copy,
)
from beyond_local_file.model.config import ConfigProject
from beyond_local_file.projection import copy_projection

from .item_sets import ItemSets, WatchRoot
from .log import duration_ms, log_duration, worker_print
from .pattern_matches import MappingItemNames
from .store import (
    REASON_FAN_OUT_MISMATCH,
    REASON_STALE_BASE,
    BaselineTrees,
    PathState,
    get_generation,
    get_state,
    is_directory_row,
    is_out_of_sync,
    is_present,
    normalize_baseline,
    oos_reason_clause,
    path_state,
    state_equal,
)


@dataclass(frozen=True)
class ApplyFacts:
    """What a named mutating-shell job wrote, or would write on dry-run."""

    excludes: tuple[tuple[str, str, str], ...] = ()
    """Replica root, entry name, and action (added, exists, removed, not_found)."""

    fan_out: tuple[tuple[str, str], ...] = ()
    """Hub path and replica path for each fan-out copy."""

    deletes: tuple[str, ...] = ()
    """Other replicas' projection paths removed, or that a real run would remove."""

    holds: tuple[tuple[str, str], ...] = ()
    """Hold clause and slot. Empty on dry-run."""

    leftover_symlink: bool = False
    artifacts: tuple[tuple[str, str | None, bool], ...] = ()
    """Remove rows: path, kind (copy or symlink) or None, and whether it was present."""

    error: str | None = None


DELETE_WINDOW = 3
"""Deletes win on the live path when hub_gen - base_gen is at most this value."""

_IDLE_LOG_MS = 100
"""Idle ticks faster than this are omitted from the daemon log."""

_HASH_RACE_S = 2.0
"""Re-read a file whose mtime is less than this many seconds older than its last hash."""

_ABSENT_ERRNOS = {errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP}
"""Stat errors pathlib treats as 'not there': missing, not a directory, bad fd, symlink loop."""


@dataclass(frozen=True)
class _RememberedHash:
    """One file's last SHA-256, the stat signature that produced it, and when it was hashed."""

    size: int
    mtime_ns: int
    ctime_ns: int
    ino: int
    digest: str
    hashed_at: float


@dataclass
class ScanStats:
    """Size of one item-tree scan: paths visited, files hashed, bytes read."""

    paths: int = 0
    files: int = 0
    hashed_bytes: int = 0


def compute_file_hash(filepath: Path) -> str:
    """Compute the SHA-256 hash of a file.

    Args:
        filepath: Path to the file.

    Returns:
        Hex-encoded SHA-256 digest.
    """
    sha256 = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            sha256.update(chunk)
    return sha256.hexdigest()


def scan_items(
    root: Path,
    item_names: list[str],
    stats: ScanStats | None = None,
) -> dict[str, PathState]:
    """Scan named items under *root* into a relative-path tree.

    Args:
        root: Hub or replica directory.
        item_names: Item names relative to *root*.
        stats: Optional accumulator for path count, file count, and hashed bytes.

    Returns:
        Present paths mapped to hash/presence state.
    """
    return _scan_items(root, item_names, stats)


def _scan_items(
    root: Path,
    item_names: list[str],
    stats: ScanStats | None = None,
    remembered: dict[tuple[str, str], _RememberedHash] | None = None,
) -> dict[str, PathState]:
    scanned: dict[str, PathState] = {}
    for name in item_names:
        _scan_path(root, root / name, scanned, stats, remembered)
    return scanned


def scan_path_state(root: Path, rel: str) -> PathState:
    """Return the current on-disk state of one path under *root*.

    A path beneath a symlink is absent. The symlink itself is the only node
    there; the walk does not descend into it.

    Args:
        root: Hub or replica directory.
        rel: Path relative to *root*.

    Returns:
        Presence and hash for *rel*, or absent when it does not exist or sits
        under a symlink.
    """
    if _path_under_symlink(root, rel):
        return path_state(False, None)
    scanned: dict[str, PathState] = {}
    _scan_path(root, root / rel, scanned)
    return scanned.get(rel) or path_state(False, None)


def item_matches(hub_root: Path, replica_root: Path, item_name: str) -> bool:
    """Return whether *item_name* has the same per-file SHA-256 tree on both roots.

    Args:
        hub_root: Managed-project directory.
        replica_root: Target-project directory.
        item_name: Item path relative to each root.

    Returns:
        True when both trees contain the same relative paths with equal state.
    """
    hub_tree = scan_items(hub_root, [item_name])
    replica_tree = scan_items(replica_root, [item_name])
    if set(hub_tree) != set(replica_tree):
        return False
    return all(state_equal(hub_tree[rel], replica_tree[rel]) for rel in hub_tree)


def _matches_recorded_item(replica: Path, rel: str, recorded: dict[str, PathState]) -> bool:
    """Return whether *replica*'s item tree still matches recorded hub rows."""
    scanned = scan_items(replica, [rel])
    present = {path: state for path, state in recorded.items() if is_present(state)}
    if set(scanned) != set(present):
        return False
    return all(state_equal(scanned[path], present[path]) for path in scanned)


def _copy_hub_onto_replica(
    hub: Path,
    replica: Path,
    rel: str,
    *,
    echo_hold: bool = True,
) -> tuple[str, str] | None:
    """Install hub bytes at *rel* onto *replica*, holding different replica bytes first.

    Equal bytes are left in place. A missing projection is copied with no hold.

    Args:
        hub: Managed-project directory.
        replica: Target-project directory.
        rel: Item path relative to each root.
        echo_hold: When True, print the hold warning. Named shell jobs pass
            False and put the hold on apply facts instead.

    Returns:
        Hold clause and slot when replica bytes were held, otherwise None.
    """
    destination = replica / rel
    source = hub / rel
    source_ready = source.exists() or source.is_symlink()
    dest_ready = destination.exists() or destination.is_symlink()
    if dest_ready and source_ready and item_matches(hub, replica, rel):
        return None
    hold: tuple[str, str] | None = None
    if dest_ready and source_ready:
        clause = reason_clause(
            REASON_CREATE_OVERWRITE,
            path=rel,
            replica=replica.as_posix(),
        )
        slot = store_held_copy(
            hub,
            rel_path=Path(rel),
            source=destination,
            replica=replica,
            reason=REASON_CREATE_OVERWRITE,
        )
        hold = (clause, slot.as_posix())
        if echo_hold:
            print(f"WARNING: {clause}", flush=True)
            print(f"Held at {slot.as_posix()}", flush=True)
    copy_projection(source, destination)
    return hold


def _exclude_fact(root: Path, rel: str, *, removing: bool) -> tuple[str, str, str] | None:
    """Return the git-exclude action for *rel* on *root*, or None outside a git repo.

    Args:
        root: Replica root.
        rel: Item path relative to *root*.
        removing: True when the job strips the entry.

    Returns:
        Root, entry name, and action.
    """
    manager = GitExcludeManager(root)
    if not manager.is_git_repo():
        return None
    present = rel in manager.read_entries()
    if removing:
        action = "removed" if present else "not_found"
    else:
        action = "exists" if present else "added"
    return root.as_posix(), rel, action


def _record_exclude(root: Path, rel: str, *, removing: bool, dry_run: bool) -> tuple[str, str, str] | None:
    """Read the git-exclude action and, unless *dry_run*, write it.

    Args:
        root: Replica root.
        rel: Item path relative to *root*.
        removing: True when the job strips the entry.
        dry_run: When True, do not write the exclude file.

    Returns:
        Root, entry name, and action, or None when *root* is not a git repo.
    """
    fact = _exclude_fact(root, rel, removing=removing)
    if fact is None or dry_run:
        return fact
    if removing:
        _remove_git_exclude(root, rel)
    else:
        _add_git_exclude(root, rel)
    return fact


def _add_git_exclude(root: Path, rel: str) -> None:
    """Add *rel* to ``.git/info/exclude`` when *root* is a Git repository.

    Args:
        root: Target-project root that starts projecting *rel*.
        rel: Item path relative to *root*.
    """
    manager = GitExcludeManager(root)
    if not manager.is_git_repo():
        return
    manager.write_entries({rel})


def _remove_git_exclude(root: Path, rel: str) -> None:
    """Remove *rel* from ``.git/info/exclude`` when *root* is a Git repository.

    Args:
        root: Target-project root that stops projecting *rel*.
        rel: Item path relative to *root*.
    """
    manager = GitExcludeManager(root)
    if not manager.is_git_repo():
        return
    manager.remove_entries({rel})


def _remove_path(path: Path) -> None:
    """Remove a file or directory tree if it exists.

    Args:
        path: Path to unlink or rmtree. Item install and remove use this for a
            whole item. A live directory path change uses
            :func:`_remove_directory_node` instead.
    """
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _is_directory_node(path: Path) -> bool:
    """Return whether *path* is a real directory, not a symlink to one."""
    return path.is_dir() and not path.is_symlink()


def _is_directory_state(state: PathState) -> bool:
    """Return whether *state* is a present directory node.

    A directory row has a null hash and no generation. An absent path is not a
    directory row.
    """
    return is_directory_row(state)


def _place_directory_node(destination: Path) -> None:
    """Create the directory node at *destination* without copying children.

    A file or symlink already at *destination* is replaced by the directory.
    An existing directory is left in place, including any children.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        destination.unlink()
    if not destination.is_dir():
        destination.mkdir()


def _remove_directory_node(destination: Path) -> None:
    """Remove the directory node at *destination* and leave children alone.

    Raises:
        OSError: The directory exists and is not empty.
    """
    if destination.is_symlink() or destination.is_file():
        destination.unlink()
    elif destination.is_dir():
        destination.rmdir()


def _path_under_symlink(root: Path, rel: str) -> bool:
    """Return whether *rel* is beneath a symlink inside *root*.

    The symlink node itself is a path. Creates, updates, and deletes of paths
    under it are not, and must not follow the link.

    Args:
        root: Hub or replica directory.
        rel: Path relative to *root*.

    Returns:
        True when an ancestor of *rel* inside *root* is a symlink.
    """
    current = root
    for part in Path(rel).parts[:-1]:
        current = current / part
        if current.is_symlink():
            return True
        if not current.exists():
            return False
    return False


def _remove_changed_path(path: Path, *, root: Path | None = None) -> None:
    """Remove one live path change: a directory node, or a file tree.

    A path under a symlink is left in place, link and target included. A
    non-empty directory stays. Its remaining children are their own path
    changes. ``OSError`` from :func:`_remove_directory_node` is that case.

    Args:
        path: File or directory to remove.
        root: Hub or replica root that contains *path*, when the caller has it.
    """
    if root is not None:
        try:
            rel = path.relative_to(root).as_posix()
        except ValueError:
            rel = ""
        if rel and _path_under_symlink(root, rel):
            return
    if _is_directory_node(path):
        try:
            _remove_directory_node(path)
        except OSError:
            return
        return
    _remove_path(path)


@dataclass
class _Scan:
    """One item-tree walk, including the idle-observe hash memory when this scan has one."""

    root: Path
    scanned: dict[str, PathState]
    stats: ScanStats | None = None
    remembered: dict[tuple[str, str], _RememberedHash] | None = None


def _same_signature(info: os.stat_result, prior: _RememberedHash) -> bool:
    """Return whether *info* is the stat signature stored with *prior*."""
    return (
        info.st_size == prior.size
        and info.st_mtime_ns == prior.mtime_ns
        and info.st_ctime_ns == prior.ctime_ns
        and info.st_ino == prior.ino
    )


def _reuse_digest(scan: _Scan, rel: str, info: os.stat_result) -> str | None:
    """Return the stored SHA-256 when *info* matches and the mtime has settled."""
    if scan.remembered is None:
        return None
    prior = scan.remembered.get((str(scan.root), rel))
    if prior is None or not _same_signature(info, prior):
        return None
    if prior.hashed_at - info.st_mtime < _HASH_RACE_S:
        return None
    return prior.digest


def _store_digest(scan: _Scan, rel: str, info: os.stat_result, digest: str, hashed_at: float) -> None:
    """Remember *digest* and the stat signature that produced it."""
    if scan.remembered is None:
        return
    scan.remembered[(str(scan.root), rel)] = _RememberedHash(
        size=info.st_size,
        mtime_ns=info.st_mtime_ns,
        ctime_ns=info.st_ctime_ns,
        ino=info.st_ino,
        digest=digest,
        hashed_at=hashed_at,
    )


def _lstat(path: Path) -> os.stat_result | None:
    """Return lstat of *path*, or None when pathlib would report it missing."""
    try:
        return os.lstat(path)
    except OSError as error:
        if error.errno in _ABSENT_ERRNOS:
            return None
        raise


def _scan_path(
    root: Path,
    path: Path,
    scanned: dict[str, PathState],
    stats: ScanStats | None = None,
    remembered: dict[tuple[str, str], _RememberedHash] | None = None,
) -> None:
    info = _lstat(path)
    if info is None:
        return
    _scan_stat(_Scan(root, scanned, stats, remembered), path, info)


def _scan_stat(scan: _Scan, path: Path, info: os.stat_result) -> None:
    rel = path.relative_to(scan.root).as_posix()
    if rel == HELD_DIR or rel.startswith(f"{HELD_DIR}/"):
        return
    mode = info.st_mode
    if stat.S_ISLNK(mode):
        scan.scanned[rel] = path_state(True, "symlink:" + os.fsdecode(os.readlink(path)))
        _count_path(scan.stats)
        return
    if stat.S_ISREG(mode):
        reused = _reuse_digest(scan, rel, info)
        if reused is not None:
            scan.scanned[rel] = path_state(True, reused)
            _count_path(scan.stats)
            return
        hashed_at = time.time()
        digest = compute_file_hash(path)
        _store_digest(scan, rel, info, digest, hashed_at)
        scan.scanned[rel] = path_state(True, digest)
        _count_path(scan.stats, files=1, hashed_bytes=info.st_size)
        return
    if stat.S_ISDIR(mode):
        scan.scanned[rel] = path_state(True, None)
        _count_path(scan.stats)
        with os.scandir(path) as directory:
            children = sorted(directory, key=lambda entry: entry.name)
            for entry in children:
                child = Path(entry.path)
                try:
                    child_info = entry.stat(follow_symlinks=False)
                except OSError as error:
                    if error.errno in _ABSENT_ERRNOS:
                        continue
                    raise
                _scan_stat(scan, child, child_info)


def _count_path(stats: ScanStats | None, *, files: int = 0, hashed_bytes: int = 0) -> None:
    if stats is None:
        return
    stats.paths += 1
    stats.files += files
    stats.hashed_bytes += hashed_bytes


type ChangeKind = Literal["create", "update", "delete", "symlink"]


@dataclass(frozen=True)
class PathChange:
    """One not-yet-applied path change from a single source replica (hub or target)."""

    rel: str
    source: Path
    hub: Path
    kind: ChangeKind
    base_present: bool
    base_hash: str | None
    base_gen: int


class LiveSync:
    """Observe item trees, coalesce per (path, source replica), apply at the hub, fan out."""

    def __init__(
        self,
        projects: dict[str, ConfigProject],
        baseline: BaselineTrees,
        *,
        last_seen_from_baseline: bool = False,
    ) -> None:
        """Start observing committed mappings from an existing baseline.

        Args:
            projects: Committed mappings to watch.
            baseline: Last applied hashes and generations. A directory has no
                generation. A missing row means the path is absent.
            last_seen_from_baseline: When True, treat *baseline* as the last
                scan so the first tick queues downtime diffs (update catch-up).
                When False, scan disks now and treat that as already seen.
        """
        self._projects = projects
        self._baseline = normalize_baseline(baseline)
        self._kind_change_rels: set[tuple[str, str]] = set()
        self._unheld_deletes: set[tuple[str, str]] = set()
        self._deleted_rels: set[tuple[str, str]] = set()
        self._mailbox: dict[tuple[str, str], PathChange] = {}
        self._oos: set[tuple[str, str]] = _oos_from_baseline(baseline)
        self._last_source: dict[tuple[str, str], Path] = {}
        self._item_sets = ItemSets()
        self._last_seen: BaselineTrees = {}
        self._watch_roots: list[WatchRoot] = []
        self._rebuild_watch_roots()
        self._remembered: dict[tuple[str, str], _RememberedHash] = {}
        if last_seen_from_baseline:
            self._last_seen = _last_seen_from_baseline(baseline)
        else:
            self._last_seen = self._scan_all(reason="init")

    @property
    def baseline(self) -> BaselineTrees:
        """Return the in-memory baseline trees."""
        return self._baseline

    def mapping_item_names(self) -> MappingItemNames:
        """Return the item names this observer holds for each mapping that declares an item pattern.

        Mappings without an item pattern are absent.

        Returns:
            Names keyed by ``mapping_key(project name, hub path, mapping index)``.
        """
        if self._item_sets.take_stale():
            self._refresh_pattern_items()
        return self._item_sets.pattern_mapping_names()

    @property
    def projects(self) -> dict[str, ConfigProject]:
        """Return the committed mappings this observer is watching."""
        return self._projects

    @property
    def out_of_sync(self) -> tuple[tuple[Path, str], ...]:
        """Return replica/path pairs isolated after a lost update CAS."""
        return tuple((Path(root), rel) for root, rel in sorted(self._oos))

    def tick_except(self, replicas: set[str], reason: str) -> bool:
        """Tick every watch root except *replicas*, then restore the full set.

        Args:
            replicas: Target paths that must not be observed on this tick.
            reason: Why this tick ran.

        Returns:
            Whatever :meth:`tick` returns.
        """
        self._refresh_pattern_items()
        saved = self._watch_roots
        self._watch_roots = [watch for watch in saved if str(watch.root) not in replicas]
        try:
            with self._item_sets.refresh_suspended():
                return self.tick(reason)
        finally:
            self._watch_roots = saved

    def tick(self, reason: str = "idle") -> bool:
        """Re-expand item patterns, observe current trees, then apply pending changes.

        Args:
            reason: Why this tick ran (``idle`` or another caller-supplied label).
                Idle ticks faster than 100ms with no apply are not logged.

        Returns:
            True if any mailbox entry was applied or attempted, or isolation
            state changed (out-of-sync marked or cleared).
        """
        self._refresh_pattern_items()
        started = time.perf_counter()
        self._deleted_rels = set()
        stats = ScanStats()
        before_oos = set(self._oos)
        self.observe(stats)
        applied = False
        if self._mailbox:
            self.apply()
            applied = True
        changed = applied or before_oos != self._oos
        elapsed = duration_ms(started)
        if reason != "idle" or changed or elapsed >= _IDLE_LOG_MS:
            worker_print(
                "live: tick "
                f"reason={reason} roots={len(self._watch_roots)} "
                f"paths={stats.paths} files={stats.files} hashed_bytes={stats.hashed_bytes} "
                f"duration_ms={elapsed} applied={str(changed).lower()}"
            )
        return changed

    def observe(self, stats: ScanStats | None = None) -> None:
        """Queue create, update, delete, or symlink for paths that differ from the last scan.

        Args:
            stats: Optional accumulator for this scan's path/file/byte counts.
        """
        collected = stats if stats is not None else ScanStats()
        for watch in self._watch_roots:
            scanned = _scan_items(watch.root, list(watch.item_names), collected, self._remembered)
            last = self._last_seen.get(str(watch.root), {})
            for rel in set(scanned) | set(last):
                self._queue_diff(
                    watch,
                    rel,
                    old=last.get(rel) or path_state(False, None),
                    new=scanned.get(rel) or path_state(False, None),
                )
            self._last_seen[str(watch.root)] = scanned

    def _queue_diff(self, watch: WatchRoot, rel: str, *, old: PathState, new: PathState) -> None:
        """Queue one path of *watch* whose scanned state *new* differs from last seen *old*.

        Args:
            watch: Hub or replica the path was scanned on.
            rel: Path relative to the watch root.
            old: State at the last scan.
            new: State at this scan.
        """
        if state_equal(old, new):
            return
        if _path_under_symlink(watch.root, rel):
            self._drop_unsnapshotted(watch.root, rel)
            return
        kind = _classify(old, new)
        owner = _owner_hub(watch, rel)
        if self._is_oos(watch.root, rel):
            hub_now = scan_path_state(owner, rel)
            if state_equal(new, hub_now):
                self._clear_oos(watch.root, rel, owner)
                return
            if kind != "delete":
                return
        old_present = is_present(old)
        self._mailbox[(rel, str(watch.root))] = PathChange(
            rel=rel,
            source=watch.root,
            hub=owner,
            kind=kind,
            base_present=old_present,
            base_hash=old.get("hash") if old_present else None,
            base_gen=get_generation(self._baseline, watch.root, rel),
        )

    def adopt_replica_items(self, items: list[tuple[Path, str]]) -> None:
        """Adopt items that only a target holds, as if each had been created on that target.

        The hub receives each item (parent directories included) at generation 1
        and the item is fanned out to the other targets of its mapping. When
        several targets hold the same path, the lowest ``(path, target path)``
        is adopted first. A target whose different bytes lose keeps them and is marked
        out-of-sync ``stale-base``; a target whose bytes equal the hub result is
        not. Every target that declares an adopted item gets its git exclude
        entry. Pairs that no watched target declares are ignored.

        Args:
            items: ``(target project, item name)`` pairs. The hub must lack
                the item, and the target must hold it.
        """
        absent = path_state(False, None)
        queued: list[tuple[Path, str]] = []
        for replica, name in items:
            watch = next(
                (w for w in self._watch_roots if not w.is_hub and w.root == replica and name in w.item_names),
                None,
            )
            if watch is None:
                continue
            seen = self._last_seen.setdefault(str(replica), {})
            for rel, new in scan_items(replica, [name]).items():
                self._queue_diff(watch, rel, old=absent, new=new)
                seen[rel] = new
                queued.append((_owner_hub(watch, rel), rel))
        self.apply()
        for hub, rel in queued:
            self._rejoin_equal_replicas(hub, rel, scan_path_state(hub, rel))
        for name in sorted({name for _replica, name in items}):
            for root in self._replica_roots(name):
                _add_git_exclude(root, name)

    def _rebuild_watch_roots(self) -> None:
        """Recompute mapping units and watch roots from the current mappings."""
        self._watch_roots = self._item_sets.rebuild(self._projects, self._baseline, self._last_seen)

    def _refresh_pattern_items(self) -> None:
        """Re-expand item patterns and swap in new watch roots when an item set changed.

        Mappings with no item pattern are never expanded again, so a literal or
        sync-all config pays nothing here.
        """
        fresh = self._item_sets.refreshed(self._baseline, self._last_seen, self._watch_roots)
        if fresh is None:
            return
        old = {str(watch.root): watch.item_names for watch in self._watch_roots}
        new = {str(watch.root): watch.item_names for watch in fresh}
        self._log_item_changes(old, new)
        for root, names in old.items():
            for name in set(names) - set(new.get(root, ())):
                self._forget_name_state(root, name)
        self._watch_roots = fresh

    def _log_item_changes(self, old: dict[str, tuple[str, ...]], new: dict[str, tuple[str, ...]]) -> None:
        """Print one ``live: items <project> +n -m`` line per managed project whose item set changed."""
        for unit in self._item_sets.units:
            root = str(unit.managed_project_path)
            before = set(old.get(root, ()))
            after = set(new.get(root, ()))
            if before != after:
                print(
                    f"live: items {unit.managed_project_name} +{len(after - before)} -{len(before - after)}", flush=True
                )

    def _forget_name_state(self, root: str, name: str) -> None:
        """Drop per-name runtime state of an item name that left the watch on *root*."""
        covered = (name,)
        self._oos = {key for key in self._oos if not (key[0] == root and rel_in_items(key[1], covered))}
        self._deleted_rels = {
            key for key in self._deleted_rels if not (key[0] == root and rel_in_items(key[1], covered))
        }
        for key in [k for k in self._last_source if k[0] == root and rel_in_items(k[1], covered)]:
            del self._last_source[key]
        for key in [k for k in self._mailbox if k[1] == root and rel_in_items(k[0], covered)]:
            del self._mailbox[key]

    def _sync_pattern_exclude(self, change: PathChange, new_state: PathState) -> None:
        """Add or strip the git exclude entry of a pattern-yielded item on every target of its mapping.

        The entry is added when the item's own path is first created and
        removed when its delete is applied. Literal items are not touched.
        """
        if not self._item_sets.has_patterns:
            return
        present = is_present(new_state)
        if present and not change.base_present:
            removing = False
        elif change.kind == "delete" and not present:
            removing = True
        else:
            return
        for root in self._item_sets.pattern_target_roots(change.hub, change.rel):
            _record_exclude(root, change.rel, removing=removing, dry_run=False)

    def install_item(self, replica: Path, rel: str, *, dry_run: bool = False) -> ApplyFacts:
        """Named item-add: copy *rel* from *replica* onto the hub, fan out, exclude, gen 0.

        Does not drain the mailbox. Colliding replica bytes are held
        ``create-overwrite`` then overwritten. Equal bytes stay. Generation 0
        is the first version observed. Dry-run enumerates the same replicas
        and git-exclude actions and does not write. A dry-run before the yaml
        splice still counts selective mappings of the adopting project.

        Args:
            replica: Adopting replica that already has the bytes.
            rel: Item path relative to the hub and replicas.
            dry_run: When True, return facts without writing disks.

        Returns:
            Fan-out copies, per-replica git-exclude actions, and holds.
        """
        hub = self._hub_for_install(rel)
        others = self._other_replica_roots(replica, rel, pending=dry_run)
        fan_out = tuple(((hub / rel).as_posix(), (other / rel).as_posix()) for other in others)
        holds: list[tuple[str, str]] = []
        if not dry_run:
            with log_duration("create: copy"):
                copy_projection(replica / rel, hub / rel)
            with log_duration("create: fan-out"):
                for other in others:
                    held = _copy_hub_onto_replica(hub, other, rel, echo_hold=False)
                    if held is not None:
                        holds.append(held)
        excludes: list[tuple[str, str, str]] = []
        with log_duration("create: git-exclude"):
            for root in (replica, *others):
                fact = _record_exclude(root, rel, removing=False, dry_run=dry_run)
                if fact is not None:
                    excludes.append(fact)
        if dry_run:
            return ApplyFacts(excludes=tuple(excludes), fan_out=fan_out)
        self._record_item(hub, rel, gen=0)
        self._record_item(replica, rel, gen=0)
        for other in others:
            self._record_item(other, rel, gen=0)
        self._last_source[(str(hub), rel)] = replica
        self._rebuild_watch_roots()
        print(f"live: install {rel} gen 0", flush=True)
        return ApplyFacts(excludes=tuple(excludes), fan_out=fan_out, holds=tuple(holds))

    def seed_item(self, replica: Path, rel: str) -> None:
        """Named install-from-hub: copy *rel* from the hub onto *replica*, exclude, gen 0.

        Does not drain the mailbox. Colliding replica bytes are held
        ``create-overwrite`` then overwritten. Equal bytes stay. A missing
        projection is copied with no hold. Generation 0 is the first version
        observed; an already-recorded hub generation is left unchanged.

        Args:
            replica: Target that should start matching the hub at *rel*.
            rel: Item path relative to the hub and replica.
        """
        hub = self._hub_for_replica(replica, rel)
        with log_duration("seed: copy"):
            _copy_hub_onto_replica(hub, replica, rel)
        with log_duration("seed: git-exclude"):
            _add_git_exclude(replica, rel)
        if not self._item_recorded(hub, rel):
            self._record_item(hub, rel, gen=0)
        self._record_item(replica, rel, gen=0)
        self._last_source.setdefault((str(hub), rel), hub)
        print(f"live: seed {rel} gen 0", flush=True)

    def install_fresh_item(self, replica: Path, rel: str, *, recorded: dict[str, PathState]) -> None:
        """Install one declared item from the hub onto a new target.

        The hub row is already the catch-up result. A hub file is copied, and
        different replica bytes are held ``create-overwrite``. When the hub has
        no file, replica bytes that differ from the recorded hub tree are held
        ``delete-overwrite`` and the projection is removed. Bytes that still
        match that tree are removed with no hold. Git exclude stays because
        the item is still declared. Each path is recorded at that path's hub
        generation, so a directory child does not take the directory node's
        generation. A path the hub baseline has never recorded, and that
        neither side has, stays unrecorded.

        Args:
            replica: New target project.
            rel: Item path relative to the hub and the replica.
            recorded: Hub baseline rows for this item from before the catch-up tick.
        """
        hub = self._hub_for_replica(replica, rel)
        hub_path = hub / rel
        destination = replica / rel
        hub_ready = hub_path.exists() or hub_path.is_symlink()
        dest_ready = destination.exists() or destination.is_symlink()
        _add_git_exclude(replica, rel)
        if hub_ready:
            _copy_hub_onto_replica(hub, replica, rel)
            self._record_installed_paths(replica, hub, rel)
            self._last_source.setdefault((str(hub), rel), hub)
            return
        if dest_ready and not _matches_recorded_item(replica, rel, recorded):
            clause = reason_clause(REASON_DELETE_OVERWRITE, path=rel, replica=replica.as_posix())
            slot = store_held_copy(
                hub,
                rel_path=Path(rel),
                source=destination,
                replica=replica,
                reason=REASON_DELETE_OVERWRITE,
            )
            print(f"WARNING: {clause}", flush=True)
            print(f"Held at {slot.as_posix()}", flush=True)
        elif dest_ready:
            _remove_path(destination)
        if not recorded:
            return
        self._record_installed_paths(replica, hub, rel)
        self._last_source.setdefault((str(hub), rel), hub)

    def restore_item(self, replica: Path, rel: str, *, dry_run: bool = False) -> ApplyFacts:
        """Named restore: delete hub and other replicas' copies; leave *replica*.

        Inverse of :meth:`install_item`. Does not drain the mailbox. A leftover
        symlink at *replica* is replaced with hub bytes before the hub is
        deleted. Git exclude is stripped on every replica that stops projecting
        *rel*, including *replica*. Absence is recorded without incrementing
        generation. Dry-run returns the same facts and does not write.

        Args:
            replica: Requesting replica whose file stays as an unmanaged local file.
            rel: Item path relative to the hub and replicas.
            dry_run: When True, return facts without writing disks.

        Returns:
            Leftover-symlink flag, replica deletes, and git-exclude actions.
        """
        hub = self._hub_for_install(rel)
        source = replica / rel
        leftover = source.is_symlink()
        others = self._other_replica_roots(replica, rel)
        deletes = tuple(
            (other / rel).as_posix() for other in others if (other / rel).exists() or (other / rel).is_symlink()
        )
        if not dry_run and leftover:
            try:
                source.unlink(missing_ok=False)
            except PermissionError:
                return ApplyFacts(
                    leftover_symlink=True,
                    error=f"Permission denied removing symlink at {source}",
                )
            with log_duration("restore: replace"):
                copy_projection(hub / rel, source)
        if not dry_run:
            with log_duration("restore: delete-managed"):
                _remove_path(hub / rel)
            with log_duration("restore: undo-fan-out"):
                for other in others:
                    _remove_path(other / rel)
        excludes: list[tuple[str, str, str]] = []
        with log_duration("restore: git-exclude"):
            for root in (replica, *others):
                fact = _record_exclude(root, rel, removing=True, dry_run=dry_run)
                if fact is not None:
                    excludes.append(fact)
        if dry_run:
            return ApplyFacts(excludes=tuple(excludes), deletes=deletes, leftover_symlink=leftover)
        self._forget_item(hub, rel)
        for other in others:
            self._forget_item(other, rel)
        print(f"live: restore {rel}", flush=True)
        return ApplyFacts(excludes=tuple(excludes), deletes=deletes, leftover_symlink=leftover)

    def remove_item(self, replica: Path, rel: str, *, dry_run: bool = False) -> ApplyFacts:
        """Named remove: delete hub and every projection, including *replica*.

        Does not drain the mailbox. Git exclude is stripped on every replica
        that stops projecting *rel*. Absence is recorded without incrementing
        generation. Dry-run returns the same artifact and exclude facts and
        does not write.

        Args:
            replica: Requesting replica; used to identify sibling projections.
            rel: Item path relative to the hub and replicas.
            dry_run: When True, return facts without writing disks.

        Returns:
            Target artifacts and git-exclude actions.
        """
        hub = self._hub_for_install(rel)
        replicas = self._replica_roots(rel)
        if not any(root.resolve() == replica.resolve() for root in replicas):
            replicas = [replica, *replicas]
        artifacts: list[tuple[str, str | None, bool]] = []
        for root in replicas:
            path = root / rel
            present = path.exists() or path.is_symlink()
            kind: str | None = None
            if present:
                kind = "symlink" if path.is_symlink() else "copy"
            artifacts.append((path.as_posix(), kind, present))
        excludes: list[tuple[str, str, str]] = []
        if not dry_run:
            with log_duration("remove: cleanup-targets"):
                for root in replicas:
                    _remove_path(root / rel)
            with log_duration("remove: delete-managed"):
                _remove_path(hub / rel)
        with log_duration("remove: git-exclude"):
            for root in replicas:
                fact = _record_exclude(root, rel, removing=True, dry_run=dry_run)
                if fact is not None:
                    excludes.append(fact)
        if dry_run:
            return ApplyFacts(excludes=tuple(excludes), artifacts=tuple(artifacts))
        self._forget_item(hub, rel)
        for root in replicas:
            self._forget_item(root, rel)
        print(f"live: remove {rel}", flush=True)
        return ApplyFacts(excludes=tuple(excludes), artifacts=tuple(artifacts))

    def drop_replica(self, replica: Path, rel: str) -> None:
        """Named ingest retract: delete *replica*'s copy of *rel*; keep the hub.

        Does not drain the mailbox. Git exclude is stripped on *replica* only.
        Absence is recorded on *replica* without incrementing generation.

        Args:
            replica: Target that stops projecting *rel*.
            rel: Item path relative to the replica.
        """
        with log_duration("ingest: retract"):
            _remove_path(replica / rel)
            _remove_git_exclude(replica, rel)
        self._forget_item(replica, rel)
        print(f"live: drop-target-replica {rel}", flush=True)

    def apply(self) -> tuple[str, ...]:
        """Apply pending mailbox entries one at a time, first-apply-wins per path.

        Returns:
            Relative paths that were applied, in apply order (duplicates kept
            when several replicas queued the same path).
        """
        applied: list[str] = []
        self._kind_change_rels, self._unheld_deletes = _batch_kind_changes(self._mailbox)
        while self._mailbox:
            key = min(self._mailbox, key=lambda item: _apply_sort_key(self._mailbox[item]))
            change = self._mailbox.pop(key)
            self._apply_one(change)
            applied.append(change.rel)
        if applied:
            self._item_sets.mark_stale()
        return tuple(applied)

    def apply_frozen_mismatches(self) -> tuple[str, ...]:
        """Apply replica paths that match baseline yet differ from hub.

        Update catch-up records a new baseline after apply. A previous start
        that skipped replica-side diffs can leave hub and replica matching
        their own baseline rows while the live copies disagree. Those paths
        are invisible to a baseline-seeded tick. A replica-only create marked
        out-of-sync at hub generation 0 is applied (the create never landed).
        Out-of-sync content conflicts stay isolated until resolve.

        Returns:
            Relative paths applied from this pass, in apply order.
        """
        hub_scans: dict[str, dict[str, PathState]] = {}
        for watch in self._watch_roots:
            if watch.is_hub:
                hub_scans[str(watch.root)] = scan_items(watch.root, list(watch.item_names))
        for watch in self._watch_roots:
            if watch.is_hub:
                continue
            replica_now = scan_items(watch.root, list(watch.item_names))
            hub_rels = {
                rel
                for hub_key, tree in hub_scans.items()
                for rel in tree
                if rel_in_items(rel, watch.item_names) and _owner_hub(watch, rel) == Path(hub_key)
            }
            for rel in set(replica_now) | hub_rels:
                hub = _owner_hub(watch, rel)
                hub_now = hub_scans.get(str(hub), {}).get(rel) or path_state(False, None)
                replica_state = replica_now.get(rel) or path_state(False, None)
                if state_equal(hub_now, replica_state):
                    continue
                hub_present = is_present(hub_now)
                if self._is_oos(watch.root, rel) and (hub_present or (str(hub), rel) in self._deleted_rels):
                    continue
                if not state_equal(hub_now, get_state(self._baseline, hub, rel)):
                    continue
                if not state_equal(replica_state, get_state(self._baseline, watch.root, rel)):
                    continue
                if self._is_oos(watch.root, rel) and not hub_present:
                    self._oos.discard((str(watch.root), rel))
                self._mailbox[(rel, str(watch.root))] = PathChange(
                    rel=rel,
                    source=watch.root,
                    hub=hub,
                    kind=_classify(hub_now, replica_state),
                    base_present=hub_present,
                    base_hash=hub_now.get("hash") if hub_present else None,
                    base_gen=get_generation(self._baseline, hub, rel),
                )
        if not self._mailbox:
            return ()
        return self.apply()

    def resolve(self, rel: str, content: bytes) -> None:
        """Write the confirmed fact as a new hub generation and overwrite every replica of that path.

        Resolve is the exception to live fan-out: out-of-sync replicas of *rel* are
        overwritten too, then out-of-sync is cleared for that path only. Isolated
        replica bytes that did not enter the confirmed fact are not held.

        Args:
            rel: Path relative to the managed project.
            content: Confirmed-fact bytes to write.
        """
        hub = self._hub_for(rel)
        if hub is None:
            raise ValueError(f"no managed project owns {rel}")
        if _path_under_symlink(hub, rel):
            self._drop_unsnapshotted(hub, rel)
            return
        old_hub_gen = get_generation(self._baseline, hub, rel)
        self._write_file(hub / rel, content)
        new_gen = old_hub_gen + 1
        new_hub = scan_path_state(hub, rel)
        self._record(hub, rel, new_hub, new_gen)
        self._last_source[(str(hub), rel)] = hub
        print(f"live: resolve out-of-sync {rel} gen {new_gen}", flush=True)
        self._overwrite_replicas(hub, rel, new_gen)
        self._drop_mailbox(rel)

    def reload(self, projects: dict[str, ConfigProject], baseline: BaselineTrees) -> None:
        """Replace mappings and treat current disks as already seen.

        Args:
            projects: Newly committed mappings.
            baseline: Baseline recorded after the mapping mutation.
        """
        self._projects = projects
        self._baseline = baseline
        self._oos = _oos_from_baseline(baseline)
        self._last_source = {}
        self._last_seen = _last_seen_from_baseline(baseline)
        self._rebuild_watch_roots()
        self._mailbox.clear()

    def replace_projects(self, projects: dict[str, ConfigProject]) -> None:
        """Rebuild watch roots from new mappings without forgetting last-seen.

        Mailbox, last-seen, last-source, and out-of-sync for paths still
        covered by the new mappings stay. Paths that are no longer watched
        are dropped so a later observe does not treat them as deletes.

        Args:
            projects: Newly committed mappings.
        """
        self._projects = projects
        self._rebuild_watch_roots()
        allowed = {str(watch.root): watch.item_names for watch in self._watch_roots}
        self._prune_unwatched(allowed)

    def merge_item_from_trees(self, item_name: str, trees: BaselineTrees) -> None:
        """Fill last-seen and baseline gaps for *item_name* from *trees*.

        Existing live rows are kept. After a mutating shell that wrote disks
        outside LiveSync, persist may scan that item; this records those
        paths only when live does not already have them.

        Args:
            item_name: Declared item relative to the managed project.
            trees: Recorded trees that include a scan of *item_name*.
        """
        for root, paths in trees.items():
            seen = self._last_seen.setdefault(root, {})
            slot = self._baseline.setdefault(root, {})
            for rel, state in paths.items():
                if not rel_in_items(rel, (item_name,)):
                    continue
                if rel not in slot:
                    slot[rel] = dict(state)
                if rel not in seen and is_present(state):
                    seen[rel] = path_state(True, state.get("hash"))

    def _scan_all(self, reason: str) -> BaselineTrees:
        stats = ScanStats()
        trees: BaselineTrees = {}
        with log_duration("live: scan", reason=reason, roots=len(self._watch_roots)) as fields:
            for watch in self._watch_roots:
                trees[str(watch.root)] = _scan_items(watch.root, list(watch.item_names), stats, self._remembered)
            fields["paths"] = stats.paths
            fields["files"] = stats.files
            fields["hashed_bytes"] = stats.hashed_bytes
        return trees

    def _apply_one(self, change: PathChange) -> None:
        if self._drop_if_covered(change):
            return
        if self._join_same_symlink(change):
            return
        if change.source == change.hub:
            self._commit_hub_source(change)
            return
        if self._is_oos(change.source, change.rel) and change.kind != "delete":
            return
        old_hub = scan_path_state(change.hub, change.rel)
        old_hub_gen = get_generation(self._baseline, change.hub, change.rel)
        hold_key = (str(change.hub), change.rel)
        if change.kind == "delete":
            self._hold_before_delete(change, old_hub, old_hub_gen)
            _remove_changed_path(change.hub / change.rel, root=change.hub)
            self._deleted_rels.add((str(change.hub), change.rel))
        else:
            if not state_equal(old_hub, path_state(change.base_present, change.base_hash)):
                winner = self._winning_replica(change.hub, change.rel)
                directory = _is_directory_state(old_hub)
                self._mark_oos(
                    change.source,
                    change.rel,
                    reason=REASON_STALE_BASE,
                    clause=oos_reason_clause(
                        REASON_STALE_BASE,
                        replica=change.source.as_posix(),
                        path=change.rel,
                        gen=None if directory else old_hub_gen,
                        winner=winner.as_posix(),
                    ),
                )
                return
            if hold_key in self._kind_change_rels:
                self._hold_kind_change(change.hub / change.rel, change)
            source = change.source / change.rel
            if not source.exists() and not source.is_symlink():
                return
            if _is_directory_node(source):
                _place_directory_node(change.hub / change.rel)
            else:
                copy_projection(source, change.hub / change.rel)
        new_gen = old_hub_gen + 1
        new_hub = scan_path_state(change.hub, change.rel)
        self._record(change.hub, change.rel, new_hub, new_gen)
        self._record(change.source, change.rel, scan_path_state(change.source, change.rel), new_gen)
        self._oos.discard((str(change.source), change.rel))
        self._last_source[(str(change.hub), change.rel)] = change.source
        print(f"live: {change.kind} {change.rel} gen {new_gen} source={self._source_label(change)}", flush=True)
        self._fan_out(change, old_hub, new_hub, new_gen)
        if change.kind == "symlink":
            self._drop_rows_under(change.hub, change.rel)
            self._drop_rows_under(change.source, change.rel)
        self._rejoin_equal_replicas(change.hub, change.rel, new_hub)
        self._sync_pattern_exclude(change, new_hub)

    def _source_label(self, change: PathChange) -> str:
        """Name the source replica for a log line: ``hub`` or the target path."""
        return "hub" if change.source == change.hub else change.source.as_posix()

    def _commit_hub_source(self, change: PathChange) -> None:
        if _path_under_symlink(change.hub, change.rel):
            self._drop_unsnapshotted(change.hub, change.rel)
            return
        previous = get_state(self._baseline, change.hub, change.rel)
        old_present = is_present(previous)
        old_hub = path_state(old_present, previous.get("hash") if old_present else None)
        if (str(change.hub), change.rel) in self._kind_change_rels:
            self._hold_kind_change(change.hub / change.rel, change)
        new_gen = get_generation(self._baseline, change.hub, change.rel) + 1
        new_hub = scan_path_state(change.hub, change.rel)
        self._record(change.hub, change.rel, new_hub, new_gen)
        if not is_present(new_hub):
            self._deleted_rels.add((str(change.hub), change.rel))
        self._last_source[(str(change.hub), change.rel)] = change.source
        print(f"live: {change.kind} {change.rel} gen {new_gen} source={self._source_label(change)}", flush=True)
        self._fan_out(change, old_hub, new_hub, new_gen)
        if change.kind == "symlink":
            self._drop_rows_under(change.hub, change.rel)
        self._rejoin_equal_replicas(change.hub, change.rel, new_hub)
        self._sync_pattern_exclude(change, new_hub)

    def _drop_if_covered(self, change: PathChange) -> bool:
        """Drop *change* when its path is under a symlink. Return whether it did.

        Args:
            change: Pending path change.

        Returns:
            True when the path is under a symlink on the hub or on the source replica.
        """
        covered = False
        if _path_under_symlink(change.hub, change.rel):
            self._drop_unsnapshotted(change.hub, change.rel)
            covered = True
        if _path_under_symlink(change.source, change.rel):
            self._drop_unsnapshotted(change.source, change.rel)
            covered = True
        return covered

    def _join_same_symlink(self, change: PathChange) -> bool:
        """Record *change* when hub and source replica already show the same symlink.

        A second target replica that reached the same link text does not lose
        compare-and-swap and is not marked out of sync.

        Args:
            change: Symlink path change observed on a source replica.

        Returns:
            True when both sides are that symlink and the change was joined.
        """
        if change.kind != "symlink" or change.source == change.hub:
            return False
        current = scan_path_state(change.hub, change.rel)
        source = scan_path_state(change.source, change.rel)
        if not _is_symlink_state(current) or not state_equal(current, source):
            return False
        gen = get_generation(self._baseline, change.hub, change.rel)
        self._record(change.hub, change.rel, current, gen)
        self._record(change.source, change.rel, source, gen)
        self._oos.discard((str(change.source), change.rel))
        self._drop_rows_under(change.hub, change.rel)
        self._drop_rows_under(change.source, change.rel)
        return True

    def _fan_out(
        self,
        change: PathChange,
        old_hub: PathState,
        new_hub: PathState,
        new_gen: int,
    ) -> None:
        for watch in self._watch_roots:
            if watch.is_hub or watch.root == change.source:
                continue
            if not rel_in_items(change.rel, watch.item_names):
                continue
            if _owner_hub(watch, change.rel) != change.hub:
                continue
            if self._is_oos(watch.root, change.rel):
                continue
            if _path_under_symlink(watch.root, change.rel):
                self._drop_unsnapshotted(watch.root, change.rel)
                continue
            if (change.rel, str(watch.root)) in self._mailbox:
                continue
            disk = scan_path_state(watch.root, change.rel)
            if change.kind == "symlink" and state_equal(disk, new_hub):
                self._record(watch.root, change.rel, new_hub, new_gen)
                self._oos.discard((str(watch.root), change.rel))
                self._drop_rows_under(watch.root, change.rel)
                continue
            if not state_equal(disk, old_hub) and (str(change.hub), change.rel) not in self._kind_change_rels:
                directory = _is_directory_state(old_hub) or _is_directory_state(new_hub)
                self._mark_fan_out_mismatch(watch.root, change.rel, None if directory else new_gen)
                continue
            if not self._write_fan_out(change, old_hub, new_hub, new_gen, watch.root):
                continue
            print(f"live: fan-out {change.rel} gen {new_gen} -> {watch.root.as_posix()}", flush=True)
            self._record(watch.root, change.rel, scan_path_state(watch.root, change.rel), new_gen)
            if change.kind == "symlink":
                self._drop_rows_under(watch.root, change.rel)

    def _write_fan_out(
        self,
        change: PathChange,
        old_hub: PathState,
        new_hub: PathState,
        new_gen: int,
        replica: Path,
    ) -> bool:
        """Write *change* onto *replica*.

        A directory path creates or removes that directory only. Children stay
        on their own path changes.

        Returns:
            False when the replica was marked out-of-sync instead of written.
        """
        destination = replica / change.rel
        if (str(change.hub), change.rel) in self._kind_change_rels:
            self._hold_kind_change(destination, change)
        if is_present(new_hub):
            source = change.hub / change.rel
            if _is_directory_node(source):
                _place_directory_node(destination)
            elif source.exists() or source.is_symlink():
                copy_projection(source, destination)
            else:
                destination.mkdir(parents=True, exist_ok=True)
            return True
        if _is_directory_state(old_hub):
            try:
                _remove_directory_node(destination)
            except OSError:
                self._mark_fan_out_mismatch(replica, change.rel, None)
                return False
            return True
        _remove_path(destination)
        return True

    def _mark_fan_out_mismatch(self, replica: Path, rel: str, gen: int | None) -> None:
        """Exclude *replica* because its disk was not the expected base."""
        self._mark_oos(
            replica,
            rel,
            reason=REASON_FAN_OUT_MISMATCH,
            clause=oos_reason_clause(
                REASON_FAN_OUT_MISMATCH,
                replica=replica.as_posix(),
                path=rel,
                gen=gen,
            ),
        )

    def _hold_before_delete(self, change: PathChange, old_hub: PathState, old_hub_gen: int) -> None:
        """Hold file bytes before a delete when the window or a kind change requires it.

        A directory delete holds nothing. Children dropped because a directory
        became a symlink are not held. A file removed because a directory became
        a file is ``kind-change``.
        """
        hold_key = (str(change.hub), change.rel)
        if hold_key in self._kind_change_rels:
            self._hold_kind_change(change.hub / change.rel, change)
            return
        if hold_key in self._unheld_deletes or _is_directory_state(old_hub):
            return
        if not _delete_allowed(change, old_hub, old_hub_gen):
            self._hold_delete_gap(change)

    def _hold_kind_change(self, source: Path, change: PathChange) -> None:
        """Hold a file's bytes when that path changes between a file and a directory.

        A directory node has no bytes. A symlink is not this hold.
        """
        if not source.is_file() or source.is_symlink():
            return
        clause = reason_clause(REASON_KIND_CHANGE, path=change.rel, replica=str(change.source))
        slot = store_held_copy(
            change.hub,
            rel_path=Path(change.rel),
            source=source,
            replica=change.source,
            reason=REASON_KIND_CHANGE,
        )
        print(f"WARNING: {clause}", flush=True)
        print(f"Held at {slot.as_posix()}", flush=True)

    def _hub_for(self, rel: str) -> Path | None:
        for watch in self._watch_roots:
            if watch.is_hub and rel_in_items(rel, watch.item_names):
                return watch.root
        return None

    def _hub_for_install(self, rel: str) -> Path:
        hub = self._hub_for(rel)
        if hub is not None:
            return hub
        return next(iter(self._projects.values())).managed_project_path

    def _hub_for_replica(self, replica: Path, rel: str) -> Path:
        """Return the managed project that maps *rel* onto *replica*.

        Args:
            replica: Target that should receive hub bytes.
            rel: Item path relative to the hub and replica.

        Returns:
            Hub directory for this replica's mapping of *rel*.
        """
        replica_resolved = replica.resolve()
        for watch in self._watch_roots:
            if watch.is_hub:
                continue
            if watch.root.resolve() != replica_resolved:
                continue
            if rel_in_items(rel, watch.item_names):
                return _owner_hub(watch, rel)
        return self._hub_for_install(rel)

    def _replica_roots(self, rel: str, *, pending_on: Path | None = None) -> list[Path]:
        """Return mapping targets that declare *rel*.

        Args:
            rel: Item path relative to each replica.
            pending_on: Adopting replica whose project's selective mappings
                will gain *rel* on the yaml splice. Dry-run create passes this
                before the splice.

        Returns:
            Unique target roots in first-seen order.
        """
        pending = pending_on.resolve() if pending_on is not None else None
        seen: set[Path] = set()
        roots: list[Path] = []
        for project in self._projects.values():
            project_pending = pending is not None and any(
                target.resolve() == pending for mapping in project.mappings for target in mapping.targets
            )
            for mapping in project.mappings:
                if mapping.subpaths is not None and not _declares(mapping.subpaths, rel) and not project_pending:
                    continue
                for target in mapping.targets:
                    resolved = target.resolve()
                    if resolved in seen:
                        continue
                    seen.add(resolved)
                    roots.append(target)
        return roots

    def _other_replica_roots(self, source: Path, rel: str, *, pending: bool = False) -> list[Path]:
        """Return other mapping targets that declare *rel*.

        Args:
            source: Adopting replica to exclude.
            rel: Item path relative to each replica.
            pending: When True, count selective mappings of *source*'s project
                that do not list *rel* yet.

        Returns:
            Unique target roots in first-seen order.
        """
        source_resolved = source.resolve()
        pending_on = source if pending else None
        return [root for root in self._replica_roots(rel, pending_on=pending_on) if root.resolve() != source_resolved]

    def _forget_item(self, root: Path, item_name: str) -> None:
        """Record absence of *item_name* and nested paths without incrementing generation.

        Args:
            root: Hub or replica whose copy of *item_name* is gone.
            item_name: Declared item relative to *root*.
        """
        slot = self._baseline.get(str(root), {})
        seen = self._last_seen.get(str(root), {})
        rels = [path for path in set(slot) | set(seen) if rel_in_items(path, (item_name,))]
        if item_name not in rels:
            rels.append(item_name)
        for rel in rels:
            gen = get_generation(self._baseline, root, rel)
            self._oos.discard((str(root), rel))
            self._record(root, rel, path_state(False, None), gen)

    def _item_recorded(self, root: Path, item_name: str) -> bool:
        slot = self._baseline.get(str(root), {})
        return any(rel_in_items(rel, (item_name,)) for rel in slot)

    def _record_item(self, root: Path, item_name: str, gen: int) -> None:
        scanned = scan_items(root, [item_name])
        if not scanned:
            self._record(root, item_name, path_state(False, None), gen)
            return
        for rel, state in scanned.items():
            self._record(root, rel, state, gen)

    def _record_installed_paths(self, replica: Path, hub: Path, item_name: str) -> None:
        """Record each path of *item_name* on *replica* at that path's hub generation.

        Present paths take the replica's state after install. An absent path
        the hub already records stays absent at that path's generation,
        including a deleted child. When the hub baseline has no path for the
        item, the replica scan is recorded at generation 0. A path neither
        side has stays unrecorded.

        Args:
            replica: Target that just received the hub result.
            hub: Managed project whose generations are the source.
            item_name: Declared item relative to *hub* and *replica*.
        """
        scanned = scan_items(replica, [item_name])
        hub_slot = self._baseline.get(str(hub), {})
        rels = [rel for rel in hub_slot if rel_in_items(rel, (item_name,))]
        if not rels:
            rels = list(scanned)
        for rel in rels:
            state = scanned.get(rel) or path_state(False, None)
            self._record(replica, rel, state, get_generation(self._baseline, hub, rel))

    def _overwrite_replicas(self, hub: Path, rel: str, new_gen: int) -> None:
        source = hub / rel
        for watch in self._watch_roots:
            if watch.is_hub or watch.root == hub:
                continue
            if not rel_in_items(rel, watch.item_names):
                continue
            if _owner_hub(watch, rel) != hub:
                continue
            destination = watch.root / rel
            if source.exists() or source.is_symlink():
                copy_projection(source, destination)
            else:
                _remove_path(destination)
            self._oos.discard((str(watch.root), rel))
            self._record(watch.root, rel, scan_path_state(watch.root, rel), new_gen)
        for replica_str, oos_rel in list(self._oos):
            if oos_rel == rel:
                self._clear_oos(Path(replica_str), rel, hub)

    def _drop_mailbox(self, rel: str) -> None:
        for key in [item for item in self._mailbox if item[0] == rel]:
            del self._mailbox[key]

    def _prune_unwatched(self, allowed: dict[str, tuple[str, ...]]) -> None:
        """Drop last-seen, baseline, mailbox, last-source, and out-of-sync for unwatched paths.

        Args:
            allowed: Item names still watched, keyed by replica root.
        """
        for store in (self._last_seen, self._baseline):
            for root in list(store):
                names = allowed.get(root)
                if names is None:
                    del store[root]
                    continue
                slot = store[root]
                for rel in [path for path in slot if not rel_in_items(path, names)]:
                    del slot[rel]
        for key in list(self._mailbox):
            rel, replica = key
            names = allowed.get(replica)
            if names is None or not rel_in_items(rel, names):
                del self._mailbox[key]
        for key in list(self._last_source):
            hub, rel = key
            names = allowed.get(hub)
            if names is None or not rel_in_items(rel, names):
                del self._last_source[key]
        for item in list(self._oos):
            replica, rel = item
            names = allowed.get(replica)
            if names is None or not rel_in_items(rel, names):
                self._oos.discard(item)

    def _write_file(self, path: Path, content: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not path.is_file() and not path.is_symlink():
            _remove_path(path)
        path.write_bytes(content)

    def _record(self, root: Path, rel: str, state: PathState, gen: int) -> None:
        slot = self._baseline.setdefault(str(root), {})
        seen = self._last_seen.setdefault(str(root), {})
        if not is_present(state):
            slot.pop(rel, None)
            seen.pop(rel, None)
            return
        digest = state.get("hash")
        slot[rel] = path_state(True, digest, gen)
        seen[rel] = path_state(True, digest)

    def _is_oos(self, replica: Path, rel: str) -> bool:
        return (str(replica), rel) in self._oos

    def _mark_oos(
        self,
        replica: Path,
        rel: str,
        *,
        reason: str,
        clause: str,
    ) -> None:
        self._oos.add((str(replica), rel))
        disk = scan_path_state(replica, rel)
        slot = self._baseline.setdefault(str(replica), {})
        if not is_present(disk):
            slot.pop(rel, None)
            return
        if _is_directory_state(disk):
            state = path_state(True, None, oos=True)
        else:
            state = path_state(True, disk.get("hash"), get_generation(self._baseline, replica, rel), oos=True)
            if not state.get("gen"):
                state.pop("gen", None)
        state["reason"] = reason
        state["clause"] = clause
        slot[rel] = state

    def _winning_replica(self, hub: Path, rel: str) -> Path:
        return self._last_source.get((str(hub), rel), hub)

    def _drop_unsnapshotted(self, root: Path, rel: str) -> None:
        """Remove a baseline row for a path under a symlink.

        The path is not a node. Nothing is written, and no absent row is stored.

        Args:
            root: Hub or replica that still has a row for *rel*.
            rel: Path relative to *root*, beneath a symlink.
        """
        self._oos.discard((str(root), rel))
        self._baseline.get(str(root), {}).pop(rel, None)
        self._last_seen.get(str(root), {}).pop(rel, None)

    def _drop_rows_under(self, root: Path, rel: str) -> None:
        """Drop snapshotted paths beneath *rel* after it became a symlink.

        Args:
            root: Hub or replica whose *rel* node is a symlink.
            rel: Symlink path relative to *root*.
        """
        prefix = f"{rel}/"
        slot = self._baseline.get(str(root), {})
        seen = self._last_seen.get(str(root), {})
        covered = [path for path in set(slot) | set(seen) if path.startswith(prefix)]
        for path in covered:
            self._drop_unsnapshotted(root, path)

    def _clear_oos(self, replica: Path, rel: str, hub: Path) -> None:
        self._oos.discard((str(replica), rel))
        self._record(replica, rel, scan_path_state(replica, rel), get_generation(self._baseline, hub, rel))

    def _rejoin_equal_replicas(self, hub: Path, rel: str, new_hub: PathState) -> None:
        for replica_str, oos_rel in list(self._oos):
            if oos_rel != rel:
                continue
            replica = Path(replica_str)
            if state_equal(scan_path_state(replica, rel), new_hub):
                self._clear_oos(replica, rel, hub)

    def _hold_delete_gap(self, change: PathChange) -> None:
        hub_path = change.hub / change.rel
        if not hub_path.exists() and not hub_path.is_symlink():
            return
        clause = reason_clause(REASON_DELETE_GAP, path=change.rel, replica=str(change.source))
        slot = store_held_copy(
            change.hub,
            rel_path=Path(change.rel),
            source=hub_path,
            replica=change.source,
            reason=REASON_DELETE_GAP,
        )
        print(f"WARNING: {clause}", flush=True)
        print(f"Held at {slot.as_posix()}", flush=True)


def _owner_hub(watch: WatchRoot, rel: str) -> Path:
    """Return the managed project that owns *rel* on this watch root.

    Args:
        watch: Hub or replica watch.
        rel: Path relative to the watch root.

    Returns:
        Hub directory for the unique item that covers *rel*.
    """
    for name in watch.item_names:
        if rel == name or rel.startswith(f"{name}/"):
            return watch.item_hubs[name]
    return watch.root


def _declares(subpaths: list[str], rel: str) -> bool:
    """Return whether a selective mapping declares item *rel*: literal equality or a pattern cover."""
    return any(
        entry == rel or (item_pattern.is_item_pattern(entry) and item_pattern.covers(entry, rel)) for entry in subpaths
    )


def _is_symlink_state(state: PathState) -> bool:
    """Return whether *state* is a symlink node."""
    digest = state.get("hash")
    return is_present(state) and isinstance(digest, str) and digest.startswith("symlink:")


def _classify(old: PathState, new: PathState) -> ChangeKind:
    if _is_symlink_state(new):
        return "symlink"
    old_present = is_present(old)
    new_present = is_present(new)
    if new_present and not old_present:
        return "create"
    if old_present and not new_present:
        return "delete"
    return "update"


def _apply_sort_key(change: PathChange) -> tuple[int, int, str, str]:
    depth = change.rel.count("/")
    kind_rank = 0 if change.kind == "delete" else 1
    depth_rank = -depth if change.kind == "delete" else depth
    return (kind_rank, depth_rank, change.rel, str(change.source))


def _batch_kind_changes(
    mailbox: dict[tuple[str, str], PathChange],
) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    """Return kind-change holds and directory-to-symlink deletes that stay unheld.

    A file becoming a directory holds that file. A directory becoming a file
    holds each file deleted under it in this snapshot. A directory becoming a
    symlink drops those children with no hold.

    Args:
        mailbox: Pending changes for one apply.

    Returns:
        ``(kind_change rels, unheld delete rels)`` keyed by hub path and rel.
    """
    kind_change: set[tuple[str, str]] = set()
    unheld: set[tuple[str, str]] = set()
    changes = list(mailbox.values())
    for change in changes:
        source = change.source / change.rel
        base_directory = change.base_present and change.base_hash is None
        base_file = (
            change.base_present and isinstance(change.base_hash, str) and not change.base_hash.startswith("symlink:")
        )
        prefix = f"{change.rel}/"
        if change.kind == "update" and base_directory and source.is_file() and not source.is_symlink():
            for other in changes:
                if other.hub == change.hub and other.kind == "delete" and other.rel.startswith(prefix):
                    kind_change.add((str(change.hub), other.rel))
        if change.kind == "update" and base_file and _is_directory_node(source):
            kind_change.add((str(change.hub), change.rel))
        if change.kind == "symlink" and base_directory:
            for other in changes:
                if other.hub == change.hub and other.kind == "delete" and other.rel.startswith(prefix):
                    unheld.add((str(change.hub), other.rel))
    return kind_change, unheld


def _delete_allowed(change: PathChange, hub: PathState, hub_gen: int) -> bool:
    if state_equal(hub, path_state(change.base_present, change.base_hash)):
        return True
    return hub_gen - change.base_gen <= DELETE_WINDOW


def _last_seen_from_baseline(baseline: BaselineTrees) -> BaselineTrees:
    seen: BaselineTrees = {}
    for root, paths in baseline.items():
        slot: dict[str, PathState] = {}
        for rel, state in paths.items():
            if is_present(state):
                slot[rel] = path_state(True, state.get("hash"))
        seen[root] = slot
    return seen


def _oos_from_baseline(baseline: BaselineTrees) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for root, paths in baseline.items():
        for rel, state in paths.items():
            if is_out_of_sync(state):
                found.add((root, rel))
    return found
