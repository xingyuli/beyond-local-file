# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.11.0] - 2026-12-27

### Added

- **Sync matching paths with item patterns** — Put a pattern such as `module-*/docs/adr` in a mapping's `subpath` list. Each `*` matches one or more characters within a single path segment. The daemon picks up new matches from the hub or any target without a reload and syncs them across the mapping. If entries overlap, the error shows an example path where they overlap. To stop projecting an item supplied by a pattern, delete it from the hub or a target, or edit the pattern.
- **Convert literal entries with `blf pattern add`** — Run `blf pattern add 'module-*/docs/adr' [PATH]` with the daemon running to replace matching literal entries in a mapping. Use `--dry-run` to preview the change. The command asks for confirmation when the pattern would adopt additional items and syncs confirmed additions before it returns.

### Changed

- **See patterns in CLI output** — `blf managed` reports each declared `pattern` and its absolute `hub_pattern` in `item_patterns`. `blf link check --format verbose` labels matching items with their pattern. The daemon warns at start or reload when a pattern has no matches. When a pattern is narrowed or removed, `blf daemon reload` labels the affected items in its removal plan.
- **Set up `blf` for agent skills** — The installation guide shows how to put a `blf` executable on `PATH` for non-interactive shells, set `BLF_CMD` when needed, and start the daemon before running `setup-matt-pocock-skills` from the `xingyuli/skills` fork.

### Fixed

- **Fresh catch-up adopts declared items that exist only on a target** — When the daemon starts without a baseline, it copies the target's item to the hub and fans it out to the other targets. Later edits sync from that starting point.

