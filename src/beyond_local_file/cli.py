"""CLI tool for managing links between project directories and target locations.

This tool provides commands to synchronize physical copies of managed items
and check their status, with automatic Git exclude file management.
"""

import json
import os
import sys
from contextlib import redirect_stdout, suppress
from pathlib import Path
from typing import Any

import click

from . import __version__
from .completion import complete_project_names
from .configuration_set import ConfigError, ConfigurationSet, configuration_set_for_shell
from .contribution import contribution_owner, pattern_overlap_error, projects_targeting
from .daemon.client import call_daemon, call_managed, call_pattern_add, shell_wants_screen
from .daemon.ipc import PatternAddPhase
from .daemon.screen import ScreenSkip, hub_choice_question
from .managed import MANAGED_SCHEMA
from .operations.daemon import (
    follow_blf_logs,
    follow_daemon_logs,
    reload_daemon,
    start_daemon,
    status_daemon,
    stop_daemon,
)
from .operations.notice import run_notice_check
from .operations.upgrade import run_upgrade
from .options import OutputFormat


def _configure_windows_console_encoding() -> None:
    """Use UTF-8 for stdout/stderr so Rich and Unicode status glyphs render on Windows."""
    if os.name != "nt":
        return
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with suppress(OSError, ValueError):
            reconfigure(encoding="utf-8")


_RUN_ANYWHERE = "Run anywhere"
_RUN_IN_TARGET_PROJECT = "Run inside a target project"

# Root ``--help`` sections, in display order. A command missing here still
# appears, under a trailing "Other commands" section, so it is never hidden.
_COMMAND_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (_RUN_ANYWHERE, ("daemon", "link", "logs", "managed", "pattern", "debug", "upgrade")),
    (_RUN_IN_TARGET_PROJECT, ("revlink", "remove")),
)


class SectionedGroup(click.Group):
    """Click group whose ``--help`` lists commands by where they are run."""

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        """Write the command list as titled sections.

        Args:
            ctx: Active Click context.
            formatter: Help formatter receiving the sections.
        """
        sections = [(title, list(names)) for title, names in _COMMAND_SECTIONS]
        placed = _sectioned_names()
        sections.append(("Other commands", [name for name in self.list_commands(ctx) if name not in placed]))
        for title, names in sections:
            rows = self._help_rows(ctx, formatter, names)
            if rows:
                with formatter.section(title):
                    formatter.write_dl(rows)

    def _help_rows(
        self,
        ctx: click.Context,
        formatter: click.HelpFormatter,
        names: list[str],
    ) -> list[tuple[str, str]]:
        """Return ``(name, short help)`` rows for the visible commands in *names*."""
        commands = [(name, self.get_command(ctx, name)) for name in names]
        visible = [(name, command) for name, command in commands if command is not None and not command.hidden]
        if not visible:
            return []
        limit = formatter.width - 6 - max(len(name) for name, _ in visible)
        return [(name, command.get_short_help_str(limit)) for name, command in visible]


def _sectioned_names() -> set[str]:
    """Return every command name placed in a titled section."""
    return {name for _, names in _COMMAND_SECTIONS for name in names}


@click.group(cls=SectionedGroup)
@click.version_option(version=__version__, prog_name="beyond-local-file")
@click.option(
    "-c",
    "--config",
    default=None,
    help="Path to config file",
)
@click.pass_context
def cli(ctx, config):
    """Manage links between project directories and target locations."""
    _configure_windows_console_encoding()
    ctx.ensure_object(dict)
    ctx.obj["config"] = config


@cli.group()
def link():
    """Link management commands (physical copies of managed items)."""
    pass


@link.command()
@click.argument("project_name", required=False, shell_complete=complete_project_names)
@click.option("--extra-exclude", is_flag=True, help="Show extra entries in git exclude file")
@click.option(
    "--format",
    "output_format",
    type=click.Choice([f.value for f in OutputFormat]),
    default=OutputFormat.TABLE.value,
    show_default=True,
    help="Output format: table (compact) or verbose (detailed per-project).",
)
@click.pass_context
def check(ctx, project_name, extra_exclude, output_format):
    """Check link status and Git exclude configuration.

    Displays the daemon's view of copy projections and Git exclude entries
    for each project and target location.
    """
    _call_daemon(
        ctx,
        {
            "op": "check",
            "project_name": project_name,
            "extra_exclude": extra_exclude,
            "output_format": output_format,
        },
    )


