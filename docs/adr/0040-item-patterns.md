# Item patterns: static overlap, expansion from every replica

A subpath entry that contains `*` is an **item pattern**. The daemon keeps the declared pattern and expands it against the present entries of the managed project and of every target of its mapping. It re-expands at start, at reload, and on every idle observe tick, so a module directory that appears later is observed without a reload. Downstream work (projection, baseline, git exclude, fan-out) sees only the items a pattern yields. The pattern is never an item.

**Grammar.** `*` stands for one or more characters of any kind, including `.`, inside one path segment. A segment that is only `*` is any one segment and is never the last one (`docs/*` is rejected: `docs` already covers it). Depth is fixed. `**` is rejected, because a token that spans segments makes overlap hard to state and hard to read. An entry containing `*` is also rejected at config load when it has an empty segment, a `.` or `..` segment, or an absolute path, so expansion never leaves the hub or target root. A start-of-entry `*` is a YAML alias indicator, so the entry is quoted (`"*/adr"`). The mapping files stay standard YAML.

**Overlap is decided on the entries.** Two entries on one target overlap when some path could match both, or when the first N segments of the longer one could match the shorter (`*/adr` and `uc-*/adr`; `module-*` and `module-uc/docs/adr`). The check does not look at the hub, so a directory that appears later cannot create an overlap the daemon would have to arbitrate at runtime (0012, 0014). The error names both entries and a witness path. Entries that feed different targets never interact.

**Adoption.** A match found on one replica is adopted. A create on the hub fans out. A create on a target is copied to the hub first, then fans out to the other targets. Fresh and update catch-up adopt an item that exists only on a target replica, declared or pattern-yielded. A newly added target keeps the `delete-overwrite` hold (0011, 0028). This also fixes fresh catch-up for literal items, which used to leave a target-only item orphaned.

**Commands.** `revlink create` is rejected for a path that overlaps a pattern, since the daemon already projects it. `revlink restore` and `remove` are rejected for an item only a pattern supplies, with a message to delete it in the managed project or any target project. `blf managed` gains an `item_patterns` array and keeps the `items` contract (0039). `link check` keeps one row per matched item and shows the pattern.

**Persistence.** The daemon writes `pattern-matches.yml` in the set run directory: per managed project, per pattern, the items it last matched. It is a derived index. The baseline rows and the disks win when they disagree, and it is rebuilt from them. A reload that removes or narrows a pattern lists its removals from it. The baseline layout and `mapping-snapshot.yml` do not change. An item a pattern yields gets a git exclude entry on every target when first observed, and loses it when its removal is observed.

## Status

accepted

## Considered Options

- Check overlap on the expanded items only. Rejected: a new hub directory could make two entries collide while the daemon runs, and nothing arbitrates which hub owns the path. The resolve UI settles byte conflicts, not ownership.
- Expand against the hub only. Rejected: a path first created on a target would never become an item, and the daemon could not adopt it.
- Expand only at start and reload, as sync-all does. Rejected: a new module would not project, with no message, until a restart or an unrelated mutation.
- Shard the baseline by pattern. Rejected: percent-encoded directory names (`*` is illegal in Windows names) and a physical move on every pattern change. A separate derived index gives the same lookups with no layout change.
- Allow `**`. Rejected: it spans segments, so overlap between entries is harder to state and to read.
- Accept an unquoted leading `*` through a YAML dialect loader. Rejected: it breaks anchors and aliases, and editors and linters would flag the mapping files.
