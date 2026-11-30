# beyond-local-file

A tool for projecting shared files from a single managed directory into many target project directories as physical copies.

## Language

**Managed project**:
The directory that holds items projected into target projects. The tool may write it when adopting an item or when applying a change observed in a target project.
_Avoid_: Source project, host project, origin

**Target project**:
A directory that receives projected items from a managed project. The user works inside target projects day-to-day. Its path is its identity. A renamed directory is a different target project. A subdirectory of a target project is not one; the nearest ancestor-or-self that is one answers for it.
_Avoid_: Destination project, consumer project

**Replica**:
A place where an item's bytes live and are kept in agreement. There are two kinds: the **hub replica**, the managed project's tree (the hub is the managed project), and a **target replica**, a target project's tree. Used when talking about syncing; **Managed project** and **Target project** remain the names for the directories.
_Avoid_: Copy, node, peer

**Source replica**:
The replica a path change was observed on: the hub replica or a target replica. Fan-out never writes back to it. The idle and request logs name it on every apply.
_Avoid_: Origin, writer, contribution source, source project

**Item**:
A single file or directory inside a managed project that is projected into one or more target projects.
_Avoid_: File, resource, artifact

**Mapping**:
A declared relationship between a managed project and one or more target projects, with optional subpaths governing which items are projected. Several managed projects may contribute to one target when their items do not overlap.
_Avoid_: Configuration entry, rule, link definition

**Link**:
The abstraction that makes a managed item visible in a target project. A link is always realized as a physical copy at the projection path; that path is not a symlink to the hub. Nested symlink nodes inside a directory item are copied as symlinks (venv interpreters, relative ``python`` → ``python3.14``).
_Avoid_: Shortcut, alias, strategy

**Projection**:
The physical copy of a managed item that lives inside a target project.
_Avoid_: Sync, deploy, copy

**Configuration set**:
The mapping yaml files one daemon process loads, identified by one path. The **global set** is identified by ``~/.blf/config`` (the pointer list). ``-c PATH`` is a **singleton set** identified by that mapping file's resolved path. With neither, ``config.yml`` in the current directory is a singleton set.
_Avoid_: .blfrc, profile, config file (that name is the mapping yaml)

**Global config**:
``~/.blf/config`` — a pointer list of mapping yaml paths (the former ``~/.blfrc`` ``config_file`` list). It is not itself a mapping document.
_Avoid_: .blfrc

**Mapping file**:
A yaml document of managed-project mappings (typically ``config.yml``). Several mapping files may belong to one configuration set.
_Avoid_: global config, .blfrc

**Runtime home**:
``~/.blf/`` — daemon process state and held copies. Mapping files stay where the user keeps them. Resolution order for which set to load: ``-c`` / ``--config``, else the global config, else ``config.yml`` in CWD.
_Avoid_: hub-local .blf, state beside config.yml

**Set run directory**:
``~/.blf/run/global/`` for the global set; ``~/.blf/run/file-<sha256 of the resolved mapping yaml>/`` for a singleton set. Pid, port, the idle log, the request log, the daemon log, mapping snapshot, and item-document baseline live here.
_Avoid_: .blf next to config.yml

**Daemon**:
One OS process per configuration set. It catch-up's, then observes each managed project and target in that set, queues typed changes, writes the hub, fans out (excluding the source replica), and is the only writer of mappings that originate from blf commands. Two sets never watch the same mapping file at once.
_Avoid_: Coordinator, watcher, syncer, service, one process per mapping file

**Worker unit**:
The threading grain: one queue for **one managed project** (hub and every target). Idle observe, mailbox apply, catch-up, mutating shells, and resolve apply for that hub run as jobs on that queue. At most one job per worker unit. Distinct worker units run in parallel.
_Avoid_: Processing unit, thread per target, set-wide lock

**Mapping unit**:
The expanded **managed project × one target** for one mapping. Check rows, git exclude, and fan-out destinations. Not its own thread. A ConfigProject with M mappings and N total targets becomes M×N mapping units. Item names for a unit come from item discovery.
_Avoid_: Processing unit, worker unit, execution thread

**Daemon phase**:
``catch-up`` or ``ready``. The process accepts IPC in both phases. Live observation starts only in ``ready``. ``daemon start`` stays in the foreground until ``ready``. ``status`` always includes the pid. Other shells wait through ``catch-up``.
_Avoid_: starting, booting, warming

**Shell**:
A blf command that sends a request to the daemon. It does not copy, delete, or write mappings itself.
_Avoid_: Client, wrapper, frontend