@cli.group()
def debug():
    """Exercise one mechanism and report whether it worked.

    A probe does not read or change the configuration set, and it does not
    need the daemon.
    """


@debug.command("notice")
@click.pass_context
def debug_notice(ctx):
    """Send one desktop notice so you can see whether this machine shows it.

    Uses the same sender as the daemon. Ignores ``BLF_NOTIFY``. Exits 0 when
    the notice was handed to the OS, and 1 when this process cannot show one.
    """
    ctx.exit(run_notice_check())


@cli.command()
@click.option("--dry-run", is_flag=True, help="Show the upgrade command without executing it.")
@click.pass_context
def upgrade(ctx, dry_run):
    """Upgrade beyond-local-file to the latest version.

    Detects whether the tool was installed via ``uv tool`` or ``pipx`` and
    runs the appropriate upgrade command automatically. Use ``--dry-run`` to
    preview the command without executing it.
    """
    exit_code = run_upgrade(dry_run=dry_run, config=ctx.obj["config"])
    ctx.exit(exit_code)


@cli.command("remove", short_help="Permanently remove one managed item and its projections.")
@click.argument("path")
@click.option("--dry-run", is_flag=True, help="Preview permanent removal without modifying the filesystem.")
@click.option(
    "--force",
    is_flag=True,
    help="Clear the declared item when a copy is absent or does not match.",
)
@click.pass_context
def remove(ctx, path, dry_run, force):
    """Permanently remove one managed item and every validated projection.

    Run inside a target project.
    """
    cwd = _cwd_containing(ctx, path)
    _call_daemon(
        ctx,
        {
            "op": "remove",
            "cwd": str(cwd),
            "path": path,
            "dry_run": dry_run,
            "force": force,
        },
    )


@cli.command("managed", short_help="Report what beyond-local-file projects into a directory, as JSON.")
@click.argument("path", required=False, type=click.Path(exists=True, file_okay=False))
@click.option("--schema", "show_schema", is_flag=True, help="Print the JSON Schema of the output and exit.")
@click.pass_context
def managed(ctx, path, show_schema):
    """Report what beyond-local-file projects into PATH, as JSON.

    PATH is a directory and defaults to the current directory. The answer names
    the target project that holds PATH, the managed projects that project into
    it, and their items. Asks the running daemon, so the daemon must be running.
    Exit 0 means the daemon answered, including a directory that is not
    managed. Exit 1 means it could not answer. Use --schema to read the output
    format.
    """
    if show_schema:
        if path is not None:
            raise click.UsageError("--schema describes the output format and cannot be used with PATH.")
        click.echo(json.dumps(MANAGED_SCHEMA, indent=2))
        ctx.exit(0)
    directory = _directory_argument(path)
    with redirect_stdout(sys.stderr):  # resolution errors must not reach stdout, which is only the JSON answer
        loaded = configuration_set_for_shell(ctx.obj["config"])
    if loaded is None:
        ctx.exit(1)
        return
    ctx.exit(call_managed(loaded.identity, directory))


@cli.group("pattern", short_help="Declare item patterns in a mapping.")
def pattern_group():
    """Declare item patterns in a mapping."""


@pattern_group.command("add")
@click.argument("pattern")
@click.argument("path", required=False, type=click.Path(exists=True, file_okay=False))
@click.option("--dry-run", is_flag=True, help="Print the plan and write nothing.")
@click.pass_context
def pattern_add(ctx, pattern, path, dry_run):
    """Replace the literal entries that PATTERN matches with PATTERN itself.

    PATH is a directory and defaults to the current directory. The target
    project that holds it is the scope. Asks the running daemon.
    """
    loaded = configuration_set_for_shell(ctx.obj["config"])
    if loaded is None:
        ctx.exit(1)
        return
    request = {
        "op": "pattern_add",
        "phase": PatternAddPhase.PLAN,
        "path": str(_directory_argument(path)),
        "pattern": pattern,
    }
    ctx.exit(call_pattern_add(loaded.identity, request, dry_run=dry_run, can_prompt=_stdin_can_prompt))


@cli.command("logs")
@click.argument(
    "record",
    required=False,
    type=click.Choice(["requests", "idle", "daemon"]),
)
@click.pass_context
def logs(ctx, record):
    """Show recent log lines, then follow. Ctrl-C stops following, not the daemon."""
    ctx.exit(follow_blf_logs(ctx.obj["config"], record))


