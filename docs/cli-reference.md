# CLI Reference

Complete command-line interface reference for `beyond-local-file` (shortened to `blf` by a wrapper script, see the [README](../README.md#recommended-put-blf-on-path)).

---

## Command Structure

```bash
blf [GLOBAL_OPTIONS] COMMAND [COMMAND_OPTIONS] [ARGUMENTS]
```

The daemon is the runtime. `link check`, `revlink create` / `restore`, and `remove` are shells: they send a request and fail if the daemon is down.

```
Error: daemon is not running. Start it with: blf daemon start
```

There is no `link sync`.

`blf --help` groups commands by where you run them:

| Group | Commands |
|-------|----------|
| **Run anywhere** | `daemon`, `link`, `logs`, `managed`, `pattern`, `debug`, `upgrade` |
| **Run inside a target project** | `revlink`, `remove` |

A **target-project command** takes a `PATH` that must be inside the current directory, which it treats as the target project. Every other command can be run from any directory. When neither `-c` nor `~/.blf/config` exists, the config set falls back to `config.yml` in the current directory.

---

## Global Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `-c, --config PATH` | Path | — | Mapping yaml for a **singleton set**. See [Configuration set](#configuration-set). |
| `--version` | Flag | - | Show the installed version and exit |
| `--help` | Flag | - | Show help message and exit |

**Examples:**
```bash
blf --help
blf --version
blf -c custom.yml daemon start
blf --config /path/to/config.yml link check
```

---

## Commands

### `debug` — Probes

A probe exercises one mechanism and reports whether it worked. It does not read or change the configuration set, and it does not need the daemon. `daemon status`, `link check`, and `logs` stay outside this group.

```bash
blf debug SUBCOMMAND
```

**Subcommands:**
- `notice` — Send one desktop notice so you can see whether this machine shows it

---

### `daemon` — Runtime

One OS process per **configuration set**. It catch-up's copy projections, observes the hub and replicas in that set, and is the only writer of mappings that originate from blf commands. Two sets never watch the same mapping file at once.

```bash
blf daemon SUBCOMMAND
```

**Subcommands:**
- `start` — Start the daemon; stays in the foreground until phase `ready`
- `stop` — Stop the running daemon
- `status` — Show pid and phase, plus out-of-sync paths and held copies
- `logs` — Retired. Use `blf logs`
- `reload` — Apply external mapping edits from the set's mapping files

---

## `daemon start` — Start the Runtime

Spawn the worker, ingest mapping edits if needed, catch-up in the foreground until phase `ready`, then return. The worker keeps running in the background.

### Syntax

```bash
blf daemon start
```

### Behavior

1. Resolves the configuration set (`--config` → `~/.blf/config` → CWD `config.yml`).
2. Fails if a daemon is already running for that set.
3. Fails if a mapping file in the set is already loaded by another running set, naming the owner.
4. First start deletes leftover hub-local `.blf/` next to each mapping file and prints each removed path (skips `~/.blf` itself).
5. If the set's mapping files differ from the mapping snapshot, classifies the diff in the foreground (same as `reload`): removals print one plan and require confirmation; adds apply after. On a terminal that confirm is asked on the shell screen before the daemon is spawned. Decline (or no TTY when removals exist) starts nothing.
6. Fails if two items on one target overlap (names equal, or one a path prefix of the other), naming both projects and both paths. Same rule inside one project's subpaths. Item patterns are checked on the entries, not on the hub: two entries overlap when some path could match both, and the error ends with a path both match (see [Item overlap](configuration-reference.md#item-overlap)). An item pattern that matches no item prints `WARNING: item pattern '<pattern>' in <project> matches no item` and does not fail start.
7. Without a terminal, prints out-of-sync and held-copy WARNINGs (no question) and continues. On a terminal the resolve UI is served once the daemon is ready.
8. Binds IPC, then catch-up. `daemon start` stays in the foreground until phase `ready`. On a terminal it opens a shell screen through catch-up and leaves it up when the daemon is ready. The header names `daemon start` and all projects. One row per managed project being caught up: state (`waiting`, `working`, `done`, or `failed`), the current item, and elapsed time. The header, the rows, and the hint stay put. When the daemon is ready, the output is `Daemon started (pid …)`. Closing the screen restores the terminal and prints that same line. Without a terminal there is no screen and no status line. Live observation starts only in `ready`.

   Before the daemon is spawned, removal confirm uses `Enter: y/n` and `Ctrl+C: interrupt`. Ctrl+C closes the screen and starts nothing. While catch-up runs: `Ctrl+C: interrupt`. That prints `Interrupt this command?` with no input line. Interrupt confirm: `Enter: interrupt`, `Esc: resume`. After the daemon is ready: `q: close`. Ctrl+C also closes but is not listed. Closing does not ask for confirmation.
9. Catch-up: with no baseline, every projection is made to match the managed project (fresh catch-up). A replica that already has different bytes is held (`create-overwrite`), then overwritten; equal bytes stay; a missing projection is copied with no hold. Adding a target (fresh for that replica only) and ingesting a new subpath use the same hold-then-overwrite. With a baseline, only paths that differ from the baseline are queued from the hub and from replicas (update catch-up; stale-base still applies). An item that exists only on a target replica, whether a declared literal or yielded by an [item pattern](configuration-reference.md#item-patterns), is adopted in both modes: copied to the hub and fanned out. Equal bytes on targets stay in sync. If targets conflict, the target whose path sorts first wins and the other is marked out-of-sync (`stale-base`). A newly added target still has its bytes held (`delete-overwrite`). A replica-only create that never landed on the hub is applied even if that path was marked out-of-sync. Out-of-sync content conflicts stay isolated until resolve. Leftover blf symlinks to the correct managed item become copies. Nested symlink nodes inside a directory item are copied as symlinks.

### Examples

```bash
# Start from the managed-files directory
blf daemon start

# Singleton set (global option)
blf -c custom.yml daemon start
```

### Output

On a terminal, the shell screen stays up until you close it, then:

```
Daemon started (pid 12345)
```

Without a terminal, that line is printed with no screen.

If a mapping file is already loaded by another running set:

```
Error: mapping file /Users/username/company/config.yml is already loaded by the running global set (pid 12345)
```

If mapping removals need confirmation, the plan and `Apply these mapping removals?` are lines on the shell screen. Answer `y` or `n`. Anything else prints one line and the question stays open. Decline prints `Mapping changes were not applied` and does not start the daemon. Without a terminal, removals are not applied.

Overlapping items:

```
Error: overlapping items on /Users/username/workspace/project: proj-a 'local-file' and proj-b 'local-file/devops/k8s.md'
```

With an item pattern, the error ends with a path both entries match:

```
Error: overlapping items on /t: proj-a '*/adr' and proj-a 'uc-*/adr' (both match 'uc--/adr')
```

An item pattern that matches no item:

```
WARNING: item pattern 'module-*/docs/adr' in proj-a matches no item
```

---

## `daemon stop` — Stop the Runtime

Stop the running daemon for the resolved configuration set.

### Syntax

```bash
blf daemon stop
```

### Output

```
Daemon stopped
```

If nothing is running:

```
Daemon is not running
```

---

## `daemon status` — Runtime Status

Show whether the daemon is running (pid and phase), plus out-of-sync paths and held copies.

### Syntax

```bash
blf daemon status
```

### Terminal

On a terminal, a running daemon opens a shell screen and leaves it up until you close it. The header is pid and phase. There are no worker-unit rows. The output is the status text, then out-of-sync paths and held copies when those exist. After it finishes: `q: close`. When out-of-sync or held copies exist and the daemon is ready, the hint is `o: open  q: close`. `o` opens the resolve UI in the default browser and closes the screen. `q` closes without opening. Ctrl+C also closes but is not listed. Closing restores the terminal and prints that same text.

The ready daemon owns a second localhost HTTP port for the resolve UI (`127.0.0.1` only), authenticated by a token in the set run directory. JSON IPC stays on `daemon.port`. If the daemon is not running, status prints `Daemon is not running` and does not open a screen. Without a terminal, status prints the same text and does not wait for a key. When out-of-sync or held copies exist, non-TTY status also prints the resolve UI URL and does not open a browser.

The first time this process persists a **new** out-of-sync mark or held copy, the daemon shows a **desktop notice** (OS banner): title `blf: out-of-sync` or `blf: held copy`, body `{rel} in {managed-project}` or `{n} paths in {managed-project}`. It does not open the resolve UI. Use `blf daemon status` (TTY `o`) for that. Restart/reload of leftover rows is silent. A mark or hold caused by a TTY shell is silent (the shell already shows it). Default on; `BLF_NOTIFY=0` opts out. A refused OS permission does not fail persist. On macOS, a process that is not an app bundle posts that banner through `osascript` (Script Editor). Linux and Windows stay on `desktop-notifier`.

On macOS the on-screen lifetime follows Script Editor's Alert Style under System Settings → Notifications. **Temporary** lets the banner leave after a few seconds; the notice stays in Notification Center until you clear it. **Persistent** keeps it on screen until you close it. The tool leaves that setting as you set it. Either style, `blf daemon status` still lists the isolation.

### Output

```
Daemon is running (pid 12345, phase ready)
```

During catch-up the phase is `catch-up`. The pid is always present while the process is up.

or

```
Daemon is not running
```

When out-of-sync paths or held copies exist:

```
Out-of-sync:
  /Users/username/workspace/project-b  notes.md
  update lost compare-and-swap at notes.md on /Users/username/workspace/project-b; hub generation 1 from /Users/username/workspace/project-a (reason: stale-base)
Held copies:
  delete applied past the generation window; kept hub bytes of notes.md (reason: delete-gap)
Held at /Users/username/.blf/held/<sha256>/...
http://127.0.0.1:12345/?token=...
```

The resolve UI is index plus detail at that URL. Query parameters `project` and `path` select a detail row; every link keeps the token. A GET with no `project`/`path` (or an unknown one) redirects to the first out-of-sync row, or the first held row when none is out-of-sync — landing is indistinguishable from clicking that row yourself. The left nav is grouped by managed project name, one row per managed project and relative path. A control at the top of the nav collapses it (Cmd+B on macOS, Ctrl+B otherwise) so the merge panes can use the width; the collapsed state is kept for the tab. Out-of-sync and held are top tab panes (a path in both categories appears in both panes), not a badge repeated on every row — the tab switcher itself is left out when only one category has anything in it. The open row is marked by a background highlight, not text, and that highlight is recomputed from the URL on every render, so it survives tab switches and page reloads. Leaving a path mid-merge (including re-selecting the same one, which reloads the page the same way) is confirmed first whenever there is at least one unsubmitted merged round.

Out-of-sync detail merges replicas one at a time, IntelliJ-merge style (ADR 0025). A single toolbar row above the stage holds the common leading path segments collapsed to one label, every target of that managed project that has the item as a small two-line chip (label, then status — not a wide "label STATUS" line, and not a left-hand column: a 4th or 5th vertical column alongside the nav and the diff panes left too little width for any of them, and a lone `submit` button previously wasted a whole row by itself), and `submit`, all sharing that one row. A hold-reason clause, if any, is in the chip's tooltip. Each chip is `same as hub` (green, not opened — the live bytes already match), `merged` (already folded into the result), `current` (the one being merged now), or `pending` (not reached yet). The stage starts on the first replica that differs from hub: a `CodeMirror` merge view with hub-now on the left, an editable result in the middle (seeded from hub-now), and that replica-now on the right — line numbers, colored diff regions, connecting curves, collapsed unchanged stretches, and click-to-take arrows between panes are how you pull a changed region into the result, alongside manual edits. Chunk arrows read "accept this chunk" (CodeMirror's default "revert chunk" wording is overridden — nothing is being undone). Clicking `mark as merged` freezes the result as the new left side and advances to the next differing replica, now labeled `current` instead of `hub-now` since it carries the accumulated result rather than hub bytes. A binary path skips the diff editor (bytes cannot be merged): each round is a `keep current` / `take this replica` choice between hash-and-size cards, and the winner becomes the new current pick. Once every differing replica is merged, the stage shows a read-only review of the final result (or the winning hash/size for a binary path) so there is something to check before `submit`. `submit` is resolve: it sends the confirmed fact (the middle pane for text, or the pick's bytes for a binary path) to the daemon. The daemon writes those bytes as a new hub generation and copies them onto every replica of that path, including out-of-sync replicas, then clears out-of-sync for that path only. Isolated replica bytes that did not enter the result are not held. Live fan-out of other still-out-of-sync paths still skips those replicas. The nav row leaves once the path is resolved (the page reloads to remaining work, or none). If the daemon is down or the worker unit cannot take the op, submit fails, the error is shown, and the path stays open. Before submit, closing the page or leaving the path writes nothing. There is no project/path title in the toolbar — the highlighted nav row already says which path is open. `merge.py`'s ancestor-stash-aware hunks, `accept ancestor`, and `next`/`prev` conflict from the earlier design are gone — see ADR 0025. CodeMirror, its `merge` addon, and `diff_match_patch` are vendored static files served by the daemon at `/static/vendor/`; the resolve UI's own script and stylesheet are served at `/static/app.js` and `/static/app.css`. No CDN, no build step.

There is no restore shell and no discard shell. A held row lists that slot's files. A file that differs from the projection opens a read-only diff titled `target-now` and `held-copy`. Discard asks, then deletes that slot and leaves the projection. `start` warns without a question; `reload` warns.

---

## `blf logs` — Follow the Logs

Show a short window of recent work, then follow until interrupted. Ctrl-C stops following, not the daemon. A pipe prints the same lines as a terminal.

The set run directory holds three logs (`~/.blf/run/global/logs/` or `~/.blf/run/file-<sha256>/logs/`):

- `idle.log` — idle ticks, and when a tick applies, the apply, held-copy, and baseline persist lines that follow. A tick under 100ms that finds nothing is omitted. Every line names its worker unit.
- `requests.log` — each shell request and every step of the work that request caused, including a reload's catch-up. Every line names its worker unit.
- `daemon.log` — process start, the catch-up that belongs to start, ready, stop, and a failure that is neither an idle tick nor a shell request.

The daemon rotates each live file between lines once it is past 8 MiB (8388608 bytes). It keeps three older copies, named `idle.log.1`, `idle.log.2`, and `idle.log.3` (and the same for `requests` and `daemon`), and drops anything older. A file that is already over the cap moves to `.1` as one file. Rotation writes no log line.

`blf logs` prints the latest 40 included lines, merged by their write-time stamp, then lines written after that. Included lines are the whole request log, the whole daemon log, and idle lines other than a tick that found nothing (`live: tick` with `applied=false`). A tick that applied a path or changed out-of-sync stays, including its tick line. The opening window may read the live file and `.1`, `.2`, and `.3` to fill those 40 lines. The follow watches the live file only and reopens that path when the daemon replaces it.

Each printed line is prefixed with `[daemon]`, `[idle]`, or `[requests]`. On a terminal each name has a stable color. A pipe keeps the prefix and drops the color.

`blf logs requests`, `blf logs idle`, and `blf logs daemon` print that same selection from the named log, with no prefix. A tick that found nothing stays in the idle log file. The files in the logs directory, including the numbered copies, are the full record. There is no flag that prints a file from the first byte.

Each new line is stamped at write time with the daemon host's local timezone, offset, and milliseconds:

```
2026-09-21T18:55:09.184+08:00 daemon ready
```

A merged follow of a shell request:

```
[requests] 2026-09-21T18:55:09.184+08:00 request: start op=create path=notes.md cwd=/Users/me/project unit=notes queue_ms=2 op_ms=0 persist_ms=0
[requests] 2026-09-21T18:55:09.190+08:00 create: copy duration_ms=1 unit=notes
[requests] 2026-09-21T18:55:09.210+08:00 request: done op=create path=notes.md cwd=/Users/me/project unit=notes queue_ms=2 op_ms=11 persist_ms=14 exit=0
```

`request: start` and `request: done` carry `queue_ms`, `op_ms`, and `persist_ms` (`persist_ms` is absent on a dry-run). For one worker unit, those three times are the wall. A check or reload on several worker units lists each unit's duration. The shell transcript is not written here.

`blf daemon logs` is retired. It prints a line naming `blf logs` and does not follow a file.

### Syntax

```bash
blf logs
blf logs requests
blf logs idle
blf logs daemon
```

If the requested log is missing:

```
Daemon log not found
```

---

## `blf managed` — What Is Projected Here

Report, as JSON, what beyond-local-file projects into a directory: the target project that holds it, the managed projects that project into that target, and their items. It asks the running daemon, answers from the mappings it holds in memory (it never reads a mapping file), and opens no shell screen. A request sent while the daemon is in catch-up waits until it is ready, like the other shells.

### Syntax

```bash
blf managed [PATH]
blf managed --schema
```

`PATH` is an existing directory and defaults to the current directory. A relative `PATH` is joined to the current directory and normalized. Symlinks are not resolved. The target is the nearest ancestor-or-self of `PATH` that is a target project. A file or a missing path is a usage error.

`--schema` prints the JSON Schema (draft 2020-12) of the output and exits. It needs no daemon, and combining it with `PATH` is a usage error. The schema states what the command is for and describes every field.

### Output

```json
{
  "schema_version": 1,
  "path": "/Users/me/repo/src",
  "target": "/Users/me/repo",
  "is_target_root": false,
  "managed": true,
  "managed_projects": [
    {
      "name": "team-kit",
      "path": "/Users/me/team-kit",
      "git": {"is_repo": true, "root": "/Users/me/team-kit"},
      "items": [
        {"path": ".kiro/steering", "hub_path": "/Users/me/team-kit/.kiro/steering"}
      ],
      "item_patterns": [
        {"pattern": "module-*/docs/adr", "hub_pattern": "/Users/me/team-kit/module-*/docs/adr"}
      ]
    }
  ]
}
```

When no ancestor-or-self of `PATH` is a target project, `target` is `null`, `managed` is `false`, and `managed_projects` is empty. `managed` answers at the project level only. Whether one file is projected is answered by `items`. `git.root` is the nearest ancestor of the managed project that holds `.git`, and can be above the managed project directory.

`items` lists explicit entries only: declared literal paths and, for a sync-all mapping, the top-level names present in the managed project. Items yielded by an [item pattern](configuration-reference.md#item-patterns) are not listed. `item_patterns` lists each pattern the managed project declares for the target, in mapping order, as `pattern` (as written in the mapping) and `hub_pattern` (the managed project's absolute path, `/`, and the pattern). It is empty when there are none, and no matches are listed. The field is additive, and `schema_version` stays 1.

A target path belongs to the managed project when it equals an item path, sits under one, or its first N segments match an N-segment pattern. For a pattern match, substitute the same `*` matches into `hub_pattern` to get the hub path: `module-uc/docs/adr/0001.md` matches `module-*/docs/adr`, so its hub file is `/Users/me/team-kit/module-uc/docs/adr/0001.md`.

### Exit status

| Code | Meaning |
|------|---------|
| 0 | The daemon answered, including `managed: false`. |
| 1 | The command could not answer: daemon down, configuration set failed to load, or daemon error. Stdout is empty and the message goes to stderr. |
| 2 | Usage error (a `PATH` that is not an existing directory, or `--schema` given with `PATH`). |

### Program name

`blf` may run under another name on a machine that uses a development build. A caller that needs to run it, such as an agent skill, can use `$BLF_CMD` when set and `blf` otherwise. blf itself never reads `BLF_CMD`. See [Setting `BLF_CMD`](../README.md#setting-blf_cmd).

---

## `pattern add` — Replace Declared Entries with an Item Pattern

Rewrite a mapping so one [item pattern](configuration-reference.md#item-patterns) replaces the literal subpath entries it matches. Use it when you started with explicit entries (`module-uc/docs/adr`, `module-device/docs/adr`) and now see one shape repeated. It needs a running daemon.

### Syntax

```bash
blf pattern add [OPTIONS] PATTERN [PATH]
```

| Argument | Required | Description |
|----------|----------|-------------|
| `PATTERN` | Yes | The item pattern to declare, for example `"module-*/docs/adr"`. Quote it in the shell. |
| `PATH` | No | An existing directory. Defaults to the current directory. The target project that holds it is the scope, as in [`blf managed`](#blf-managed--what-is-projected-here). |

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `--dry-run` | Flag | Off | Print the plan and write nothing. |

### Behavior

1. The consumed entries are the literal entries, on that target project, that the pattern matches at full depth. Exactly one mapping owns the pattern. When the matches sit in more than one mapping (of one managed project or of several), the command exits 1 and names them: narrow the pattern.
2. Any other entry on the target that overlaps the pattern is rejected with a path both match, as at config load. No literal match is an error too: `pattern add` replaces declared entries, so a brand-new pattern is a manual edit followed by `blf daemon reload`.
3. The plan lists the consumed entries, the entries that exist nowhere (listed as `absent everywhere, no longer declared`), and the **extras**: items the pattern matches on the managed project or any target of the mapping that are not declared today.
4. When there are extras, the command asks `Apply? [y/N]`. Declining, or having no terminal, exits 1 and changes nothing. Without extras it applies at once.
5. The daemon re-checks the plan when it applies. If an extra appeared while you were deciding, it refuses with `the plan changed while you were deciding` and changes nothing.
6. It then rewrites the mapping file: the pattern goes after the last item pattern already in the list (first when there is none), the consumed lines are deleted, and no other entry moves. A trailing comment on a deleted line is dropped. A scalar `subpath` becomes a block list. A pattern that starts with `*` is written quoted. A flow-style list (`subpath: [a, b]`) is refused: rewrite it as a block list first.
7. The confirmed extras are adopted before the command returns, and the result lists them with their git exclude entries.

After a pattern add, [`revlink restore` and `remove`](#remove--permanently-remove-a-managed-item) are rejected for the consumed items, because only the pattern supplies them. `link check` no longer reports a consumed entry that existed nowhere.

### Example

```
$ blf pattern add "module-*/docs/adr"
docs-hub  (config.yml, mapping → /Users/me/work/app, /Users/me/work/app-fork)

Replace 3 entries with module-*/docs/adr:
  module-uc/docs/adr
  module-device/docs/adr
  module-old/docs/adr   absent everywhere, no longer declared

The pattern also matches 1 item that is not declared today. It will be adopted:
  module-new/docs/adr   on /Users/me/work/app-fork

Apply? [y/N]: y

Added module-*/docs/adr to /Users/me/mappings/config.yml, replacing 3 entries
Adopted module-new/docs/adr: copied to the hub, fanned out to 1 target
git exclude +module-new/docs/adr on 2 targets
```

A pattern that is already declared prints `module-*/docs/adr is already declared in docs-hub, nothing to add.` and exits 0.

### Exit status

| Code | Meaning |
|------|---------|
| 0 | Applied, a dry run, or the pattern was already declared. |
| 1 | Refused: daemon down, no matching entry, matches in several mappings, overlap, flow-style list, declined, no terminal with extras, or the plan changed. |
| 2 | `PATTERN` is not an item pattern (no `*`, or a rejected form such as `**`). |

---

## `daemon reload` — Apply Mapping Edits

Classify external mapping edits by diffing the configuration set's mapping files against the mapping snapshot, then commit them in the running daemon.

### Syntax

```bash
blf daemon reload
```

### Behavior

1. Fails if the daemon is not running.
2. Fails if two items on one target overlap (names equal, or one a path prefix of the other), naming both projects and both paths. An overlap that involves an item pattern ends with a path both entries match.
3. If the file already matches the snapshot: `Mappings already match the snapshot`.
4. Removals print one plan (project-remove, then target-remove, then item-remove, inner diffs subsumed) and require confirmation. Adds apply automatically after. Narrowing or removing an item pattern lists one item-remove per item it yielded, each row labelled ` (pattern '<pattern>')`. Replacing explicit entries with one pattern that yields the same items changes nothing. On a terminal that confirm is asked on the shell screen before the request is sent.
5. Decline commits nothing. No TTY when removals exist also commits nothing.
6. Warns about out-of-sync paths and held copies and continues. A no-diff reload with leftover rows prints `Mappings already match the snapshot` plus the warning lines and does not open a screen. An item pattern that matches no item prints `WARNING: item pattern '<pattern>' in <project> matches no item` and does not fail the reload.

The daemon does not watch mapping files. Internal mapping edits from `revlink` / `remove` do not go through reload.

#### Terminal

On a terminal, a reload that sends a request to the daemon opens a shell screen and leaves it up until you close it. The header names `daemon reload` and that managed project, or all projects when more than one worker unit's mappings changed. One row per worker unit whose mappings changed: state (`waiting`, `working`, `done`, or `failed`), the current item, and elapsed time. The header, the rows, and the hint stay put. Closing the screen restores the terminal and prints reload's result.

Before a request is sent, removal confirm uses `Enter: y/n` and `Ctrl+C: interrupt`. Ctrl+C closes the screen and sends nothing. While the request runs: `Ctrl+C: interrupt`. That prints `Interrupt this command?` with no input line. Interrupt confirm: `Enter: interrupt`, `Esc: resume`. After the reload finishes: `q: close`. Ctrl+C also closes but is not listed. Closing does not ask for confirmation.

A reload that never reaches the daemon and has no question stays plain text and does not open a screen. That includes `Mappings already match the snapshot` (with or without out-of-sync or held-copy warnings), and a daemon that is not running. A declined removal confirm is asked on the screen and then prints `Mapping changes were not applied`.

Without a terminal, reload prints its result only and does not wait for a key.

### Examples

```bash
# After editing a mapping file by hand
blf daemon reload
```

---

### `remove` — Permanently Remove a Managed Item

Permanently remove one managed item from the current target project and every validated projection.

#### Syntax

```bash
blf remove [OPTIONS] PATH
```

#### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `PATH` | Yes | Path to the managed file or directory to remove; it must be inside the current working directory. |

#### Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `--dry-run` | Flag | Off | Preview validation and cleanup without modifying files, Git excludes, or configuration. |
| `--force` | Flag | Off | Clear the declared item when a copy is absent or does not match. Deletes a remaining copy, strips git exclude, and drops the subpath. |

#### Behavior

Requires a running daemon. Run it inside the target.

1. Resolves the hub from PATH (contribution source): the unique item whose name equals PATH or is a prefix of it, and that item's managed project. Several managed projects targeting CWD is not CWD-level ambiguity.
2. Normalizes `PATH` and rejects paths outside the current working directory.
3. Preflights every configured projection that manages the exact item. A copy must match the managed item; a leftover blf symlink must still point at the managed copy. `--force` skips the absence and match checks and still deletes a remaining copy, including one whose bytes differ.
4. Deletes every projection that is present, removes its matching `.git/info/exclude` entry when applicable, then deletes the managed copy when it is present. An already-absent path is reported as absent.
5. Removes the item from participating selective `subpath` lists in the configuration. See the [Configuration Reference](configuration-reference.md) for mapping syntax.

An item supplied only by an [item pattern](configuration-reference.md#item-patterns) is rejected, with and without `--force`. A mapping that also lists the path literally supplies it itself.

Without `--force`, a failed preflight leaves all managed items and projections unchanged. `--force` still refuses a path that is not the declared item, an inaccessible target, a path reached through a directory symlink, and a git exclude file that cannot be read. If cleanup fails after preflight, it reports the recovery state and retains later destructive phases when possible. Forced remove does not ask.

#### Terminal

On a terminal, `remove` opens a shell screen and leaves it up until you close it, including a fast removal. The header names `remove` and PATH. One row shows this request's worker unit: managed project, state (`waiting`, `working`, `done`, or `failed`), the current step, and elapsed time. The header, the row, and the hint stay put. When the command finishes, the transcript fills the output (`Removed …`, `Deleted managed copy: …` or `Skipping absent managed copy: …`, and the rest, or the error text).

The input line is hidden except while a typed answer is required. It sits directly above the hint.

- While the request runs: `Ctrl+C: interrupt`. That prints `Interrupt this command?` with no input line.
- Interrupt confirm: `Enter: interrupt`, `Esc: resume`. Enter interrupts. Esc resumes. A second Ctrl+C does nothing.
- After the command finishes: `q: close`. Ctrl+C also closes but is not listed. Closing does not ask for confirmation.

Closing the screen restores the terminal and prints that same transcript. Without a terminal, `remove` prints the transcript and exits with the command's exit code. It does not draw a screen or wait for a key.

#### Examples

```bash
# Permanently remove a managed file from the current target project
blf remove .vscode/settings.json

# Preview the validation and cleanup actions
blf remove --dry-run .vscode/settings.json

# Clear a declared item whose copies are already gone, or that no longer match
blf remove --force .vscode/settings.json

# Singleton set
blf --config ~/my-dev-files/config.yml remove .vscode/settings.json
```

#### Error Cases

| Condition | Message |
|-----------|---------|
| PATH is not a managed item | `'{path}' is not a managed item` |
| PATH is supplied only by an item pattern | `Error: '<rel>' is supplied by pattern '<pattern>' in <project>. Delete it in the managed project or any target project to stop projecting it, or edit the pattern.` |
| No managed project targets CWD | `No managed project found for current directory: <cwd>` |
| Daemon is down | `Error: daemon is not running. Start it with: blf daemon start` |

### `link` — Link Management

`link` is the metaphor for a managed item that is visible in a target project. A link is always a physical copy.

```bash
blf link SUBCOMMAND [OPTIONS] [ARGUMENTS]
```

**Subcommands:**
- `check` — Verify copy projections and Git excludes

---

## `link check` — Verify Status

Check the status of copy projections and Git exclude entries for each project and target location. This is a daemon query: it hashes managed vs target **now**. Match is in-sync. Mismatch is labeled from the baseline when one exists (managed-changed / target-changed / both-changed). There is no `sync-state.yml`.

If the process is in phase `catch-up`, check waits until `ready` rather than failing.

On a terminal, `link check` opens a shell screen and leaves it up until you close it. The header names `link check` and the project, or all projects when no project is given. One row per worker unit that request uses: managed project, state (`waiting`, `working`, `done`, or `failed`), the current item, and elapsed time. Rows fill in as units finish. The header, the rows, and the hint stay put. The output scrolls. When the check finishes, the plain table fills the output. `--format verbose` stays line-oriented in that output. Closing the screen restores the terminal and prints that same result.

While the check runs: `Ctrl+C: interrupt`. That prints `Interrupt this command?` with no input line. Interrupt confirm: `Enter: interrupt`, `Esc: resume`. After the check finishes: `q: close`. Ctrl+C also closes but is not listed. Closing does not ask for confirmation.

Without a terminal, `link check` prints the table only and does not wait for a key.

### Syntax

```bash
blf link check [PROJECT_NAME] [OPTIONS]
```

### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `PROJECT_NAME` | No | Check only this project; omit to check all projects |

### Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `--extra-exclude` | Flag | Off | Show extra entries in `.git/info/exclude` |
| `--format FORMAT` | Choice | `table` | Output format: `table` or `verbose` |

### Output Formats

#### Table Format (Default)

Compact Rich table showing status for all projects and targets. The table is printed once at the end; it does not show `i/n` progress.

```bash
blf link check
```

**Output:**
```
┌─────────────┬─────────┬─────────┬──────────────────────────────────┐
│ Project     │ Exclude │ Copy    │ Target Path                      │
├─────────────┼─────────┼─────────┼──────────────────────────────────┤
│ project-a   │ ✓       │ ✓       │ /Users/user/workspace/project-a  │
│ project-b   │ ✓ (+1)  │ ✓       │ /Users/user/workspace/project-b  │
│ project-c   │ ✓       │ ✗ (1)   │ /Users/user/workspace/project-c  │
└─────────────┴─────────┴─────────┴──────────────────────────────────┘
```

A leftover blf symlink at a projection path is an incorrect copy (it becomes a copy on daemon catch-up). There is no Symlink column.

**Status indicators:**
- `✓` — All items correct
- `✓ (+N)` — All correct, N extra exclude entries
- `⚠ (N incorrect)` — N items exist but are not the expected copy (or leftover symlink points to the wrong source)
- `✗ (N missing)` — N items missing
- `✗ (N missing, M incorrect)` — N items missing and M items incorrect

#### Table Format with Extra Excludes

```bash
blf link check --extra-exclude
```

**Output:**
```
┌─────────────┬─────────┬─────────┬──────────────────────────────────┐
│ Project     │ Exclude │ Copy    │ Target Path                      │
├─────────────┼─────────┼─────────┼──────────────────────────────────┤
│ project-a   │ ✓       │ ✓       │ /Users/user/workspace/project-a  │
│ project-b   │ ✓ (+1)  │ ✓       │ /Users/user/workspace/project-b  │
└─────────────┴─────────┴─────────┴──────────────────────────────────┘

Extra exclude entries:
  project-b: old-file.txt
```

#### Verbose Format

Detailed per-project output printed as each result is processed.

```bash
blf link check --format verbose
```

**Output:**
```
Checking project-a -> /Users/user/workspace/project-a

Copy Status: ✓

Copy Sync Status:
  ✓ .kiro/hooks (in sync)
  ✓ .vscode/settings.json (in sync)
  ⚠ notes.md (target changed)

Git Exclude Status: ✓
```

An item yielded by an [item pattern](configuration-reference.md#item-patterns) is checked as one item like any other, and the verbose lists show the pattern after its name:

```
Copy Sync Status:
  ✓ module-uc/docs/adr (pattern 'module-*/docs/adr') (in sync)
```

The compact table is unchanged.

### Copy Status Indicators

| Status | Description |
|--------|-------------|
| `in sync` | Live hashes of managed and target match |
| `mismatch` | Hashes differ and there is no baseline to label which side moved |
| `managed changed` | Live mismatch; only the hub differs from baseline |
| `target changed` | Live mismatch; only the replica differs from baseline |
| `conflict - both changed` | Live mismatch; both sides differ from baseline |
| `missing` | Target copy doesn't exist |
| `not a copy` | Target path exists but is not a regular copy |

While the daemon is running, hub/fan-out applies these changes live. `link check` hashes now; it does not copy.

### Examples

```bash
# Check all projects (table format)
blf link check

# Check specific project
blf link check my-project

# Show extra exclude entries
blf link check --extra-exclude

# Verbose output
blf link check --format verbose

# Check specific project with verbose output
blf link check my-project --format verbose

# Singleton set (global option)
blf -c custom.yml link check

# All options combined
blf --config custom.yml link check my-project --extra-exclude --format verbose
```

## `revlink` — Manage Files Adopted into the Managed Workflow

`revlink` is a subcommand group with two operations: `create` adopts an existing file or
directory into the managed project as a copy projection, and `restore` is the inverse —
it unregisters the item and leaves the target file in place.

```bash
blf revlink SUBCOMMAND [OPTIONS] PATH
```

**Subcommands:**
- `create` — Adopt a real file or directory as a copy projection
- `restore` — Stop managing PATH and leave the target file in place

Both require a running daemon.

---

## `revlink create` — Adopt a File into the Managed Workflow

Convert an existing file or directory in the current working directory into a managed copy
projection. The original stays a regular file or directory. The daemon copies it into the
managed project (the hub), records Git exclude and config, then fans the hub
bytes out to other in-sync replicas of that managed project.

### Syntax

```bash
blf revlink create [OPTIONS] PATH
```

### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `PATH` | Yes | File or directory in the current working directory to convert |

### Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `--dry-run` | Flag | Off | Preview all actions without modifying the filesystem |
| `--force` | Flag | Off | Overwrite an existing destination in the managed project |

### Behavior

1. Resolves the configuration set (`--config` → `~/.blf/config` → CWD `config.yml`).
2. Rejects PATH, with exit 1 and before any hub question, when it overlaps an [item pattern](configuration-reference.md#item-patterns) of any managed project targeting CWD (PATH is matched by the pattern, sits under a match, or is a prefix of one): the daemon already projects it. Then chooses the hub. One managed project targeting CWD: no prompt. PATH already covered by an item: that contribution source, no prompt (then the existing already-covered error). Several hubs targeting CWD and PATH a new item: the same command asks for a 1-based managed project name on the shell screen before the request is sent. No TTY lists the names and exits 1. Ctrl+C on that question closes the screen and sends nothing.
3. Validates the source path (must exist, must not already be a symlink).
4. Copies the source to `<managed_project_path>/<relative-path>`. Nested symlink nodes inside a directory are copied as symlinks. Copy I/O failure is an error.
5. Leaves the original as a regular file or directory.
6. Adds the item name to `.git/info/exclude` if the current directory is a Git repository.
7. If the matched mapping uses selective projection (`subpath` list), appends the item name to that list in the mapping file so that the daemon and `link check` will manage it going forward. Mappings that project everything (no `subpath`) are unaffected.
8. Fans the hub copy out to other in-sync replicas of that managed project. If a replica already had different bytes, those bytes are stored under `~/.blf/held/<sha256 of the managed project path>/` (`create-overwrite`) and the hub overwrites the live path.

#### Terminal

On a terminal, `revlink create` opens a shell screen and leaves it up until you close it, including a fast create. When several hubs target CWD and PATH is new, the numbered hub choice is asked on that screen before the request is sent. The header names `revlink create` and PATH. One row shows this request's worker unit: managed project, state (`waiting`, `working`, `done`, or `failed`), the current step, and elapsed time. The header, the row, and the hint stay put. When the command finishes, the transcript fills the output (`Copying …`, `Target path left in place: …`, and the rest, or the error text).

The input line is hidden except while a typed answer is required. It sits directly above the hint.

- Before the request is sent: `Enter: 1-N` and `Ctrl+C: interrupt`. A hub choice is answered with its number. Anything else prints one line and the question stays open. Ctrl+C closes the screen and sends nothing.
- While the request runs: `Ctrl+C: interrupt`. That prints `Interrupt this command?` with no input line.
- Interrupt confirm: `Enter: interrupt`, `Esc: resume`. Enter interrupts. Esc resumes. A second Ctrl+C does nothing.
- After the command finishes: `q: close`. Ctrl+C also closes but is not listed. Closing does not ask for confirmation.

Closing the screen restores the terminal and prints that same transcript. Without a terminal, `revlink create` prints the transcript and exits with the command's exit code. It does not draw a screen or wait for a key.

### Examples

```bash
# Adopt a file into the managed project
blf revlink create myfile.txt

# Adopt a directory
blf revlink create .kiro/hooks

# Preview without making changes
blf revlink create --dry-run myfile.txt

# Overwrite an existing managed copy
blf revlink create --force myfile.txt

# Singleton set
blf -c ~/my-files/config.yml revlink create myfile.txt
```

When several managed projects contribute to CWD and PATH is new, those lines are output on the shell screen. Answer with the number. Create then continues on the chosen hub.

### Output

```
Copying /Users/user/project/myfile.txt -> /Users/user/my-files/project/myfile.txt
✓ Target path left in place: /Users/user/project/myfile.txt
Added 'myfile.txt' to .git/info/exclude
```

With `--dry-run`:

```
[dry-run] Copying /Users/user/project/myfile.txt -> /Users/user/my-files/project/myfile.txt
[dry-run] ✓ Target path left in place: /Users/user/project/myfile.txt
[dry-run] Added 'myfile.txt' to .git/info/exclude
```

### Error Cases

| Condition | Message |
|-----------|---------|
| PATH does not exist | `Error: Path does not exist: <path>` |
| PATH is already a symlink | `Error: Path is already a symlink: <path>` |
| Destination exists and `--force` not set | `Error: Destination already exists: <path>` |
| No managed project targets CWD | `No managed project found for current directory: <cwd>` |
| Several hubs target CWD, PATH is new | Numbered prompt, then `Choose a managed project:` |
| Several hubs target CWD, PATH is new, no TTY | `Error: more than one managed project contributes to this directory: <names>` |
| PATH already covered by an item | Uses that contribution source (no prompt); then the existing already-covered error |
| PATH overlaps an item pattern | `Error: '<rel>' is covered by pattern '<pattern>' in <project>; the daemon already projects it. Create or edit files under it in the managed project or any target project.` |
| Daemon is down | `Error: daemon is not running. Start it with: blf daemon start` |

---

## `revlink restore` — Stop Managing a Path

The inverse of `revlink create`. Given a path in the current working directory that is a
managed projection, `revlink restore` undoes create's fan-out: it deletes the managed
(hub) copy and other replicas' projections of that item, leaves PATH as a regular file or
directory, and removes the item from `.git/info/exclude` on every replica that stops
projecting it and from the config subpath list.

Leftover blf symlinks from older versions are still restorable: the symlink is removed and
the managed content is copied back as a regular file. Other replicas' projections of the
item are still deleted.

### Syntax

```bash
blf revlink restore [OPTIONS] PATH
```

### Arguments

| Argument | Required | Description |
|----------|----------|-------------|
| `PATH` | Yes | Projection in the current working directory to stop managing |

### Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `--dry-run` | Flag | Off | Preview all actions without modifying the filesystem |

### Behavior

1. Resolves the configuration set (`--config` → `~/.blf/config` → CWD `config.yml`).
2. Resolves the hub from PATH (contribution source). Run it inside the target. Several managed projects targeting CWD is not CWD-level ambiguity.
3. Validates the path (must exist as a regular file, directory, or leftover symlink; managed copy must exist). An item supplied only by an [item pattern](configuration-reference.md#item-patterns) is rejected. A mapping that also lists the path literally supplies it itself.
4. Leaves the requesting target's file in place (or, for a leftover symlink, replaces it with a real copy).
5. Deletes the managed copy (non-fatal if this fails — a warning is printed and the restore is still considered successful).
6. Deletes other replicas' projections of that item (the same destination set create fans out to).
7. Removes the item name from `.git/info/exclude` on every replica that stops projecting the item, including the requesting target whose file remains.
8. If the matched mapping uses selective projection (`subpath` list), removes the item name from that list in the mapping file.

#### Terminal

On a terminal, `revlink restore` opens a shell screen and leaves it up until you close it, including a fast restore. The header names `revlink restore` and PATH. One row shows this request's worker unit: managed project, state (`waiting`, `working`, `done`, or `failed`), the current step, and elapsed time. The header, the row, and the hint stay put. When the command finishes, the transcript fills the output (`Leaving target file in place: …`, `Managed copy deleted: …`, `Deleted replica copy: …` when other replicas had the item, and the rest, or the error text).

The input line is hidden except while a typed answer is required. It sits directly above the hint.

- While the request runs: `Ctrl+C: interrupt`. That prints `Interrupt this command?` with no input line.
- Interrupt confirm: `Enter: interrupt`, `Esc: resume`. Enter interrupts. Esc resumes. A second Ctrl+C does nothing.
- After the command finishes: `q: close`. Ctrl+C also closes but is not listed. Closing does not ask for confirmation.

Closing the screen restores the terminal and prints that same transcript. Without a terminal, `revlink restore` prints the transcript and exits with the command's exit code. It does not draw a screen or wait for a key.

### Examples

```bash
# Restore a file from the managed project
blf revlink restore myfile.txt

# Restore a directory
blf revlink restore .kiro/hooks

# Preview without making changes
blf revlink restore --dry-run myfile.txt

# Singleton set
blf -c ~/my-files/config.yml revlink restore myfile.txt
```

### Output

```
Leaving target file in place: /Users/user/alpha/myfile.txt
✓ Managed copy deleted: /Users/user/lab-app/myfile.txt
Deleted replica copy: /Users/user/example/myfile.txt
Removed 'myfile.txt' from .git/info/exclude
Removed 'myfile.txt' from config subpath list
```

With `--dry-run`:

```
[dry-run] Leaving target file in place: /Users/user/alpha/myfile.txt
[dry-run] ✓ Managed copy deleted: /Users/user/lab-app/myfile.txt
[dry-run] Deleted replica copy: /Users/user/example/myfile.txt
[dry-run] Removed 'myfile.txt' from .git/info/exclude
[dry-run] Removed 'myfile.txt' from config subpath list
```

### Error Cases

| Condition | Message |
|-----------|---------|
| PATH does not exist | `Error: Path does not exist: <path>` |
| PATH is not a restorable projection | `Error: Path is not a restorable projection: <path>` |
| PATH is not a managed item | `'{path}' is not a managed item` |
| PATH is supplied only by an item pattern | `Error: '<rel>' is supplied by pattern '<pattern>' in <project>. Delete it in the managed project or any target project to stop projecting it, or edit the pattern.` |
| Managed copy missing (leftover dangling symlink) | `Error: Dangling symlink: managed copy does not exist at <managed>` |
| Managed copy missing (regular path) | `Error: Managed copy does not exist at <managed>` |
| No managed project targets CWD | `No managed project found for current directory: <cwd>` |
| Daemon is down | `Error: daemon is not running. Start it with: blf daemon start` |

---

## `upgrade` — Self-Upgrade

Upgrade beyond-local-file to the latest version. Automatically detects whether the tool was
installed via `uv tool` or `pipx` and runs the appropriate upgrade command.

### Syntax

```bash
blf upgrade [OPTIONS]
```

### Options

| Option | Type | Default | Description |
|--------|------|---------|-------------|
| `--dry-run` | Flag | Off | Show the upgrade command without executing it |

### Detection Logic

The command inspects the active Python interpreter path (`sys.executable`) to determine the
install method:

| Detected path pattern | Install method | Upgrade command run |
|-----------------------|----------------|---------------------|
| `…/uv/tools/beyond-local-file/…` | `uv tool` | `uv tool install --upgrade beyond-local-file` |
| `…/pipx/venvs/beyond-local-file/…` | `pipx` | `pipx upgrade beyond-local-file` |
| Anything else | unknown | Prints manual instructions and exits 1 |

### Examples

```bash
# Upgrade to latest version
blf upgrade

# Preview what would be run (no changes made)
blf upgrade --dry-run
```

### Output

```
Detected install method: uv tool
Running: uv tool install --upgrade beyond-local-file
```

When the install method cannot be determined:

```
Cannot determine install method.
sys.executable: /path/to/python

Upgrade manually using the command that matches how you installed the tool:

  uv tool install --upgrade beyond-local-file
  pipx upgrade beyond-local-file
  uv tool install --upgrade git+https://github.com/xingyuli/beyond-local-file.git
```

---

## `debug notice` — Check the desktop notice

Send one desktop notice with the same sender the daemon uses, so you can see whether this machine shows it. The daemon does not need to be running. `BLF_NOTIFY` is ignored.

### Syntax

```bash
blf debug notice
```

### Behavior

The title is `blf: notice check`. The body is `If you can see this, the desktop notice works on this machine.` Exit 0 prints `Sent desktop notice: …` when the sender accepts the banner. On macOS that is `osascript` when this Python is not an app bundle, and the banner is attributed to Script Editor. How long it stays on screen follows Script Editor's Alert Style (Temporary or Persistent), described under [`daemon status`](#daemon-status--runtime-status). Exit 1 prints `Desktop notice was not shown: …` when the sender fails. A check does not change out-of-sync marks or held copies.

---

## Exit Codes

| Code | Description |
|------|-------------|
| `0` | Success |
| `1` | Error (invalid config, file not found, daemon down, etc.) |
| `2` | User aborted operation |

---

## Configuration Set

One daemon process loads one **configuration set** — the mapping yaml files that worker uses. The **global set** is the pointer list in `~/.blf/config`. `-c PATH` is a **singleton set** identified by that file's resolved path. With neither, `config.yml` in the current directory is a singleton set.

### Resolution order

The tool resolves which set to load in this order:

1. **`-c` / `--config` flag** — explicit mapping yaml; a singleton set
2. **`~/.blf/config`** — if present and it lists mapping yaml paths; the global set
3. **`config.yml`** in the current directory — a singleton set

Pid, port, log, mapping snapshot, and baseline live under `~/.blf/run/global/` (global set) or `~/.blf/run/file-<sha256 of the resolved mapping yaml>/` (singleton set). Held copies live under `~/.blf/held/<sha256 of the managed project path>/`. Mapping files stay where you keep them.

A mapping file already loaded by a running set is served by that process — `-c` does not start a second watcher. Starting a set that shares a mapping file with another running set is an error and names the owner.

`revlink`, `remove`, `link check`, and `daemon status|stop|logs` send that identity to the running daemon. They do not re-read mapping yaml; the worker uses last committed mappings. External yaml edits take effect through `daemon reload` (or classify-on-start).

`revlink`, `remove`, and `link check` without `-c` use the global process when `~/.blf/config` exists.

### `~/.blf/config` — Global pointer list

Create `~/.blf/config` to avoid specifying `--config` on every invocation, or to load several mapping files in **one** daemon process (for example personal and company projects):

```yaml
# ~/.blf/config — not itself a mapping document
config_file: ~/my-dev-files/config.yml

# OR several mapping files in one set (personal + company)
config_file:
  - ~/personal/config.yml
  - ~/company/config.yml
```

**Path formats supported:** absolute (`/path/to/config.yml`), tilde (`~/path/to/config.yml`), or relative to the home directory (`path/to/config.yml`).

**Disabling temporarily:** Comment out `config_file` to fall back to `config.yml` in CWD — no need to rename or delete the file:

```yaml
# config_file: ~/my-dev-files/config.yml  # temporarily disabled
```

**Several mapping files:** The global list is one configuration set, loaded by one OS process. Each managed project must appear in exactly one mapping file (identified by its absolute path). Duplicate managed project paths across files are an error.

`~/.blfrc` is not read.

See [Configuration Reference](configuration-reference.md) for mapping-file format documentation.

---

## Common Workflows

### Initial Setup

```bash
# 1. Create config.yml in your managed files directory
cd ~/my-dev-files
cat > config.yml << EOF
my-project: /Users/username/workspace/my-project
EOF

# 2. Start the daemon
blf daemon start

# 3. Verify
blf link check
```

### Daily Usage

```bash
# Keep the daemon running
blf daemon status

# Check copy status
blf link check

# After editing a mapping file by hand
blf daemon reload
```

### Troubleshooting

```bash
# Check status with verbose output
blf link check --format verbose

# Check for extra exclude entries
blf link check --extra-exclude

# Inspect out-of-sync and held copies
blf daemon status

# Follow daemon output
blf logs
```

---

## Environment

### Working Directory

With neither `-c` nor `~/.blf/config`, start the daemon from the directory that contains `config.yml`. With a global set, `link check` without `-c` talks to that one process from any directory. Shells that take a `PATH` (`revlink`, `remove`) run from the target project.

```bash
cd ~/my-dev-files
blf daemon start
blf link check
```

### Configuration set

See [Configuration set](#configuration-set). Override with `-c` or `--config`:

```bash
blf -c /path/to/custom.yml daemon start
blf --config /path/to/custom.yml link check
```

### Git Integration

For Git repositories, projected items are automatically added to `.git/info/exclude` (not `.gitignore`).

**Why `.git/info/exclude`?**
- Local to your repository
- Not committed to Git
- Doesn't affect other developers

---

## See Also

- **[Configuration Reference](configuration-reference.md)** - Complete configuration documentation
- **[Config Format Clarification](config-format-clarification.md)** - Format vs architecture concepts
- **[Platform Support](platform-support.md)** - Cross-platform compatibility
- **[Windows Support](windows-support.md)** - Windows-specific guide
- **[Main README](../README.md)** - Getting started guide
