# Pattern add replaces declared entries with an item pattern, in a plan request and a commit request

`blf pattern add PATTERN [PATH]` rewrites a mapping so one item pattern replaces the literal entries it matches (ADR 0040). It exists for the user who started with literal entries and now sees one shape repeated. It never declares a pattern that replaces nothing: a brand-new pattern stays a manual edit followed by reload.

**Scope.** `PATH` is a directory, default the current directory, and the target project that holds it is the scope, as in `blf managed`. The consumed entries are the literal entries of selective mappings, on that target, that the pattern matches at full depth. Exactly one (managed project, mapping) declares the pattern. Matches in several owners, another entry that overlaps the pattern (0012, 0040), no matching literal, or a flow-style `subpath` list exit 1 and write nothing. A malformed or `*`-free `PATTERN` is a usage error (exit 2). A pattern already declared in the owning mapping exits 0. There is no interview for the owner, since the leftover literals of a second owner would overlap the new pattern anyway.

**Plan, then commit.** The shell sends two requests, because the daemon handler cannot prompt (0016).

1. The plan job runs on the owning worker unit and writes nothing. It returns the consumed entries, the entries absent from the hub and every target (no longer declared, listed without a prompt), and the extras: items the pattern matches on the hub or any target of the mapping that are not declared today.
2. The shell prompts only when extras exist. Decline, or no TTY with extras, exits 1 and commits nothing.
3. The commit job carries the confirmed extras. On the unit's thread no idle tick can interleave, so it recomputes the plan and refuses when the extras differ ("the plan changed, run again"). Otherwise it splices the yaml atomically, replaces the projects, runs one tick (`reason=add`) so the confirmed extras are adopted before the command returns, and persists the snapshot and `pattern-matches.yml`.

Idle ticks are not paused while the user decides. A pause would stall live sync of that managed project for as long as the prompt stays open. Re-verifying at commit gives the same safety.

**Yaml splice.** The pattern is written after the last item pattern already in the list, or first when there is none, so patterns read before the paths they cover. The consumed lines are deleted. No other entry moves. A trailing comment on a deleted line is dropped. A scalar `subpath` becomes a block list. A leading `*` is written quoted.

**Consequence.** `restore` and `remove` of a consumed item are rejected afterwards, because only the pattern supplies it (0040). `link check` no longer reports a consumed entry that was absent everywhere, so the plan line is the only record of it.

## Status

accepted

## Considered Options

- Infer the pattern from the literal entries, or offer suggestions. Rejected: `module-uc/docs/adr` and `module-device/docs/adr` fit `module-*/docs/adr` and `*/docs/adr`, and only the user knows which.
- Let the command declare a pattern that matches no literal. Rejected: the owning mapping would be unknown when several mappings target the project, and that needs an interview.
- Interview for the owner when several managed projects match. Rejected: the other owners' literals stay behind and overlap the pattern, so no answer produces a valid mapping.
- Pause idle ticks on the target project from the plan to the commit. Rejected: a unit runs jobs and idle ticks on one thread, so the pause blocks live sync during the prompt. Commit-time verification closes the same race.
- Leave extras to the next idle tick. Rejected: the user has just confirmed them, and the next tick can be 15 seconds away (cf. 0036, where nothing is confirmed).
- Replace the first consumed entry in place. Rejected: patterns cover more paths than literals, so they read better first.
- Name the command `collapse`. Rejected: it reads as the opposite of expanding a pattern into its matches.