@cli.group()
def daemon():
    """Run one background process that catch-up's copy projections."""
    pass


@daemon.command("start")
@click.option("--worker", is_flag=True, hidden=True)
@click.pass_context
def daemon_start(ctx, worker):
    """Start the daemon in the background."""
    ctx.exit(start_daemon(ctx.obj["config"], worker=worker))


@daemon.command("stop")
@click.pass_context
def daemon_stop(ctx):
    """Stop the running daemon."""
    ctx.exit(stop_daemon(ctx.obj["config"]))


@daemon.command("status")
@click.pass_context
def daemon_status(ctx):
    """Show whether the daemon is running, plus out-of-sync paths and held copies."""
    ctx.exit(status_daemon(ctx.obj["config"]))


@daemon.command("logs")
@click.pass_context
def daemon_logs(ctx):
    """Retired. Use ``blf logs``."""
    ctx.exit(follow_daemon_logs(ctx.obj["config"]))


@daemon.command("reload")
@click.pass_context
def daemon_reload(ctx):
    """Apply external mapping edits from the config file."""
    ctx.exit(reload_daemon(ctx.obj["config"]))


@cli.group(short_help="Adopt or release files in the current target project.")
def revlink():
    """Manage the lifecycle of files adopted into the managed project.

    Run inside a target project.
    """
    pass


@revlink.command("create")
@click.argument("path")
@click.option("--dry-run", is_flag=True, help="Preview actions without modifying the filesystem.")
@click.option("--force", is_flag=True, help="Overwrite existing destination in managed project.")
@click.pass_context
def revlink_create(ctx, path, dry_run, force):
    """Adopt an existing file or directory as a copy projection.

    Copies PATH to the managed project, leaves the original as a regular file
    or directory, and records the item in .git/info/exclude if the target
    directory is a Git repository.
    """
    cwd = _cwd_containing(ctx, path, resolve_source=True)
    project_name, ask_names = _choose_create_project(ctx, cwd, path)
    request = {
        "op": "create",
        "cwd": str(cwd),
        "path": path,
        "dry_run": dry_run,
        "force": force,
        "project_name": project_name,
    }
    if ask_names:
        _call_create_with_hub_choice(ctx, request, ask_names)
        return
    _call_daemon(ctx, request)


@revlink.command("restore")
@click.argument("path")
@click.option("--dry-run", is_flag=True, help="Preview actions without modifying the filesystem.")
@click.pass_context
def revlink_restore(ctx, path, dry_run):
    """Stop managing PATH and leave the target file in place.

    Inverse of create's fan-out: deletes the managed copy and other replicas'
    projections of the item, leaves PATH as a regular file or directory,
    removes the item from .git/info/exclude on every replica that stops
    projecting it, and removes the entry from the config subpath list if
    selective sync is active.
    """
    cwd = _cwd_containing(ctx, path, resolve_source=False)
    _call_daemon(
        ctx,
        {
            "op": "restore",
            "cwd": str(cwd),
            "path": path,
            "dry_run": dry_run,
        },
    )


def _choose_create_project(ctx: click.Context, cwd: Path, path: str) -> tuple[str | None, list[str] | None]:
    """Return the hub for ``revlink create``, or names to ask on the shell screen.

    Args:
        ctx: Active Click context carrying ``--config``.
        cwd: Resolved current working directory (the target).
        path: User-supplied path argument.

    Returns:
        ``(name, None)`` when the hub is known, ``(None, names)`` when a TTY
        create should interview on the shell screen, or ``(None, None)`` when
        no project targets ``cwd`` (the daemon still reports that).
    """
    loaded = configuration_set_for_shell(ctx.obj["config"])
    projects = None
    if loaded is not None:
        try:
            projects = loaded.projects()
        except ConfigError as error:
            _echo_config_error(loaded, error)
            loaded = None
    if loaded is None or projects is None:
        ctx.exit(1)
        return None, None
    matches = projects_targeting(projects, cwd)
    if not matches:
        return None, None
    rel = _relative_to_cwd(cwd, path)
    overlap = None if rel is None else pattern_overlap_error(projects, cwd, rel)
    if overlap is not None:
        click.echo(overlap)
        ctx.exit(1)
    if len(matches) == 1:
        return matches[0].managed_project_name, None
    owner = None if rel is None else contribution_owner(projects, cwd, rel)
    if owner is not None:
        return owner.managed_project_name, None
    names = [project.managed_project_name for project in matches]
    if shell_wants_screen():
        return None, names
    return _interview_or_exit(ctx, names)


