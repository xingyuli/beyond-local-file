"""Dispatch shell requests to copy-only operations inside the daemon."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from beyond_local_file.configuration_set import ConfigurationSet
from beyond_local_file.contribution import pattern_overlap_error, pattern_supply_error
from beyond_local_file.git_manager import GitExcludeManager
from beyond_local_file.managed import managed_answer
from beyond_local_file.model.config import ConfigProject
from beyond_local_file.operations.link_check import check
from beyond_local_file.operations.remove import RemoveOperation
from beyond_local_file.operations.result import (
    CheckResult,
    CreateResult,
    FailedResult,
    RemoveResult,
    RestoreResult,
    to_ipc,
)
from beyond_local_file.operations.revlink import (
    CreateOperation,
    RestoreOperation,
    RevlinkContext,
)
from beyond_local_file.options import OutputFormat
from beyond_local_file.project_processor import (
    RevlinkResolveError,
    resolve_revlink_context,
)

from .catchup import record_baseline, record_item_baseline
from .ingest import commit_reload
from .ipc import ProgressCallback, Request, Response, format_status_line
from .live import ApplyFacts, LiveSync
from .log import log_duration, note_persist_ms
from .store import BaselineTrees, load_baseline, load_snapshot, save_baseline, save_snapshot


def handle_request(
    config_path: Path,
    request: Request,
    on_progress: ProgressCallback | None = None,
    previous_trees: BaselineTrees | None = None,
    live: LiveSync | None = None,
) -> Response:
    """Run one daemon request and return its IPC envelope.

    Args:
        config_path: Path to the loaded config file.
        request: JSON request from a shell.
        on_progress: Optional callback for streamed status lines.
        previous_trees: In-memory baseline to keep when persisting a mutating
            shell. When omitted, persist loads the on-disk baseline.
        live: Worker-unit observer. Create splices yaml then names item-add
            on this LiveSync. Restore and remove name the disk job then splice
            the yaml drop. When omitted, mutating shells build a throwaway observer.

    Returns:
        A check, create, restore, remove, reload, or failed envelope.
    """
    op = request.get("op")
    created: dict[str, LiveSync] = {}
    if live is not None:
        created["live"] = live
    if op == "check":
        return _handle_check(config_path, request, on_progress)
    if op == "create":
        return _handle_create(config_path, request, created, on_progress, previous_trees)
    if op == "restore":
        return _handle_restore(config_path, request, created, on_progress, previous_trees)
    if op == "remove":
        return _handle_remove(config_path, request, created, on_progress, previous_trees)
    if op == "reload":
        return _handle_reload(config_path, request)
    return to_ipc(FailedResult(1, (f"Error: unknown daemon operation {op!r}",)))


def _handle_reload(config_path: Path, request: Request) -> Response:
    return to_ipc(commit_reload(config_path, confirmed=bool(request.get("confirmed"))))


def handle_managed(projects: dict[str, ConfigProject], request: Request) -> Response:
    """Answer a ``managed`` request from the daemon's in-memory mappings.

    Args:
        projects: Mappings the worker units hold right now.
        request: Shell request carrying the normalized absolute ``path``.

    Returns:
        A ``managed`` envelope whose ``document`` is the JSON answer.
    """
    document = managed_answer(projects, Path(str(request.get("path") or "")))
    return {"exit_code": 0, "kind": "managed", "document": document}


def _handle_check(
    config_path: Path,
    request: Request,
    on_progress: ProgressCallback | None = None,
) -> Response:
    projects = load_snapshot(config_path)
    if projects is None:
        projects = ConfigurationSet(config_path).projects()
    extra_exclude = bool(request.get("extra_exclude"))
    output_format = OutputFormat(str(request.get("output_format") or OutputFormat.TABLE))
    project_name = request.get("project_name")
    if project_name:
        projects = {key: project for key, project in projects.items() if project.managed_project_name == project_name}
        if not projects:
            return to_ipc(
                CheckResult(
                    exit_code=1,
                    extra_exclude=extra_exclude,
                    output_format=output_format,
                    rows=(),
                    not_found=f"Project '{project_name}' not found in config",
                )
            )

    def emit_item(index: int, total: int, item: str) -> None:
        if on_progress is None:
            return
        on_progress(format_status_line("Checking", index, total, item))

    return to_ipc(
        check(
            projects,
            load_baseline(config_path),
            extra_exclude=extra_exclude,
            output_format=output_format,
            on_progress=emit_item,
        )
    )


def _handle_create(  # noqa: PLR0911 -- each failed resolve returns before the job
    config_path: Path,
    request: Request,
    created: dict[str, LiveSync],
    on_progress: ProgressCallback | None,
    previous_trees: BaselineTrees | None,
) -> Response:
    cwd, path = _cwd_and_path(request)
    source = Path(path)
    source = source if source.is_absolute() else cwd / source
    source = source.resolve()
    rel_path = _rel_path_or_error(source, cwd, path)
    if isinstance(rel_path, FailedResult):
        return to_ipc(rel_path)
    project_name = request.get("project_name")
    context = _resolve_context(
        config_path,
        cwd,
        project_name=str(project_name) if project_name else None,
    )
    if isinstance(context, FailedResult):
        return to_ipc(context)
    rejected = _pattern_rejection(config_path, cwd, rel_path, pattern_overlap_error)
    if rejected is not None:
        return to_ipc(rejected)
    dry_run = bool(request.get("dry_run"))
    dest_root = context.managed_project_path
    if dest_root is None:
        return to_ipc(FailedResult(1, ("Error: managed project path is missing",)))
    result = CreateOperation(
        source=source,
        dest_root=dest_root,
        rel_path=rel_path,
        dry_run=dry_run,
        force=bool(request.get("force")),
        context=context,
    ).run()
    if result.exit_code != 0 or result.already_managed is not None:
        return to_ipc(result)
    observer = _require_live(created)
    if isinstance(observer, FailedResult):
        return to_ipc(observer)
    if not dry_run:
        _replace_project(config_path, observer, context)
    facts = observer.install_item(cwd, rel_path.as_posix(), dry_run=dry_run)
    result = _merge_create(result, facts)
    if dry_run:
        return to_ipc(result)
    warning = _try_persist(config_path, request, created, on_progress, previous_trees)
    if warning is not None:
        result = replace(result, persist_warning=warning)
    return to_ipc(result)


def _handle_restore(  # noqa: PLR0911 -- each failed resolve returns before the job
    config_path: Path,
    request: Request,
    created: dict[str, LiveSync],
    on_progress: ProgressCallback | None,
    previous_trees: BaselineTrees | None,
) -> Response:
    cwd, path = _cwd_and_path(request)
    source = (cwd / path).absolute()
    rel_path = _rel_path_or_error(source, cwd, path)
    if isinstance(rel_path, FailedResult):
        return to_ipc(rel_path)
    context = _resolve_context(config_path, cwd, rel_path=rel_path)
    if isinstance(context, FailedResult):
        return to_ipc(context)
    rejected = _pattern_rejection(config_path, cwd, rel_path, pattern_supply_error)
    if rejected is not None:
        return to_ipc(rejected)
    dest_root = context.managed_project_path
    if dest_root is None:
        return to_ipc(FailedResult(1, ("Error: managed project path is missing",)))
    dry_run = bool(request.get("dry_run"))
    operation = RestoreOperation(
        source=source,
        dest_root=dest_root,
        rel_path=rel_path,
        dry_run=dry_run,
        context=context,
    )
    result = operation.run()
    if result.exit_code != 0:
        return to_ipc(result)
    observer = _require_live(created)
    if isinstance(observer, FailedResult):
        return to_ipc(observer)
    if not dry_run:
        _replace_project(config_path, observer, context)
    facts = observer.restore_item(cwd, rel_path.as_posix(), dry_run=dry_run)
    if facts.error is not None:
        return to_ipc(replace(result, exit_code=1, errors=(facts.error,), leftover_symlink=True))
    result = _merge_restore(result, facts)
    if dry_run:
        return to_ipc(result)
    result = operation.drop_mapping(result)
    _replace_after_mapping_drop(config_path, created, context)
    warning = _try_persist(config_path, request, created, on_progress, previous_trees)
    if warning is not None:
        result = replace(result, persist_warning=warning)
    return to_ipc(result)


def _handle_remove(  # noqa: PLR0911 -- each failed resolve returns before the job
    config_path: Path,
    request: Request,
    created: dict[str, LiveSync],
    on_progress: ProgressCallback | None,
    previous_trees: BaselineTrees | None,
) -> Response:
    cwd, path = _cwd_and_path(request)
    candidate = Path(path)
    candidate = candidate if candidate.is_absolute() else cwd / candidate
    source = Path(os.path.normpath(candidate))
    rel_path = _rel_path_or_error(source, cwd, path)
    if isinstance(rel_path, FailedResult):
        return to_ipc(rel_path)
    context = _resolve_context(config_path, cwd, rel_path=rel_path)
    if isinstance(context, FailedResult):
        return to_ipc(context)
    rejected = _pattern_rejection(config_path, cwd, rel_path, pattern_supply_error)
    if rejected is not None:
        return to_ipc(rejected)
    dry_run = bool(request.get("dry_run"))
    operation = RemoveOperation(
        source=source,
        rel_path=rel_path,
        dry_run=dry_run,
        force=bool(request.get("force")),
        context=context,
    )
    result = operation.run()
    if result.exit_code != 0:
        return to_ipc(result)
    observer = _require_live(created)
    if isinstance(observer, FailedResult):
        return to_ipc(observer)
    if not dry_run:
        _replace_project(config_path, observer, context)
    facts = observer.remove_item(cwd, rel_path.as_posix(), dry_run=dry_run)
    result = _merge_remove(result, facts)
    if dry_run:
        return to_ipc(result)
    result = operation.drop_mapping(result)
    if result.exit_code != 0:
        return to_ipc(result)
    _replace_after_mapping_drop(config_path, created, context)
    warning = _try_persist(config_path, request, created, on_progress, previous_trees)
    if warning is not None:
        result = replace(result, persist_warning=warning)
    return to_ipc(result)


def _cwd_and_path(request: Request) -> tuple[Path, str]:
    cwd = Path(str(request.get("cwd") or "")).resolve()
    path = str(request.get("path") or "")
    return cwd, path


def _rel_path_or_error(source: Path, cwd: Path, path: str) -> Path | FailedResult:
    try:
        return source.relative_to(cwd)
    except ValueError:
        return FailedResult(1, (f"Error: PATH must be inside the current directory: {path}",))


def _resolve_context(
    config_path: Path,
    cwd: Path,
    *,
    project_name: str | None = None,
    rel_path: str | Path | None = None,
) -> RevlinkContext | FailedResult:
    result = resolve_revlink_context(
        str(config_path),
        cwd,
        project_name=project_name,
        rel_path=rel_path,
    )
    if isinstance(result, RevlinkResolveError):
        lines = () if result.message is None else (result.message,)
        return FailedResult(result.exit_code, lines)
    return result


def _pattern_rejection(
    config_path: Path,
    cwd: Path,
    rel_path: Path,
    check: Callable[[dict[str, ConfigProject], Path, str], str | None],
) -> FailedResult | None:
    """Refuse a path an item pattern already owns, judged on every contributor of *cwd*.

    Args:
        config_path: Path to the loaded config file.
        cwd: Target directory the request came from.
        rel_path: Requested path relative to *cwd*.
        check: ``pattern_overlap_error`` for create, ``pattern_supply_error`` for restore and remove.

    Returns:
        A failed result carrying the rejection, or ``None`` when the path may proceed.
    """
    message = check(ConfigurationSet(config_path).projects(), cwd, rel_path.as_posix())
    return None if message is None else FailedResult(1, (message,))


def _try_persist(
    config_path: Path,
    request: Request,
    created: dict[str, LiveSync],
    on_progress: ProgressCallback | None,
    previous_trees: BaselineTrees | None,
) -> str | None:
    try:
        if on_progress is not None:
            on_progress("Writing baseline …")
        changed_rel = request.get("path")
        rel = str(changed_rel) if changed_rel else None
        observer = created.get("live")
        if observer is not None:
            _persist_live_state(config_path, observer, changed_rel=rel)
        else:
            _persist_committed_state(
                config_path,
                changed_rel=rel,
                previous=previous_trees,
            )
    except Exception as error:
        return str(error)
    return None


def _require_live(created: dict[str, LiveSync]) -> LiveSync | FailedResult:
    """Return the worker LiveSync.

    Args:
        created: Handler-scoped slot filled by the worker.

    Returns:
        The worker observer, or a failed result when the worker omitted one.
    """
    observer = created.get("live")
    if observer is None:
        return FailedResult(1, ("Error: live observer is missing",))
    return observer


def _replace_project(config_path: Path, observer: LiveSync, context: RevlinkContext) -> None:
    """Reload this managed project's mappings onto *observer* after a yaml splice.

    Args:
        config_path: Path to the loaded config file.
        observer: Worker LiveSync.
        context: Resolved project for this request.
    """
    projects = ConfigurationSet(config_path).projects()
    subset = {key: project for key, project in projects.items() if project.managed_project_name == context.project_name}
    if subset:
        observer.replace_projects(subset)


def _merge_create(result: CreateResult, facts: ApplyFacts) -> CreateResult:
    """Attach install facts to a validated create result."""
    excludes = tuple(
        (root, name, "added" if action == "added" else "exists") for root, name, action in facts.excludes
    )
    return replace(result, git_excludes=excludes, fan_out=facts.fan_out, holds=facts.holds)


def _merge_restore(result: RestoreResult, facts: ApplyFacts) -> RestoreResult:
    """Attach restore facts to a validated restore result."""
    excludes = tuple(
        (name, "removed" if action == "removed" else "not_found") for _root, name, action in facts.excludes
    )
    return replace(
        result,
        leftover_symlink=facts.leftover_symlink,
        replica_deletes=facts.deletes,
        git_excludes=excludes,
        holds=facts.holds,
    )


def _merge_remove(result: RemoveResult, facts: ApplyFacts) -> RemoveResult:
    """Attach remove facts to a validated remove result."""
    artifacts = tuple(
        (path, None if kind is None else ("copy" if kind == "copy" else "symlink"), present)
        for path, kind, present in facts.artifacts
    )
    excludes = tuple(
        (name, GitExcludeManager(Path(root)).exclude_file.as_posix(), action == "removed")
        for root, name, action in facts.excludes
    )
    return replace(result, artifacts=artifacts, excludes=excludes, holds=facts.holds)


def _replace_after_mapping_drop(
    config_path: Path,
    created: dict[str, LiveSync],
    context: RevlinkContext,
) -> int:
    """Rebuild watch roots after restore/remove spliced the mapping yaml drop.

    Args:
        config_path: Path to the loaded config file.
        created: Handler-scoped LiveSync slot.
        context: Resolved project for this request.

    Returns:
        Zero after watch roots match the new mappings.
    """
    observer = created.get("live")
    if observer is None:
        return 0
    projects = ConfigurationSet(config_path).projects()
    subset = {key: project for key, project in projects.items() if project.managed_project_name == context.project_name}
    if subset:
        observer.replace_projects(subset)
    return 0


def _persist_live_state(config_path: Path, live: LiveSync, changed_rel: str | None) -> None:
    """Persist snapshot and LiveSync baseline after a named mutating job."""
    with log_duration("persist: done") as fields:
        projects = ConfigurationSet(config_path).projects()
        save_snapshot(config_path, projects)
        rels = [changed_rel] if changed_rel else None
        save_baseline(config_path, live.baseline, projects, changed_rels=rels, mapping_names=live.mapping_item_names())
    elapsed = fields.get("duration_ms")
    if isinstance(elapsed, int):
        note_persist_ms(elapsed)


def _persist_committed_state(
    config_path: Path,
    changed_rel: str | None = None,
    previous: BaselineTrees | None = None,
) -> None:
    with log_duration("persist: done") as fields:
        projects = ConfigurationSet(config_path).projects()
        save_snapshot(config_path, projects)
        if previous is None:
            previous = load_baseline(config_path)
        if changed_rel:
            trees = record_item_baseline(projects, previous, changed_rel)
            save_baseline(config_path, trees, projects, changed_rels=[changed_rel])
        else:
            trees = record_baseline(projects, previous)
            save_baseline(config_path, trees, projects)
    elapsed = fields.get("duration_ms")
    if isinstance(elapsed, int):
        note_persist_ms(elapsed)
