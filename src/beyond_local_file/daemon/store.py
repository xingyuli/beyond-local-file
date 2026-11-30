"""Mapping snapshot and per-path baseline persisted in the set run directory."""

from __future__ import annotations

import shutil
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from beyond_local_file.configuration_set import ConfigurationSet
from beyond_local_file.model.config import ConfigProject, Mapping

from .log import log_duration
from .pattern_matches import (
    MappingItemNames,
    drop_removed_pattern_projects,
    mapping_item_names_of,
    persist_pattern_matches,
)

SNAPSHOT_NAME = "mapping-snapshot.yml"
BASELINE_NAME = "baseline.yml"
BASELINE_DIR_NAME = "baseline"
FILES_DOCUMENT = "files"

type SnapshotData = dict[str, Any]
type PathState = dict[str, Any]
type BaselineTrees = dict[str, dict[str, PathState]]

REASON_STALE_BASE = "stale-base"
REASON_FAN_OUT_MISMATCH = "fan-out-mismatch"

_baseline_memory: dict[Path, BaselineTrees] = {}


def snapshot_path(config_path: Path) -> Path:
    """Return the mapping-snapshot path in the set run directory.

    Args:
        config_path: Path to the loaded mapping file.

    Returns:
        Path to ``mapping-snapshot.yml``.
    """
    return ConfigurationSet(config_path).run_directory / SNAPSHOT_NAME


def baseline_path(config_path: Path) -> Path:
    """Return the legacy baseline yaml path in the set run directory.

    Args:
        config_path: Path to the loaded mapping file.

    Returns:
        Path to ``baseline.yml``.
    """
    return ConfigurationSet(config_path).run_directory / BASELINE_NAME


def baseline_dir(config_path: Path) -> Path:
    """Return the item-document baseline directory in the set run directory.

    Args:
        config_path: Path to the loaded mapping file.

    Returns:
        Path to ``baseline/``.
    """
    return ConfigurationSet(config_path).run_directory / BASELINE_DIR_NAME


def drop_removed_baseline_projects(config_path: Path, keep: set[str]) -> None:
    """Delete item-document trees and pattern-match entries of managed projects no longer in the set.

    Args:
        config_path: Path to the loaded mapping file.
        keep: Managed project names that still have mappings.
    """
    drop_removed_pattern_projects(config_path, keep)
    root = baseline_dir(config_path)
    if not root.is_dir():
        return
    for child in root.iterdir():
        if child.name in keep:
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink(missing_ok=True)


def snapshot_from_projects(projects: dict[str, ConfigProject]) -> SnapshotData:
    """Serialize committed mappings to a comparable snapshot document.

    Args:
        projects: Loaded or restored config projects.

    Returns:
        Canonical snapshot mapping.
    """
    data: SnapshotData = {}
    for name in sorted(projects):
        project = projects[name]
        data[name] = {
            "managed_project_name": project.managed_project_name,
            "managed_project_path": str(project.managed_project_path),
            "mappings": [
                {
                    "targets": [str(target) for target in mapping.targets],
                    "subpaths": mapping.subpaths,
                }
                for mapping in project.mappings
            ],
        }
    return data


def projects_from_snapshot(data: SnapshotData) -> dict[str, ConfigProject]:
    """Restore config projects from a snapshot document.

    Args:
        data: Canonical snapshot mapping.

    Returns:
        Config projects keyed by managed project name.
    """
    projects: dict[str, ConfigProject] = {}
    for name, raw in data.items():
        mappings = [
            Mapping(
                targets=[Path(target) for target in mapping.get("targets") or []],
                subpaths=mapping.get("subpaths"),
            )
            for mapping in raw.get("mappings") or []
        ]
        projects[name] = ConfigProject(
            managed_project_name=str(raw.get("managed_project_name") or name),
            managed_project_path=Path(raw["managed_project_path"]),
            mappings=mappings,
        )
    return projects