**Target-project command**:
A shell that is run inside a target project and takes a PATH within it: `revlink create`, `revlink restore`, and `remove`. Every other command can be run from any directory.
_Avoid_: Local command, project command, global command

**Idle log**:
The record of idle observe. A tick that finds a change or takes time to look is recorded, together with the apply, held copy, and baseline persist that tick causes. A quick tick that finds nothing is absent.
_Avoid_: request log, daemon log, heartbeat

**Request log**:
The record of one shell request and every step of the work that request caused, including a reload's catch-up. A resolve UI write is recorded here too, as ``live: resolve out-of-sync`` or ``live: resolve held-copy``. Each entry names the worker unit. Queue wait, the operation, and persist are separate times.
_Avoid_: idle log, daemon log, access log

**Daemon log**:
The record of the daemon process lifecycle: coming up, the catch-up that belongs to start, ready, going down, and a failure that is neither an idle tick nor a shell request.
_Avoid_: combined log, the single worker log, idle log, request log

**Shell screen**:
The full-screen view a shell draws until the user closes it. A header names the command, one row per worker unit that request uses, and the plain result. The shell's questions are lines of that output. An input line appears only while a typed answer is required. A line at the very bottom lists the key combinations that apply right now. When a question decides whether a request is sent, the screen is already up. Closing it leaves the plain result in the terminal. A shell with no terminal has none. ``daemon stop``, ``upgrade``, ``managed``, and reading logs have none.
_Avoid_: status line, dashboard, resident screen

**Mapping snapshot**:
The daemon's last committed mappings for its configuration set, persisted in the set run directory so a crash still has a before-state. Start and reload diff the set's mapping files against it to see external mapping edits.
_Avoid_: Cache, checkpoint, in-memory config