def _relative_to_cwd(cwd: Path, path: str) -> str | None:
    """Return the resolved *path* relative to *cwd* in posix form, or ``None`` when it is not under *cwd*."""
    try:
        return Path(path).resolve().relative_to(cwd).as_posix()
    except ValueError:
        return None


def _interview_or_exit(ctx: click.Context, names: list[str]) -> tuple[str | None, list[str] | None]:
    """Interview for a hub when the shell has no screen, or exit 1."""
    chosen = _interview_create_project(names)
    if chosen is not None:
        return chosen, None
    click.echo("Error: more than one managed project contributes to this directory: " + ", ".join(names))
    ctx.exit(1)
    return None, None


def _call_create_with_hub_choice(ctx: click.Context, request: dict[str, Any], names: list[str]) -> None:
    """Open the shell screen, ask for a hub number, then send the create request."""
    loaded = configuration_set_for_shell(ctx.obj["config"])
    if loaded is None:
        ctx.exit(1)
        return

    def apply_answers(answers: tuple[str, ...], pending: dict[str, Any]) -> ScreenSkip | None:
        pending["project_name"] = names[int(answers[0]) - 1]
        return None

    ctx.exit(
        call_daemon(
            loaded.identity,
            request,
            questions=(hub_choice_question(names),),
            apply_answers=apply_answers,
        )
    )


def _interview_create_project(names: list[str]) -> str | None:
    """Prompt for a 1-based hub choice. Return ``None`` when stdin cannot answer.

    Args:
        names: Managed project names in stable order.

    Returns:
        The chosen name, or ``None`` when there is no TTY/input or the prompt
        is aborted.
    """
    if not _stdin_can_prompt():
        return None
    click.echo("More than one managed project contributes to this directory:")
    for index, name in enumerate(names, start=1):
        click.echo(f"  {index}. {name}")
    choices = click.Choice([str(index) for index in range(1, len(names) + 1)])
    try:
        selected = click.prompt("Choose a managed project", type=choices, show_choices=False)
    except (EOFError, OSError, click.Abort):
        return None
    return names[int(selected) - 1]


def _stdin_can_prompt() -> bool:
    """Return whether stdin is a TTY or a test/pipe stream with unread input."""
    try:
        if sys.stdin.isatty():
            return True
    except ValueError:
        return False
    try:
        position = sys.stdin.tell()
        chunk = sys.stdin.read(1)
        sys.stdin.seek(position)
    except OSError:
        return False
    return bool(chunk)


def _directory_argument(path: str | None) -> Path:
    """Return the absolute directory a ``PATH`` argument names, the current directory when omitted."""
    cwd = Path.cwd()
    return Path(os.path.normpath(cwd / path)) if path else cwd


def _cwd_containing(ctx: click.Context, path: str, *, resolve_source: bool = False) -> Path:
    """Return CWD after proving *path* is inside it.

    Args:
        ctx: Active Click context used to exit on a path error.
        path: User-supplied path argument.
        resolve_source: When True, follow symlinks the way ``revlink create`` does.

    Returns:
        Resolved current working directory.
    """
    cwd = Path.cwd().resolve()
    if resolve_source:
        source = Path(path).resolve()
    else:
        candidate = Path(path)
        candidate = candidate if candidate.is_absolute() else cwd / candidate
        source = Path(os.path.normpath(candidate))
    try:
        source.relative_to(cwd)
    except ValueError:
        click.echo(f"Error: PATH must be inside the current directory: {path}")
        ctx.exit(1)
    return cwd


def _call_daemon(ctx: click.Context, request: dict[str, Any]) -> None:
    """Resolve the configuration set and send *request* to the running daemon.

    Does not read mapping yaml. The daemon uses committed mappings (snapshot
    and LiveSync.projects).

    Args:
        ctx: Active Click context carrying ``--config``.
        request: JSON-serialisable daemon request.
    """
    loaded = configuration_set_for_shell(ctx.obj["config"])
    if loaded is None:
        ctx.exit(1)
        return
    ctx.exit(call_daemon(loaded.identity, request))


def _echo_config_error(asked: ConfigurationSet, error: ConfigError) -> None:
    """Print a mapping-load error, matching the former load_config_projects strings."""
    if asked.is_global:
        click.echo(f"Error: {error}")
        return
    click.echo(str(error))


if __name__ == "__main__":
    cli()