[0.11.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.11.0

## [0.10.0] - 2026-11-20

### Added

- **Discard a held copy from the resolve UI** — The held row lists that slot's files. A matching file does not open. One differing file opens a read-only diff titled `target-now` and `held-copy`. A missing projection leaves `target-now` empty. Files that exist only on the live tree are not listed. Discard asks first, then deletes that one slot and leaves the projection and any out-of-sync mark on the path. Every hold reason uses the same control, and an empty directory stays listed until it is discarded. There is no discard shell and no restore. The request log names Submit `live: resolve out-of-sync {path} gen {n}` and still writes `baseline: write` after it. Discard writes `live: resolve held-copy {path} reason={hold reason} slot={slot}` and no baseline line. Restart a running daemon before `daemon status` opens this UI. See ADR 0038.
- **`blf managed` reports what is projected into a directory** — `blf managed [PATH]` is listed under "Run anywhere". It asks the running daemon and prints one JSON document: the nearest target project, `is_target_root`, the managed projects that contribute, their items (`path` relative to the target and an absolute `hub_path`), and each managed project's git state (`git.is_repo` and `git.root`). PATH defaults to the current directory and must be an existing directory. The daemon answers from the mappings it holds in memory and never reads a mapping file. The command never starts the daemon, opens no shell screen, and changes no mapping, copy, or git exclude. `managed` is false and `managed_projects` is empty when no ancestor-or-self of PATH is a target project. Exit 0 means the daemon answered, exit 1 means it could not (the message goes to stderr and stdout stays empty), and exit 2 is a usage error. `blf managed --schema` prints the JSON Schema of the output, needs no daemon, and cannot be combined with PATH. A caller such as an agent skill can read the program name from `BLF_CMD` and fall back to `blf`. blf itself never reads it. See ADR 0039.

[0.10.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.10.0

## [0.9.0] - 2026-11-03

### Added

- **`blf remove --force` clears a declared item that no longer matches** — Run from the target, `blf remove --force PATH` clears the managed copy, every projection, the git exclude entry on each projecting target, the subpath, and the item's baseline row, including its out-of-sync marks. A path that is already absent counts as cleared. A path that is still present is deleted even when its bytes do not match, including a symlink. A directory item is the whole tree. `--force --dry-run` prints that plan and writes nothing. Forced remove does not ask. The transcript reports a present path as deleted and an already-absent path as absent. Without `--force`, remove still stops when the managed copy is missing or a present copy does not match. Force still refuses a path that is not that declared item, an inaccessible target, a path reached through a directory symlink, and a git exclude file that cannot be read.
- **Idle observe reuses the hash of an unchanged file** — An idle tick keeps the last SHA-256 when size, mtime, ctime, and inode match the previous scan and the mtime is at least 2 seconds older than that hash. Anything else is read and hashed as before. Sameness stays SHA-256. A scan that applies a change still hashes every file. The remembered hash lives in memory on that worker unit, so the first scan after a daemon start reads every file. An unchanged tick reports `hashed_bytes=0`. A tick that finds nothing and finishes in under 100 ms stays out of `idle.log`, so a quiet tree no longer fills that log.
- **Live sync edge cases have one reference** — `docs/live-sync-edge-cases.md` lists every held-copy reason (`create-overwrite`, `delete-overwrite`, `delete-gap`, `kind-change`) and every out-of-sync reason (`stale-base`, `fan-out-mismatch`), with `lab-app`, `alpha`, and `beta` as the examples. The root README links it. The daemon is unchanged by the doc.

### Changed

- **A directory node has no generation** — A baseline row exists only while that path exists. A directory stores no generation, and a missing row means the path is absent. A file and a symlink still share one generation. When a file becomes a directory, or a directory becomes a file, the previous file bytes are held as `kind-change` and the new node is written. No replica is marked out of sync for that swap. A directory path still does not carry its children.
- **`blf --help` groups commands by where they run** — The root list is `Run anywhere:` (`daemon`, `link`, `logs`, `debug`, `upgrade`) and then `Run inside a target project:` (`revlink`, `remove`). A command in neither group is listed under `Other commands:`. `remove` and `revlink` keep a short help line that fits, and each command's own `--help` ends with "Run inside a target project." Command names and paths are unchanged.
- **Apply logs name the source replica and each fan-out destination** — An apply line is `live: <kind> <rel> gen N source=hub` or `source=<target path>`. Each fan-out write adds `live: fan-out <rel> gen N -> <target path>`.

### Fixed

- **Adding a target no longer rewrites the baseline from that target** — `daemon reload` and `daemon start` catch up a new target from the hub, the way an idle tick does. The new tree is not applied as creates, and it does not become the new baseline. Rows for a removed target are dropped before that catch-up. Bytes on the new target that differ from the hub are held with `create-overwrite`, or with `delete-overwrite` when the hub has no item, and then the hub's result is installed. The hub file stays the source.

[0.9.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.9.0

## [0.8.0] - 2026-10-17

### Added

- **Desktop notice when isolation is first recorded** — The daemon shows an OS banner the first time this process records a new out-of-sync path or a held copy. The title is `blf: out-of-sync` or `blf: held copy`. The body names the managed project and the path, or a count when several paths are recorded together. The banner does not open the resolve UI. `blf daemon status` (TTY `o`) still does. Restart or reload of rows that are already isolated stays quiet, and so does isolation caused by the command running in the terminal. Notices are on unless `BLF_NOTIFY=0`. If the OS refuses the banner, the daemon still records the isolation. On macOS the banner is posted through Script Editor. How long it stays on screen follows Script Editor's Alert Style (System Settings → Notifications): Temporary dismisses it after a few seconds, Persistent leaves it until you close it. Either way it remains in Notification Center until you clear it. `blf debug notice` sends one check banner without the daemon running.

### Changed

- **`revlink restore` removes the copies on other projects** — Restore from a target keeps that target's file as a normal local file, deletes the hub copy, and deletes the projection on every other project that was receiving the item. It removes the git exclude entry on each project that stops projecting the item, including the one you restored from, and drops the item from the mapping subpath list.
- **Installing hub bytes keeps a replica's different files** — On first start, when a target is added, and when a new item is ingested, a replica file that already differs from the hub is stored as a held copy (`create-overwrite`) and then replaced with the hub bytes. Matching bytes stay. A missing file is copied and is not held. `daemon status` lists the held copy. `revlink create` fan-out already held colliding bytes; install now uses that same rule.
- **`blf logs` shows recent work, and each log stays bounded** — `blf logs` prints the latest 40 lines of real work, then follows new lines until Ctrl+C. Ctrl+C stops the follow and leaves the daemon running. A pipe prints the same lines as a terminal. The reading includes the request log, the daemon log, and idle lines other than a tick that found nothing. Those empty ticks remain in `idle.log` when the scan took 100ms or more. Each of the three logs rotates when the live file passes 8 MiB and keeps three older copies (`idle.log.1`, `.2`, `.3`, and the same for `requests` and `daemon`). Older history is dropped.

### Fixed

- **Writing files into a new directory stays in sync** — A live create, update, or delete of a directory syncs that directory only. Each file and nested directory syncs on its own, including a later append. A replica that is still producing the tree is not marked out of sync for that work. Out of sync stays a second writer: another replica, a fan-out whose disk was not the expected base, or a save over a direct edit on the managed project. Installing an item, a fresh catch-up, and the initial seed still copy the whole item.
- **Replacing a directory with a symlink syncs the link** — When a managed directory becomes a symlink, that path is synced as the symlink. The files that were inside the directory are not snapshotted, held, or deleted through the link. A replica that already has the same link text stays in sync. A different node, or a different link text, is left untouched. Deleting a symlink removes the link, not the file it points at.
- **Work done while the daemon is stopped is caught up** — On the next start, update catch-up applies paths that differ from the baseline on the hub and on replicas. A file created or edited only on a target while the daemon was down is copied to the hub and to the other in-sync replicas. A replica-only create that never reached the hub is applied. A content conflict that is already out of sync stays isolated until you resolve it.

[0.8.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.8.0

## [0.7.0] - 2026-09-26

### Added
- **Browser-based conflict resolution** — The daemon now serves a localhost web interface for inspecting and resolving out-of-sync paths and held copies. Access the UI from `blf daemon status` (press `o` in TTY mode or use the printed URL). The interface shows hub-now and every replica of each out-of-sync path, displays detailed reason clauses explaining why replicas diverged, and provides a sequential two-way merge editor using CodeMirror 5 for visual text diffs. Users step through each differing replica in sequence, with the result editor preserving edits across replica switches. Resolve apply writes the confirmed result to the hub and force-overwrites all replicas atomically, clearing isolation for that path. Binary files show hash and size with pick-hub or pick-replica choice.

### Changed
- **Shell screen keyboard actions clarified** — Each key now has one purpose: `Ctrl+C` interrupts in-flight work, `Enter` confirms prompts, `Esc` resumes after interrupt confirmation, `q` closes finished screens, and `o` opens the resolve UI from status when isolation exists. Removal and hub choice prompts explicitly show `y/n` or numbered options. Interrupt confirmation is a separate screen with `Enter: interrupt` or `Esc: resume`.

[0.7.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.7.0

## [0.6.0] - 2026-09-22

v0.6.0 is a breaking release: the daemon execution model has been fundamentally redesigned to eliminate the shared performance corridor that made every shell operation wait for a full configuration-set scan and baseline rewrite. The daemon now schedules work per managed project with independent worker units, achieving 25ms response times for simple operations that previously took 26+ seconds.

### Breaking Changes

**Daemon execution model redesigned** — Removed the shared performance bottleneck where every shell operation triggered a full configuration-set scan and baseline rewrite. Restructured daemon with an accept thread for connection handling and a per-managed-project worker-unit thread pool. Each worker unit independently manages one hub and its targets, eliminating cross-project coordination overhead. Baseline persistence changed from a single 6.7MB baseline.yml to per-item documents under baseline/<managed-project>/, enabling incremental updates. Operations now hash each hub and target exactly once per job. Pre-request live ticks removed entirely. Achieved 33-52ms request duration for few-file operations (previously ~26s). Live observe now runs per worker unit on a staggered 15-second cadence from the last observe completion.

**Log structure changed** — Split daemon logging into three focused logs (idle.log, requests.log, daemon.log). Every log line now includes the worker unit name. Request logs show queue_ms, op_ms, and persist_ms separately. Millisecond-resolution timestamps replace second-level timestamps. The `daemon logs` command is replaced by `blf logs` with support for filtering specific log types (requests, idle, daemon).

**Terminal interface redesigned** — Replace the single-line status with a full-screen shell interface. The new shell screen displays command/target header, per-worker-unit status rows showing managed project and current step, and the full result once finished. Supports TTY interactive controls (q/Ctrl+C to close, question prompts) and falls back to plain output for non-TTY.

### Added
- **Comprehensive daemon request observability** — Logging of shell requests, mutating operation steps, and set-wide scan/write work in the timestamped daemon log. Each request logs start/done with operation, path, working directory, exit code, and duration. Live ticks, baseline recording, and persistence operations include duration and size context (roots, paths, files, hashed bytes, bytes written).

### Changed
- **TTY progress indication** — TTY operations now show "Waiting…" during worker unit contention, operation steps, and "Writing baseline…" for incremental persistence.

[0.6.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.6.0

## [0.5.0] - 2026-09-12

v0.5.0 is a breaking release: **copy is the only projection**, and a **live daemon** is the only runtime. This is the [Copy-only projections and a daemon runtime](local-file/initiatives/copy-only-daemon.md) story — tools that refuse workspace-escape (Kiro) can read linked files because projections stay regular files inside the target project.

### Added
- **Live hub and fan-out** — The managed project is the hub. A mailbox coalesces per `(path, replica)`. The owner of a target path is the unique item (name equals the path or is a prefix) and its managed project — derived at runtime, not persisted. After a successful hub apply, that generation is copied or deleted onto other in-sync replicas of that managed project except the source — not every replica that happens to use the same item name.
- **No overlapping item paths** — Several managed projects may contribute to one target only if item names are disjoint (not equal, not a path prefix). `local-file` vs `local-file/devops/k8s.md` is a hard error on start/reload, naming both projects and both paths. Same rule inside one project's subpaths. Distinct siblings (`.vscode` and `.kiro/hooks`) are fine.
- **Out-of-sync replicas and held copies** — If two replicas edit the same path, the first apply wins; the loser is out-of-sync for that path (fan-out skips it; further edits from it are discarded). A delete past generation gap 3 still removes the live path and keeps previous hub bytes under `~/.blf/held/<sha256 of the managed project path>/`. `blf daemon status` lists both; `start` and `reload` warn and continue. 0.5.0 does not interview you to pick winners.
- **External YAML ingest** — Manual edits to a configuration set's mapping files apply only through `daemon start` or `daemon reload`. Removals print one plan and require confirmation; decline commits nothing. The daemon does not watch mapping files.
- **Daemon log timestamps** — Each new worker line in the set run directory's `daemon.log` is prefixed at write time with local timezone + offset, e.g. `2026-09-12T17:42:03+08:00 live: update alpha.txt gen 1`. `daemon logs` prints the file as stored. Old unstamped lines stay unstamped.
- **Revlink hub choice** — When several hubs target CWD and PATH is a new item, `revlink create` prompts for a managed project in the same command. No TTY lists the names and exits 1. One hub targeting CWD does not prompt. PATH already covered uses that owner. `revlink restore` and `remove` resolve the hub from PATH (contribution source), not CWD-level ambiguity; a path that is not a managed item is an error.

### Changed
- **Copy-only projections** — Every mapped file and directory is a physical copy at the projection path — that path is not a symlink to the hub. Nested symlink nodes inside a directory item (venv `python` → `python3.14` → the real interpreter) are copied as symlinks; following them is a bug. `link` remains the metaphor. Symlink is not a link strategy. Leftover blf symlinks that still point at the correct managed item become copies on first daemon catch-up. Windows Developer Mode is not required for ordinary copies; enable it when a tree contains nested links.
- **Daemon runtime** — One OS process per **configuration set**. The **global set** is the pointer list in `~/.blf/config` (replaces `~/.blfrc`). `-c PATH` is a **singleton set** identified by that file's resolved path. With neither, `config.yml` in the current directory is a singleton set. Resolution order: `-c` / `--config`, else the global config, else CWD `config.yml`. Pid, port, log, mapping snapshot, and baseline live under `~/.blf/run/global/` or `~/.blf/run/file-<sha256 of the resolved mapping yaml>/`. First start deletes leftover hub-local `.blf/` and prints each path. A mapping file already loaded by a running set is served by that process — `-c` does not start a second watcher. Starting a set that shares a mapping file with another running set is an error and names the owner. The process accepts IPC in both phases (`catch-up` and `ready`); live observation starts only in `ready`. `daemon start` stays in the foreground until `ready`. `status` always includes the pid. Other shells wait through catch-up. `link check` hashes managed vs target now; mismatch rows can be labeled from the baseline (managed-changed / target-changed / both-changed). There is no `sync-state.yml`. On a TTY, start and check rewrite one status line (`Catching up i/n` / `Checking i/n`), then print the table. Shells (`link check`, `revlink create` / `restore`, `remove`) send requests; if the daemon is down they fail with `Start it with: blf daemon start`.

### Removed
- **`blf link sync`** — There is no manual sync command; the daemon is the runtime.
- **`copy: true`** — Not a valid option. Config load rejects leftover flags with `Unsupported option 'copy: true' (project: …, mapping: …, key: copy)`.
- **`~/.blfrc`** — Not read. The global pointer list is `~/.blf/config`.

[0.5.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.5.0

## [0.4.0] - 2026-08-26

### Added
- **Add `blf remove` command** — Permanently remove a managed file or directory and its validated projections across linked target projects. The command also cleans up Git exclude entries and selective-sync configuration, with `--dry-run` support for safely previewing the operation.

### Fixed
- **Fix Windows test and path compatibility** — Normalize path handling and config I/O for Windows, prevent Windows-reserved names in property tests, and update platform documentation following successful Windows 10 validation. This release marks a cross-platform support milestone: beyond-local-file is now fully tested on the maintainer's personal Windows 10 environment, alongside macOS and Linux.

### Changed
- **Extract revlink context resolver** — Consolidate shared project and CWD resolution from the `revlink create` and `revlink restore` handlers into `resolve_revlink_context()`, keeping CLI handlers focused on argument parsing and operation dispatch.

[0.4.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.4.0

## [0.3.2] - 2026-07-29

### Fixed
- **Fix ConfigUpdater: noise-free subpath edits** — `revlink create` and `revlink restore` no longer corrupt indentation or blank lines in `config.yml` when editing subpath entries. Previously, ruamel.yaml's round-trip dump would re-indent sequence items and strip blank lines between projects, producing noisy diffs on every config change. Both operations now use raw text splicing so only the targeted line changes — everything else is byte-for-byte identical to the original file.

### Changed
- **Deepen translator: extract item-loader seam** — `translate_config_to_processing` now accepts an injectable `item_loader` parameter (defaulting to the real `_load_items` adapter), making the translation logic a pure function testable without disk I/O. Tests that verify display-name or mapping-expansion logic no longer need to materialise real directories on disk.
- **Deepen LinkStrategyManager: surface git seam in protocol** — Added `is_git_repo()` to the `LinkStrategyManager` protocol. `add_git_excludes()` and `check_git_excludes()` now return `None` when not in a git repo, eliminating the duplicated caller-side `git_manager.is_git_repo()` guards that were spread across `link_sync.py` and `link_check.py`.

[0.3.2]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.3.2

## [0.3.1] - 2026-07-16

### Fixed
- **Fix revlink git exclude skipped for nested paths** — `blf revlink create` and `blf revlink restore` now correctly write and remove `.git/info/exclude` entries for nested paths (e.g. `docs/agent`). Previously, only top-level paths triggered the exclude step; nested paths were silently skipped because `GitExcludeManager` was instantiated with the path's immediate parent instead of the project root. Dry-run preview (`--dry-run`) was also affected and now correctly reports the git exclude action for nested paths.
- **Preserve comments and blank lines in `.git/info/exclude`** — `GitExcludeManager` now appends new entries to the exclude file rather than rewriting it from scratch. Existing comments, blank lines, and custom ordering are preserved verbatim on both `write_entries` and `remove_entries`. Previously, every write operation silently discarded any comments or non-entry lines present in the file.

[0.3.1]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.3.1

## [0.3.0] - 2026-07-04

### Added
- **Add .blfrc config support** — Support loading config file path from `~/.blfrc` in the home directory. Allows specifying one or more config files (absolute, tilde, or home-relative paths), combining multiple configs with fast conflict detection. Eliminates the need to pass `--config` repeatedly and enables running `blf` from any directory.
- **Add upgrade subcommand** — New `blf upgrade` command that auto-detects the install method (uv tool or pipx) from `sys.executable` and runs the correct upgrade command automatically. Supports `--dry-run` to preview the command without executing.
- **Implement reverse link command** — New `blf revlink create <path>` command converts an existing file or directory in the current working directory into a managed symlink. Uses a copy-checksum-replace approach to ensure data integrity, adds the path to `.git/info/exclude`, and registers it in the config subpath list.
- **Add revlink restore subcommand** — New `blf revlink restore <path>` is the exact inverse of `revlink create`. Dissolves a managed symlink back into a real file/directory by copying from the managed location, verifying MD5 integrity, then removing the managed copy and cleaning up `.git/info/exclude` and config subpath entries.

### Changed
- **Refactor non-CLI enums out of options.py** — Moved `SyncStatus` from `options.py` into `sync_state.py`, where it belongs alongside the copy strategy state it describes. `options.py` now exclusively contains user-facing CLI option enums, making the module's contract precise and self-documenting.
- **Refactor `load_config_projects` return type** — Replaced the anonymous `tuple[dict, Path]` return with a named `ConfigLoadResult` dataclass. The `config_file` field now holds the resolved path to the config file itself (not its parent directory), eliminating fragile basename reconstruction at all three call sites in `cli.py`.

### Usability
- **Add CLI completion for project names** — Shell auto-completion now works for managed project names in `blf link check` and `blf link sync`. Reads available project names from the config and provides them as tab-completion candidates across bash, zsh, and fish.

[0.3.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.3.0

## [0.2.2] - 2026-05-01

### Added
- **Add --version option** — Added a `--version` global option to display the current version of the tool. Users can now quickly check their installed version with `blf --version`, which is especially important for PyPI installations where version verification is a standard expectation.

### Fixed
- **Fix symlink check to verify source path** — The `blf link check` command now verifies that symlinks point to the correct source path, not just that they exist. Previously, symlinks pointing to wrong sources would show as correct (✓) during check but trigger prompts during sync, creating confusion. Now incorrect symlinks are properly detected and reported during check operations.

### Changed
- **Refactor config and processing models** — Separated configuration models from processing models to eliminate workarounds in config loading. The config layer now purely reflects YAML grammar structure, while a new translation layer converts configurations into processing units. This eliminates synthetic project name suffixes at config load time and provides clearer semantics.
- **Unified protocol migration** — Completed comprehensive migration to unified protocol architecture across all operations. Introduced `OperationProgress` for tracking partial completion, created unified formatters (`LinkSyncFormatter`, `LinkCheckFormatter`) that handle both symlink and copy strategies, and established `link_strategy_protocol.py` as the single source of truth for all result types. Removed all legacy result types and formatters.

### Documentation
- **Enhance README with usage examples** — Added concrete usage examples and a detailed "How the author uses it" section showing real-world applications. The README now demonstrates practical use cases like syncing HTTP client files, AI agent hooks, and entire development environments across projects.
- **Add "Why not just use X?" section** — Added a dedicated section comparing `beyond-local-file` with alternatives like GNU Stow, chezmoi, and shell scripts. This proactive comparison helps users quickly understand the tool's specific niche versus dotfiles management.
- **Update documentation for unified protocol** — Updated all project documentation to reflect the unified protocol architecture, including comprehensive coverage of protocol types, design patterns, and implementation guidance.

### Removed
- **Remove legacy symlink subcommand** — Removed the hidden `symlink` subcommand alias that was kept for backward compatibility. Only the `link` command is now available (`blf link sync`, `blf link check`), simplifying the CLI codebase.

[0.2.2]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.2.2

## [0.2.1] - 2026-04-05

### Fixed
- **Fix inconsistent project numbering suffix** — When multiple target projects exist, numbering now consistently uses `#{seq}` format (1-based sequence) for all projects. Previously, the first project appeared without a suffix while others showed `#1`, creating confusion. All multi-target projects now display as `project#1`, `project#2`, etc., while single-target projects remain without suffix.
- **Fix config option placement** — Corrected test suite to reflect that `--config` is a global option at the root CLI level, not a command-specific option. Tests now properly verify the option appears in root help and use correct syntax: `blf --config custom.yml link sync`.
- **Fix mixed configuration support** — Added support for mixing simple string format with selective subpath format for a single source with multiple targets. Users can now define configurations where some targets sync everything (simple string) while others sync only specific subdirectories (dict with subpath).

### Documentation
- **Update CLI reference for v0.2.0** — Corrected CLI reference documentation to show `--config` as a global option rather than command-specific. All examples now demonstrate proper usage with global option placement before subcommands.
- **Add BNF configuration specification** — Added formal BNF (Backus-Naur Form) grammar specification to the configuration reference, providing a precise, unambiguous definition of the configuration format. This helps developers understand exact structure and valid combinations.
- **Improve configuration reference clarity** — Restructured configuration reference documentation to reflect the actual composable specification structure instead of presenting it as 5 separate formats. Documentation now clearly shows how mappings can be single or list, and each mapping can be simple string or dict with selective subpaths.

[0.2.1]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.2.1

## [0.2.0] - 2026-04-04

### Added
- **Subpath symlink mapping** — Support creating symlinks from a subdirectory of a managed project to a subdirectory of a target project, enabling fine-grained control over which paths are linked instead of linking entire top-level directories.
- **Single file copy to target project** — Support copying single files as physical copies instead of symlinks to address edge cases where tools don't recognize symlinks (e.g., Kiro steering files). This is intentionally limited to single files to keep symlinks as the primary workflow.

### Changed
- **Optimize overwrite prompt** — Improved the overwrite prompt to show detailed information about existing links, displaying both the expected state and actual state for better decision-making.
- **Table format output for symlink check** — Converted the check command output to a clean table format, making it easier to scan status across multiple projects and reducing visual clutter.
- **Make --config a global option** — Moved the --config option from command-specific level to the root level, following standard CLI conventions and making it more discoverable.
- **Refactor manager responsibilities for link strategy separation** — Introduced a `LinkStrategyManager` protocol to cleanly separate symlink and copy manager responsibilities, eliminating cross-manager knowledge pollution and improving adherence to SOLID principles.
- The `symlink` subcommand has been renamed to `link` to reflect broader scope (both symlinks and copies), with `symlink` kept as a hidden alias for backward compatibility.

### Documentation
- **README update - alias recommendation** — Added recommendation to alias `beyond-local-file` as `blf` for easier usage.
- **Update development installation docs** — Simplified development installation documentation to use a single recommended method with `uv run --project --no-cache`, eliminating confusion from multiple approaches.
- **Update documentation to reflect file copy feature** — Updated project documentation to explain the new file copy feature, when to use copy vs symlink, scope limitations, and configuration options.
- **Update demo tape** — Updated the demo tape to use current CLI syntax (`link` instead of `symlink`) and accurate terminology reflecting that the tool supports both symlinks and file copies.

### Notes
- One bug fix task was marked as "Won't Fix" (config path resolution with uv run) as the issue was resolved by using `uv run --project` instead of `uv run --directory`.

[0.2.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.2.0

## [0.1.0] - 2026-03-02

### Added
- Initial release of beyond-local-file
- CLI tool for managing symlinks across multiple projects
- Support for synchronizing local development files to target projects
- Automatic Git exclude file management
- Configuration via YAML files
- Commands: `symlink sync` and `symlink check`
- Support for single and multiple target paths per project
- Interactive prompts for handling existing files
- Comprehensive test suite with unit and property-based tests
- Full documentation in README and development guide

### Features
- Symlink creation with absolute paths
- Automatic `.git/info/exclude` entry management
- Path resolution relative to config file and working directory
- Support for both files and directories
- Conflict handling with user prompts (skip/overwrite/abort)
- Status checking for symlinks and Git exclude entries
- Project filtering by name
- Custom config file path support

[0.1.0]: https://github.com/xingyuli/beyond-local-file/releases/tag/v0.1.0