def load_snapshot(config_path: Path) -> dict[str, ConfigProject] | None:
    """Load the mapping snapshot if it exists.

    Args:
        config_path: Path to the loaded config file.

    Returns:
        Restored projects, or None when no snapshot is on disk.
    """
    path = snapshot_path(config_path)
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        return None
    return projects_from_snapshot(data)


def save_snapshot(config_path: Path, projects: dict[str, ConfigProject]) -> None:
    """Write the mapping snapshot for the committed projects.

    Args:
        config_path: Path to the loaded config file.
        projects: Mappings that catch-up used.
    """
    path = snapshot_path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with log_duration("snapshot: write") as fields:
        with open(path, "w", encoding="utf-8") as handle:
            yaml.safe_dump(snapshot_from_projects(projects), handle, default_flow_style=False, sort_keys=True)
        fields["bytes"] = path.stat().st_size


def mappings_equal(left: dict[str, ConfigProject], right: dict[str, ConfigProject]) -> bool:
    """Return whether two project maps encode the same committed mappings.

    Args:
        left: First project map.
        right: Second project map.

    Returns:
        True when the canonical snapshots match.
    """
    return snapshot_from_projects(left) == snapshot_from_projects(right)


def load_baseline(config_path: Path) -> BaselineTrees | None:
    """Load the per-path baseline if it exists.

    Prefers leftover ``baseline.yml`` until a successful document write unlinks
    it. Otherwise reads item documents under ``baseline/``. After a write in
    this process, returns the remembered trees without re-parsing disk.

    Args:
        config_path: Path to the loaded config file.

    Returns:
        Baseline trees keyed by replica root, or None when missing.
    """
    cached = _baseline_memory.get(config_path.resolve())
    if cached is not None:
        return _copy_trees(cached)
    yaml_trees = _load_baseline_yaml(baseline_path(config_path))
    if yaml_trees is not None:
        normalize_baseline(yaml_trees)
        _remember_baseline(config_path, yaml_trees, replace=True)
        return yaml_trees
    doc_trees = _load_baseline_documents(baseline_dir(config_path))
    if doc_trees is not None:
        normalize_baseline(doc_trees)
        _remember_baseline(config_path, doc_trees, replace=True)
    return doc_trees


def save_baseline(
    config_path: Path,
    trees: BaselineTrees,
    projects: dict[str, ConfigProject] | None = None,
    *,
    changed_rels: Iterable[str] | None = None,
    mapping_names: MappingItemNames | None = None,
) -> None:
    """Persist the per-path baseline.

    Absent rows and directory generations are dropped before the write. With
    *projects*, write item documents under ``baseline/<managed-project>/``.
    Without *projects*, write the legacy ``baseline.yml``. *changed_rels* limits
    a document write to items covering those relative paths.

    Args:
        config_path: Path to the loaded config file.
        trees: Baseline trees keyed by replica root.
        projects: Committed mappings that group replica roots into documents.
        changed_rels: Relative paths whose documents should be rewritten. None
            rewrites every item document.
        mapping_names: The live observer's item names per mapping (see
            :func:`mapping_key`). When given, pattern mappings use them instead
            of expanding patterns on disk again; mappings without a key fall
            back to disk discovery.
    """
    normalize_baseline(trees)
    _drop_ancestor_bytes(trees)
    if projects is None:
        _save_baseline_yaml(config_path, trees)
        _remember_baseline(config_path, trees, replace=True)
        return
    _save_baseline_documents(config_path, trees, projects, changed_rels=changed_rels, mapping_names=mapping_names)
    baseline_path(config_path).unlink(missing_ok=True)
    _remember_baseline(config_path, trees, replace=changed_rels is None)
    persist_pattern_matches(config_path, projects, trees, mapping_names)


def _copy_trees(trees: BaselineTrees) -> BaselineTrees:
    return {root: dict(paths) for root, paths in trees.items()}


def _drop_ancestor_bytes(trees: BaselineTrees) -> None:
    """Omit leftover 3-way-merge ancestor bytes from path rows before persist."""
    for paths in trees.values():
        for state in paths.values():
            state.pop("ancestor", None)