**Baseline**:
The last recorded hashes and presence for each path on a managed project and its target projects, written after a successful apply or a completed catch-up. Persisted as item documents under ``baseline/<managed-project>/`` in the set run directory: ``files`` holds FILE items (hub and each target in the same document; a target's section lists the file items that target declares); a DIRECTORY item is nested ``files`` plus one document per child subtree (as a file; ``<child>/files`` when a nested declared item needs that path as a directory). A mutating shell rewrites only documents covering paths it changed. No baseline means that managed project has never completed a catch-up. A leftover ``baseline.yml`` is read until a successful document write unlinks it (a partial ``baseline/`` tree does not shadow yaml). After a write, the worker reuses the in-memory trees and does not re-parse documents on the next persist.
_Avoid_: Checkpoint, watermark, sync-state

**Fresh catch-up**:
Daemon start with no baseline in the set run directory: named install jobs make every projection match the managed project. A target replica that already has different bytes is held, then overwritten. An item that exists only on a target replica, declared or yielded by an item pattern, is adopted into the managed project and fanned out, as live observation and update catch-up do. IPC is already up (phase ``catch-up``); live observation begins at phase ``ready``.
_Avoid_: Reset, initial sync, first sync

**Update catch-up**:
Daemon start (or reload) with a baseline: idle observe against that baseline queues only paths that differ. IPC is already up; live observation begins at phase ``ready``. Not a reset.
_Avoid_: Resync, full sync, recover

**Reload**:
Classify external mapping edits by diffing the configuration set's mapping files against the mapping snapshot, then commit. Removals are confirmed as one plan, coarsest first (project-remove, then target-remove, then item-remove, with inner diffs subsumed); adds apply automatically after. `daemon start` classifies in the foreground when the files differ from the snapshot, then catch-up's (IPC is already up) until phase ``ready``; `daemon reload` runs it when the daemon is already ``ready``. Item changes are diffs of item sets, not of entry strings: replacing literals with an item pattern that yields the same items changes nothing, and an item removed while the daemon was down is still listed. A plan row for an item an item pattern yielded names that pattern. An item pattern that matches no item prints a WARNING and never fails start or reload. Decline (or no TTY when removals exist) commits nothing. The daemon does not watch mapping files. Internal mapping edits do not go through reload. Target-add catch-up on that commit is ADR 0036.
_Avoid_: Hot reload, config watch, live config

**Path change**:
A typed unit of work on a path under an item: create, update, delete, or symlink. A directory path is only that directory. A file or nested directory inside it is its own path change. `symlink` makes that one path a symlink node; paths beneath it are not path changes and are not stored. Idle observe discovers them; a shell request names them. Both apply the same way.
_Avoid_: Event, delta, mutation, symlinkify

**Mailbox**:
At most one not-yet-applied path change per (path, source replica). A later event from the same source replica replaces the pending change. Two source replicas dirty on the same path are not merged.
_Avoid_: Debounce, batch, buffer, timeout

**Fan-out**:
After a successful hub apply, copy or delete that path onto every in-sync target replica of the owning managed project except the source replica. The source already has the bytes. Target replicas of other managed projects are not written, even when they use the same item name.
_Avoid_: Broadcast, replicate, push, echo

**Generation**:
A counter on a file or a symlink. A directory node has no generation. Generation 0 is the first version the tool observed (install, fresh catch-up, rescan). It increments once per successful hub apply of that file or symlink after that. An idle tick that sees the file or symlink gone ends that generation, and the next idle tick that sees it starts at generation 1. A file and a symlink share the counter, so a change between them increments it when the base matches. A directory and a symlink do not: a new symlink starts at generation 1, and a symlink that becomes a directory ends its generation. A delete of a file or a symlink wins on the live path if the hub generation is at most 3 ahead of the replica's base. Past that window the symlink's link text is held. A directory base counts as 0. A directory delete does not use this window.
_Avoid_: Version, clock, timestamp

**Held copy**:
Bytes kept under ``~/.blf/held/<sha256 of the managed project path>/`` so a live path can change without losing the previous file. That tree is not an item and is never projected. Each held copy has a **hold reason**. `status` lists held copies; `reload` warns. **Discard** deletes that one held copy. There is no restore. A leftover ``.blf-held/`` inside a managed project is still skipped by discovery; new holds are not written there.
_Avoid_: Quarantine, trash, stash, lost+found, stale removal, hub-local .blf-held

**Discard**:
Deletion of one held copy from the resolve UI, for any hold reason. The page asks before the deletion. The projection stays, and an out-of-sync mark on that path stays. There is no discard shell. The request log names it ``live: resolve held-copy``.
_Avoid_: Restore, resolve, remove

**Hold reason**:
A stable clause naming why a held copy exists. WARNINGs and the resolve UI show it. Reasons: `create-overwrite` (installing an item replaced different bytes on a target replica), `delete-gap` (a file or symlink delete won past the generation window), `delete-overwrite` (a new target had different bytes for an item the hub does not have; those bytes were held and the projection removed), `kind-change` (a file became a directory, or a directory became a file, and the previous file bytes were held).
_Avoid_: Conflict type, error code, note

**Out-of-sync**:
A target replica is excluded from a path when its update lost to a different writer — another target replica, or a direct edit on the hub — or when fan-out skipped it because its disk bytes were not the expected base. A file becoming a directory, or a directory becoming a file, holds the previous file bytes and does not exclude a replica. A file and a symlink, or a directory and a symlink, apply when the base matches and exclude the replica when it does not. An excluded file is the file that replica still has. The same replica's later bytes apply as ordinary updates while its base still matches the hub. Fan-out of that path skips an excluded replica. Further path changes from it are discarded. The live path on the hub and on in-sync replicas keeps moving. Cleared when that replica's bytes match the hub again, when **resolve** overwrites that path, or when that target's baseline rows are dropped. `status` lists these; `reload` warns. Each mark has an **out-of-sync reason**.
_Avoid_: Freeze, conflict, diverge, partition

**Out-of-sync reason**:
A stable clause naming why a target replica is out-of-sync for a path. Status, WARNINGs, and the resolve UI show it. Reasons: `stale-base` (target update lost compare-and-swap), `fan-out-mismatch` (fan-out skipped because disk was not the expected base). The clause names the replica and the path. For a file or a symlink it also names the hub generation, and the winning replica when the mark was a lost compare-and-swap.
_Avoid_: Conflict type, error code, note, isolation reason

**Confirmed fact**:
The bytes chosen for a path in the resolve UI. Resolve writes them as the next hub generation.
_Avoid_: Merge result, winner, resolved content

**Resolve**:
A daemon write of the confirmed fact for one path: a new hub generation, every target replica of that item overwritten (including out-of-sync target replicas), and out-of-sync cleared for that path only. Discarded isolated bytes are not a held copy. The request log names it ``live: resolve out-of-sync``.
_Avoid_: Force-overwrite, sync, pick winner, merge

**Resolve UI**:
The localhost page the daemon serves while ready, opened from ``daemon status`` on a TTY. A **desktop notice** does not open it. It lists out-of-sync and held paths by managed project; out-of-sync detail produces a confirmed fact (see Sequential replica merge) and Submit is **resolve**. A held row lists each held copy's hold reason and that copy's files. One differing file opens at a time. The panes are titled ``target-now`` and ``held-copy``, with the relative path above them. A file that matches the projection does not open. That diff does not produce a confirmed fact. **Discard** asks, then deletes that copy. The request log names these writes ``live: resolve out-of-sync`` and ``live: resolve held-copy``. Discard does not clear an out-of-sync mark. When the row has nothing left, the page opens the next row, or shows none.
_Avoid_: Desktop app, isolation page, status screen, shell screen, source badge, replica switcher, 3-way ancestor merge

**Desktop notice**:
The daemon's OS banner when an out-of-sync mark or held copy is first persisted in this process. It names the kind, the managed project, and the path, not a replica basename, a reason clause, or a URL. ``status`` is still the door to the resolve UI.
_Avoid_: Notification, alert, warning, desktop app

**Debug**:
The command group for a probe. A probe exercises one mechanism and reports whether it worked. It does not read or change the configuration set, and it does not need the daemon. ``daemon status``, ``link check``, and ``logs`` stay outside it.
_Avoid_: doctor, inspect, diagnostic, diag

**Sequential replica merge**:
Producing a confirmed fact by folding one differing target replica at a time into the current left side, starting from hub-now. Target replicas already matching the hub are listed and skipped; a binary path picks a whole replica per round; Submit is **resolve**. A held copy's read-only diff is not this merge.
_Avoid_: 3-way merge, ancestor-aware hunk, accept-ancestor, hunk conflict, replica switcher

**Mapping change**:
A typed unit of work on mappings: item-add, item-remove, target-add, target-remove, project-add, or project-remove. Renaming a target directory is a target-remove of the old path and a target-add of the new path. A mutating shell splices the mapping yaml; apply writes disks.
_Avoid_: Config diff, reload delta

**Subpath**:
An entry in a mapping for selective projection: either an explicit item or an **item pattern**. When no subpaths are declared, all top-level items in the managed project are projected.
_Avoid_: Filter, include, path entry

**Item pattern**:
A subpath entry that contains ``*``. The daemon keeps the declared pattern and expands it against the present entries of the managed project and of every target of its mapping, at start, at reload, and on every idle observe tick, so a matching path that appears later is observed without a reload. The pattern is not an item: it is never projected and never recorded in the baseline. An item it yielded stays an item until its delete has been applied. A request to adopt a path the pattern covers is rejected, since the daemon already does. ``*`` stands for one or more characters of any kind, including ``.``, inside one path segment. A segment that is only ``*`` is any one segment, and it is never the last segment (``docs/*`` is rejected: ``docs`` already covers it). Depth is fixed: the pattern and a path it matches have the same number of segments. ``**`` is not allowed.
_Avoid_: Glob, wildcard path, regex, recursive pattern

**Pattern matches**:
The items each item pattern last matched, kept per managed project in ``pattern-matches.yml`` in the set run directory. It is a derived index: the baseline rows and the disks win when they disagree. A reload that removes or narrows a pattern lists its removals from it.
_Avoid_: Pattern map, pattern index, pattern snapshot

**Pattern add**:
Declare an item pattern in the one mapping that owns the literal entries it matches, replacing those entries. The items the mapping projects stay the same, plus any item the pattern newly matches on a replica, which the user confirms and the daemon adopts. A pattern that matches no declared literal is not a pattern add.
_Avoid_: Collapse, convert, generalize, merge

**Sync status**:
Whether a managed item and its projection match **right now** (live hashes). Match is in-sync. Mismatch is labeled from the baseline when one exists (managed-changed, target-changed, both-changed). There is no ``sync-state.yml`` and no manually-synced book from ``link sync``.
_Avoid_: Diff, state, status, sync-state

**Item discovery**:
The names a mapping contributes: the explicit subpaths of a selective mapping (on the hub or still missing), the entries each item pattern expands to, or the present top-level entries of the managed project for sync-all. Distinct from mapping expansion.
_Avoid_: File scanning, directory walk, item loading

**Mapping expansion**:
The pure structural transformation that converts a config with M mappings and N total targets into a flat list of mapping units. Independent of the filesystem and of item discovery — concerns only the shape of the config.
_Avoid_: Translation, flattening, config parsing

**Revlink**:
Create copies an item that already exists in a target project into the managed project, fans it out to the other targets of that hub, leaves the requesting target's file in place, and registers it as a projection. Restore is the inverse. Restore and remove resolve the hub from PATH's contribution source when several managed projects target the working directory. Create of a new item there interviews in the shell for a hub; an already-covered path uses that owner without a prompt.
_Avoid_: Adopt, import, reverse sync

**Restore**:
The inverse of create: unregister the item, delete the hub copy and the fan-out projections, leave the requesting target's file in place as an unmanaged local file.
_Avoid_: unadopt, reverse sync, unlink

**Remove**:
Delete the hub copy and every projection, including the requesting target's file, and drop the subpath. Unforced remove requires the managed copy to exist and the copies to match; forced remove clears that same set, including git exclude, when a copy is absent or unmatched, and deletes a remaining copy.
_Avoid_: unlink, unmap

**Git exclude**:
An entry in a target project's `.git/info/exclude` that prevents Git from tracking a projected item. The tool maintains these entries automatically alongside projections. An item an item pattern yields gets its own entry on every target when it is first observed, and loses it when its removal is observed.
_Avoid_: Gitignore entry, ignore rule

**Contribution source**:
The managed project that owns an item on a target. Derived at runtime from committed mappings after item discovery. Not persisted. A target path belongs to the unique item whose name equals that path or is a prefix of it; that item belongs to one managed project. Restore and remove use that owner. Create uses it to skip the hub interview when PATH is already an item.
_Avoid_: Overlay owner, source index, persisted owner

**Item overlap**:
Two items on the same target whose names are equal or one is a path prefix of the other (``local-file`` and ``local-file/devops/k8s.md``). Illegal across managed projects and within one project's subpaths. Start and reload fail and name both projects and both paths. Distinct siblings on one target (``.vscode`` and ``.kiro/hooks``) are allowed. Entries that are or contain an item pattern overlap when some path could match both (``*/adr`` and ``uc-*/adr``, or ``module-*`` and ``module-uc/docs/adr``); this is decided on the entries, whatever the hub holds, and only among entries that feed the same target.
_Avoid_: Collision, conflict, duplicate mapping

## Runtime

One daemon process loads one configuration set. Process state lives in the runtime home, not next to mapping files or inside managed projects.

A yaml file already loaded by a running set is served by that process (``-c`` is not a second watcher). Starting a set that shares a mapping file with another running set is an error.

Ready-path work uses the mapping snapshot and the worker's in-memory projects. Mapping files on disk are read at start, on reload, and after an internal splice. Shells resolve which set (attach on ``-c``) and send that identity; they do not re-read mapping yaml before IPC.

``link check`` hashes managed vs target now. A check with no project name is a job on every worker unit; the table is the merge. With a project name, that one unit. On a terminal the shell screen shows one row per worker unit that request uses, then the table. Closing the screen prints the table again. Non-TTY: table only.

Idle observe is recorded in the idle log. A shell request and every step it caused are recorded in the request log. Process start, the catch-up that belongs to start, ready, and stop are recorded in the daemon log. Stamps are written at millisecond resolution. ``blf logs`` shows a short recent window of the request log, the daemon log, and idle lines other than a tick that found nothing, each prefixed with its record, then follows lines as they are written. ``blf logs requests``, ``blf logs idle``, and ``blf logs daemon`` show that same selection from the named log, with no prefix. A tick that found nothing and was recorded because it took time stays in the idle log file. Each of the three logs keeps a bounded recent history in the set run directory. The shell transcript is not a substitute. See 0015, 0020, 0021, 0022, and 0033.

The accept thread binds the port and answers ``status``. It does not hash. Each worker unit has its own thread: idle observe of **that** unit's trees (15 s from the end of that unit's last idle observe, units staggered) and mutating work on that queue (shells routed by mapping snapshot / contribution source; resolve from the resolve UI). Idle observe discovers path changes and applies them. A mutating shell applies the mailbox (no scan) then the named job; it does not start an observe. Both wrappers share one apply. See 0030. On a terminal the shell screen stays up for the request. The hint names the keys for the current state: interrupt before send or while running, Enter to confirm an interrupt or Esc to resume, close after it finishes. A confirmed interrupt cancels a running request. Closing a finished screen prints the plain result. Ctrl+C also closes a finished screen and is not listed. On status, ``o`` opens the resolve UI and closes. Non-TTY: result only, no screen. See 0023. After persist, live observation continues from the new baseline without a reload scan. ``daemon reload`` catch-up jobs run only for worker units whose mappings changed. Two worker units splicing the same mapping yaml or ``.git/info/exclude`` take a lock per file so both writes survive.