def _remember_baseline(config_path: Path, trees: BaselineTrees, *, replace: bool) -> None:
    """Keep the last written or loaded trees for this set in process memory."""
    key = config_path.resolve()
    copied = _copy_trees(trees)
    if replace or key not in _baseline_memory:
        _baseline_memory[key] = copied
        return
    _baseline_memory[key].update(copied)


def is_present(state: PathState | None) -> bool:
    """Return whether *state* is a node stored in the tree.

    A missing row and an explicit absent sentinel are not present. A legacy
    ``present`` flag is honored when a baseline still has one.

    Args:
        state: Baseline path state, or None.

    Returns:
        True when the node is in the tree.
    """
    if not state or state.get("absent"):
        return False
    if "present" in state:
        return bool(state["present"])
    return "hash" in state


def is_directory_row(state: PathState | None) -> bool:
    """Return whether *state* is a directory node.

    Args:
        state: Baseline path state, or None.

    Returns:
        True when the node is present and has no hash.
    """
    return is_present(state) and state is not None and state.get("hash") is None


def normalize_baseline(trees: BaselineTrees) -> BaselineTrees:
    """Drop absent rows and directory generations from *trees*.

    Args:
        trees: Baseline trees, mutated in place.

    Returns:
        The same trees.
    """
    for slot in trees.values():
        for rel in list(slot):
            state = slot[rel]
            if not is_present(state):
                del slot[rel]
                continue
            state.pop("present", None)
            state.pop("absent", None)
            if state.get("hash") is None:
                state.pop("gen", None)
    return trees


def oos_reason_clause(
    reason: str,
    *,
    replica: str,
    path: str,
    gen: int | None,
    winner: str | None = None,
) -> str:
    """Return the human clause for an out-of-sync reason.

    Args:
        reason: Stable out-of-sync reason id.
        replica: Replica that was marked out-of-sync.
        path: Relative path of the item.
        gen: Hub generation at the mark, or None when the node is a directory
            and the clause does not cite a generation.
        winner: Replica whose apply won the compare-and-swap, when *reason* is
            ``stale-base``. Ignored for ``fan-out-mismatch``.

    Returns:
        Text for status, WARNINGs, and the later resolve UI.
    """
    if reason == REASON_STALE_BASE:
        source = winner if winner is not None else replica
        if gen is None:
            return f"update lost compare-and-swap at {path} on {replica} (reason: {reason})"
        return (
            f"update lost compare-and-swap at {path} on {replica}; "
            f"hub generation {gen} from {source} (reason: {reason})"
        )
    if reason == REASON_FAN_OUT_MISMATCH:
        if gen is None:
            return f"fan-out skipped {path} on {replica} (reason: {reason})"
        return f"fan-out skipped {path} on {replica}; disk was not hub generation {gen} (reason: {reason})"
    if gen is None:
        return f"{reason}: {path} on {replica}"
    return f"{reason}: {path} on {replica} gen {gen}"


def path_state(present: bool, digest: str | None, gen: int = 0, oos: bool = False) -> PathState:
    """Build a baseline entry for one path.

    Args:
        present: Whether this snapshotted node is in the tree. A path under a
            symlink is not a node and is not stored.
        digest: File hash, ``symlink:`` plus the link text, or None for a
            directory. Ignored when *present* is False.
        gen: Generation stored on a file or symlink. Omitted for a directory
            and for an absent sentinel.
        oos: Whether this replica is out-of-sync for the path.

    Returns:
        Serialisable path state.
    """
    if not present:
        state: PathState = {"absent": True}
        if oos:
            state["oos"] = True
        return state
    state = {"hash": digest}
    if digest is not None:
        state["gen"] = gen
    if oos:
        state["oos"] = True
    return state


def state_equal(left: PathState | None, right: PathState | None) -> bool:
    """Return whether two path states match.

    Args:
        left: First state, or None for absent.
        right: Second state, or None for absent.

    Returns:
        True when presence and hash match.
    """
    return _normalize_state(left) == _normalize_state(right)


def get_state(trees: BaselineTrees, root: Path, rel: str) -> PathState:
    """Look up a path in a baseline, treating a missing key as absent.

    Args:
        trees: Baseline trees.
        root: Hub or replica root.
        rel: Path relative to *root*.

    Returns:
        Stored or absent path state.
    """
    return trees.get(str(root), {}).get(rel) or path_state(False, None)


def get_generation(trees: BaselineTrees, root: Path, rel: str) -> int:
    """Return the stored generation for a path, or 0 when missing.

    Args:
        trees: Baseline trees.
        root: Hub or replica root.
        rel: Path relative to *root*.

    Returns:
        Integer generation, defaulting to 0.
    """
    return _generation_of(get_state(trees, root, rel))


def is_out_of_sync(state: PathState | None) -> bool:
    """Return whether a path state is marked out-of-sync.

    Args:
        state: Baseline path state, or None.

    Returns:
        True when ``oos`` is set.
    """
    return bool(state and state.get("oos"))


def iter_out_of_sync(trees: BaselineTrees) -> tuple[tuple[Path, str], ...]:
    """Return replica/path pairs marked out-of-sync.

    Args:
        trees: Baseline trees.

    Returns:
        Sorted ``(replica_root, rel)`` pairs.
    """
    entries: list[tuple[Path, str]] = []
    for root, paths in trees.items():
        for rel, state in paths.items():
            if is_out_of_sync(state):
                entries.append((Path(root), rel))
    return tuple(sorted(entries, key=lambda item: (str(item[0]), item[1])))


def _generation_of(state: PathState | None) -> int:
    if not is_present(state) or state is None or state.get("hash") is None:
        return 0
    try:
        return int(state.get("gen") or 0)
    except (TypeError, ValueError):
        return 0


def _normalize_state(state: PathState | None) -> tuple[bool, str | None]:
    if not is_present(state):
        return (False, None)
    assert state is not None
    return (True, state.get("hash"))


def _load_baseline_yaml(path: Path) -> BaselineTrees | None:
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    trees = data.get("trees") if isinstance(data, dict) else None
    if not isinstance(trees, dict) or not trees:
        return None
    return trees


def _load_baseline_documents(root: Path) -> BaselineTrees | None:
    if not root.is_dir():
        return None
    trees: BaselineTrees = {}
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        part = data.get("trees") if isinstance(data, dict) else None
        if not isinstance(part, dict):
            continue
        for replica, paths in part.items():
            if not isinstance(paths, dict):
                continue
            trees.setdefault(str(replica), {}).update(paths)
    return trees or None


def _save_baseline_yaml(config_path: Path, trees: BaselineTrees) -> None:
    path = baseline_path(config_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with log_duration("baseline: write") as fields:
        with open(path, "w", encoding="utf-8") as handle:
            yaml.safe_dump({"trees": trees}, handle, default_flow_style=False, sort_keys=True)
        fields["bytes"] = path.stat().st_size


def _save_baseline_documents(
    config_path: Path,
    trees: BaselineTrees,
    projects: dict[str, ConfigProject],
    changed_rels: Iterable[str] | None = None,
    mapping_names: MappingItemNames | None = None,
) -> None:
    root = baseline_dir(config_path)
    root.mkdir(parents=True, exist_ok=True)
    wanted = None if changed_rels is None else set(changed_rels)
    documents = _resolve_document_path_collisions(
        _item_documents(projects, trees, changed_rels=wanted, mapping_names=mapping_names)
    )
    selected: dict[str, BaselineTrees]
    if wanted is None:
        selected = _merge_documents(documents)
    else:
        selected = _merge_documents(
            (rel, doc_trees) for rel, doc_trees in documents if _document_covers(doc_trees, wanted)
        )
        for item_name in wanted:
            selected.update(_documents_for_existing_item(root, projects, item_name, documents))
            _delete_stale_item_documents(root, projects, item_name, set(selected))
    with log_duration("baseline: write") as fields:
        total_bytes = 0
        for rel, doc_trees in selected.items():
            path = root / rel
            _ensure_document_path(path)
            with open(path, "w", encoding="utf-8") as handle:
                yaml.safe_dump({"trees": doc_trees}, handle, default_flow_style=False, sort_keys=True)
            total_bytes += path.stat().st_size
        fields["bytes"] = total_bytes


def _item_documents(
    projects: dict[str, ConfigProject],
    trees: BaselineTrees,
    changed_rels: set[str] | None = None,
    mapping_names: MappingItemNames | None = None,
) -> list[tuple[str, BaselineTrees]]:
    items_by_project: dict[str, dict[str, Path]] = {}
    for project in projects.values():
        slot = items_by_project.setdefault(project.managed_project_name, {})
        for index, mapping in enumerate(project.mappings):
            for name in mapping_item_names_of(project, index, mapping, mapping_names):
                slot[name] = project.managed_project_path / name
    selected, file_only = _projects_for_documents(projects, items_by_project, changed_rels)
    documents: list[tuple[str, BaselineTrees]] = []
    for project in selected.values():
        items = _items_for_documents(
            items_by_project.get(project.managed_project_name) or {},
            changed_rels,
            file_only=file_only,
        )
        roots = [str(project.managed_project_path)]
        roots.extend(str(target) for mapping in project.mappings for target in mapping.targets)
        buckets: dict[str, BaselineTrees] = {}
        for name, path in items.items():
            _bucket_item(name, path, roots, trees, buckets)
        for doc_rel, doc_trees in sorted(buckets.items()):
            documents.append((f"{project.managed_project_name}/{doc_rel}", doc_trees))
    return documents


def _projects_for_documents(
    projects: dict[str, ConfigProject],
    items_by_project: dict[str, dict[str, Path]],
    changed_rels: set[str] | None,
) -> tuple[dict[str, ConfigProject], bool]:
    if changed_rels is None:
        return projects, False
    covering = {
        key: project
        for key, project in projects.items()
        if _project_covers_changes(set(items_by_project.get(project.managed_project_name, {})), changed_rels)
    }
    if covering:
        return covering, False
    return projects, True


def _items_for_documents(
    items: dict[str, Path],
    changed_rels: set[str] | None,
    *,
    file_only: bool,
) -> dict[str, Path]:
    if file_only:
        return {name: path for name, path in items.items() if not _is_directory_item(path)}
    if changed_rels is None:
        return items
    return {
        name: path
        for name, path in items.items()
        if not _is_directory_item(path) or _project_covers_changes({name}, changed_rels)
    }


def _bucket_item(
    name: str,
    path: Path,
    roots: list[str],
    trees: BaselineTrees,
    buckets: dict[str, BaselineTrees],
) -> None:
    is_dir = _is_directory_item(path)
    for root in roots:
        slot = trees.get(root) or {}
        if not is_dir:
            state = slot.get(name)
            if state is not None:
                buckets.setdefault(FILES_DOCUMENT, {}).setdefault(root, {})[name] = state
            continue
        prefix = f"{name}/"
        for rel, state in slot.items():
            if rel != name and not rel.startswith(prefix):
                continue
            doc_rel = _document_rel(name, is_dir, rel, trees, roots)
            buckets.setdefault(doc_rel, {}).setdefault(root, {})[rel] = state


def _project_covers_changes(item_names: set[str], changed_rels: set[str]) -> bool:
    return any(
        rel == name or rel.startswith(f"{name}/") or name.startswith(f"{rel}/")
        for name in item_names
        for rel in changed_rels
    )


def _resolve_document_path_collisions(
    documents: list[tuple[str, BaselineTrees]],
) -> list[tuple[str, BaselineTrees]]:
    """Store a child-subtree file at ``<child>/files`` when a nested document needs that path as a directory."""
    rels = [rel for rel, _ in documents]
    deepen = {rel for rel in rels if any(other.startswith(f"{rel}/") for other in rels if other != rel)}
    resolved: list[tuple[str, BaselineTrees]] = []
    for rel, doc_trees in documents:
        path = f"{rel}/{FILES_DOCUMENT}" if rel in deepen else rel
        resolved.append((path, doc_trees))
    return resolved


def _merge_documents(documents: Iterable[tuple[str, BaselineTrees]]) -> dict[str, BaselineTrees]:
    """Combine document tuples, merging trees when two items share a path."""
    selected: dict[str, BaselineTrees] = {}
    for rel, doc_trees in documents:
        if rel in selected:
            selected[rel] = _merge_document_trees(selected[rel], doc_trees)
        else:
            selected[rel] = doc_trees
    return selected


def _merge_document_trees(left: BaselineTrees, right: BaselineTrees) -> BaselineTrees:
    merged: BaselineTrees = {root: dict(paths) for root, paths in left.items()}
    for root, paths in right.items():
        merged.setdefault(root, {}).update(paths)
    return merged


def _ensure_document_path(path: Path) -> None:
    """Create parent directories, replacing leftover files that block a nested document."""
    for parent in path.parents:
        if parent.is_file():
            parent.unlink()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_dir():
        shutil.rmtree(path)


def _document_rel(
    item_name: str,
    item_is_dir: bool,
    rel: str,
    trees: BaselineTrees,
    roots: list[str],
) -> str:
    if not item_is_dir:
        return FILES_DOCUMENT
    prefix = f"{item_name}/"
    if rel == item_name or not rel.startswith(prefix):
        return f"{item_name}/{FILES_DOCUMENT}"
    child = rel[len(prefix) :].split("/", 1)[0]
    child_rel = f"{item_name}/{child}"
    if _child_is_directory(trees, roots, child_rel):
        return child_rel
    return f"{item_name}/{FILES_DOCUMENT}"


def _child_is_directory(trees: BaselineTrees, roots: list[str], child_rel: str) -> bool:
    descendant = f"{child_rel}/"
    for root in roots:
        slot = trees.get(root) or {}
        state = slot.get(child_rel)
        if is_directory_row(state):
            return True
        if any(path.startswith(descendant) for path in slot):
            return True
    return False


def _documents_for_existing_item(
    root: Path,
    projects: dict[str, ConfigProject],
    item_name: str,
    documents: list[tuple[str, BaselineTrees]],
) -> dict[str, BaselineTrees]:
    new_docs = _merge_documents(documents)
    selected: dict[str, BaselineTrees] = {}
    for project in projects.values():
        name = project.managed_project_name
        item_dir = root / name / item_name
        files_rel = f"{name}/{FILES_DOCUMENT}"
        if item_dir.is_dir():
            for path in item_dir.rglob("*"):
                if not path.is_file():
                    continue
                rel = path.relative_to(root).as_posix()
                if rel in new_docs:
                    selected[rel] = new_docs[rel]
        elif files_rel in new_docs:
            selected[files_rel] = new_docs[files_rel]
    return selected


def _delete_stale_item_documents(
    root: Path,
    projects: dict[str, ConfigProject],
    item_name: str,
    written: set[str],
) -> None:
    for project in projects.values():
        item_dir = root / project.managed_project_name / item_name
        if not item_dir.is_dir():
            continue
        for path in list(item_dir.rglob("*")):
            if path.is_file() and path.relative_to(root).as_posix() not in written:
                path.unlink(missing_ok=True)
        for path in sorted((p for p in item_dir.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
            if not any(path.iterdir()):
                path.rmdir()
        if item_dir.is_dir() and not any(item_dir.iterdir()):
            item_dir.rmdir()


def _document_covers(doc_trees: BaselineTrees, changed_rels: set[str]) -> bool:
    for replica in doc_trees.values():
        for path in replica:
            if path in changed_rels:
                return True
            if any(path.startswith(f"{rel}/") or rel.startswith(f"{path}/") for rel in changed_rels):
                return True
    return False


def _is_directory_item(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()
