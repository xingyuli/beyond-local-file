# Beyond Local File

![Beyond Local File](docs/assets/banner-960x540.png)

Project your local dev files across projects as physical copies — without committing them to Git.

## Table of Contents

- [What is this?](#what-is-this)
- [Why not GNU Stow or chezmoi?](#why-not-gnu-stow-or-chezmoi)
- [Architecture: Tool and Data Separation](#architecture-tool-and-data-separation)
- [Installation](#installation)
- [Use with Agent Skills](#use-with-agent-skills)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [Available Commands](#available-commands)
- [Documentation](#documentation)
- [Important Notes](#important-notes)
- [Platform Support](#platform-support)
- [Contributing](#contributing)
- [How the author uses it](#how-the-author-uses-it)
- [License](#license)

## What is this?

In real-world development, local files accumulate that are genuinely useful but shouldn't be
committed to Git: HTTP client files with private environment variables, AI agent hooks and
steering documents, task runner configs referencing local paths, debug logs, scratch specs.
You want them in your project directory — your editor, your AI tools, your task runner all
expect them there — but not in the repository.

`beyond-local-file` manages these files centrally and projects them into your target projects
as physical copies (files and directories). It also automatically adds those projections to
each project's Git exclude list, so Git never sees them.

A few concrete things it handles that are hard to do with a shell script:

- Projecting an entire directory subtree (e.g., `.kiro/hooks/`) into multiple projects at once
- Keeping each target project's copies live while a daemon observes the hub and fans updates out
- Isolating a replica that loses an update (out-of-sync) instead of overwriting it
- Resolving an out-of-sync path from the browser so the confirmed fact lands on the hub and every replica
- Checking status across all managed projects at a glance (`blf link check`)

## 🎬 Quick Demo

![Demo](demo/demo.gif)

*Watch beyond-local-file in action: install from GitHub, project files into a target, and manage Git excludes automatically.*

## Why not GNU Stow or chezmoi?

**GNU Stow** and **chezmoi** are excellent tools for dotfiles management — organizing your personal configuration files (`.bashrc`, `.vimrc`, `.gitconfig`) across machines.

- **Stow** uses a package-based approach with CLI parameters to create symlinks from a stow directory to `$HOME`.
- **chezmoi** is a comprehensive dotfiles manager with templating, encryption, password manager integration, and Git-based sync across machines.

**beyond-local-file** is designed for a different use case: per-project development files that shouldn't be committed to Git. Instead of managing `$HOME` dotfiles, it projects local dev files (HTTP client configs, AI hooks, task runner configs) across multiple projects using a centralized `config.yml`. It handles Git excludes automatically. Every projection is a physical copy, so tools that refuse workspace-escape (Kiro) can read the files inside the target project.

**Use Stow/chezmoi for:** Personal dotfiles in `$HOME`  
**Use beyond-local-file for:** Local dev files across multiple projects with different layouts

For a detailed comparison with use case examples, see [docs/alternatives-comparison.md](docs/alternatives-comparison.md).

## Architecture: Tool and Data Separation

`beyond-local-file` follows a clean separation between the **tool** (code) and **managed projects** (data):

- **The tool** is the CLI application itself — installed once via `uvx` or `uv tool install`, lives in
  Python's site-packages, contains no user data.
- **Managed projects** are your directories containing the local development files you want to share —
  live wherever you choose, can be version-controlled separately, independent of the tool.

```
# Tool (installed via uvx)
~/.local/share/uv/tools/beyond-local-file/   # managed by uv

# Managed Projects (your data, separate repository)
~/my-dev-files/
├── config.yml
├── project-a/
│   └── test.http
└── project-b/
    └── dev-config.yml

# Target Projects (where physical copies are projected)
~/workspace/project-a/
└── test.http    # regular file, copied from ~/my-dev-files/project-a/test.http
```

`link` is the metaphor: a managed item is visible in a target project. The runtime is a daemon that copies, observes, and applies mapping changes. Each target project holds its own tree; there is no live inode sharing.

## Installation

### Recommended: `uv tool install` from PyPI

```bash
uv tool install beyond-local-file

# Update to latest version
uv tool install --upgrade beyond-local-file
# Or use the built-in upgrade command (auto-detects install method)
blf upgrade
```

### Alternative: `pipx` from PyPI

```bash
pipx install beyond-local-file

# Update
pipx upgrade beyond-local-file
# Or use the built-in upgrade command (auto-detects install method)
blf upgrade
```
### Install from GitHub (development version)

```bash
# Using uv
uv tool install git+https://github.com/xingyuli/beyond-local-file.git

# Using pipx
pipx install git+https://github.com/xingyuli/beyond-local-file.git
```

For development setup, see [docs/development.md](docs/development.md).

## Recommended: Put `blf` on PATH

The command name `beyond-local-file` is long. Create a short `blf` command as a script on your `PATH`, not as a shell alias. An alias exists only in interactive shells, so an agent skill or a script cannot run it.

```bash
mkdir -p ~/.local/bin
cat > ~/.local/bin/blf <<'EOF'
#!/bin/sh
exec beyond-local-file "$@"
EOF
chmod +x ~/.local/bin/blf
```

Make sure `~/.local/bin` is on your `PATH`. This documentation uses `blf` in all examples.

## Use with Agent Skills

The `setup-matt-pocock-skills` skill in the [`xingyuli/skills`](https://github.com/xingyuli/skills) fork asks `blf managed` which files this tool projects into a repo, then records the answer in the repo's `docs/agents/blf.md`. Upstream `mattpocock/skills` does not have this step, so install the fork.

1. Install beyond-local-file 0.10.0 or later. Earlier releases have no `blf managed`.
2. Install the skills, and include `setup-matt-pocock-skills` when the installer asks which to take:

   ```bash
   npx skills@latest add xingyuli/skills -a <agent>   # omit -a to choose
   ```

3. Start the daemon with `blf daemon start`. `blf managed` asks the running daemon and never starts it.
4. Run `/setup-matt-pocock-skills` from the target project root. When the skill asks which command runs beyond-local-file, answer with the name your agent can run: `blf`, or the value of `BLF_CMD`.

### Setting `BLF_CMD`

Set `BLF_CMD` when this machine runs a development build under another name, such as `blf_dev`. The skill reads it and falls back to `blf`. blf itself never reads it.

- Set it in `~/.zshenv` (or your shell's equivalent), because zsh reads that file for every shell, including the non-interactive shell an agent uses. `~/.zshrc` is read only by interactive shells.
- Make the value one executable name on `PATH`, such as `export BLF_CMD=blf_dev`. A value with arguments, or an alias, does not work, because zsh does not split an unquoted `$BLF_CMD` into words.
- To run a working tree, create a wrapper script. See [docs/development.md](docs/development.md#recommended-create-a-development-command).

## Quick Start

1. Create a `config.yml` in your managed projects directory:

```yaml
project-a:
  - /Users/username/workspace/project-a
  - /Users/username/workspace/project-a-fork

project-b: /Users/username/workspace/project-b
```

2. Start the daemon (the runtime that projects copies and keeps them live):

```bash
cd ~/my-dev-files
blf daemon start
```

`daemon start` stays in the foreground until phase `ready`. On a terminal it opens a shell screen through catch-up and leaves it up when the daemon is ready.

3. Check status:

```bash
blf link check
```

`link check`, `revlink create` / `restore`, and `remove` talk to the daemon. If it is down they fail with:

```
Error: daemon is not running. Start it with: blf daemon start
```

If the process is in phase `catch-up`, those shells wait until `ready` rather than failing.

## Configuration

The mapping file (`config.yml`) maps project names to target paths. Three formats are supported:

### 1. Simple string — single target

```yaml
project-a: /Users/username/workspace/project-a
```

### 2. Simple list — multiple targets

```yaml
project-b:
  - /Users/username/workspace/project-b
  - /Users/username/workspace/project-b-fork
```

### 3. Selective subpaths — project specific items only

```yaml
project-c:
  target: /Users/username/workspace/project-c
  subpath:
    - .kiro/hooks
    - .vscode/settings.json
```

Only the listed subpaths are projected. Intermediate directories are created automatically. Files and directories are both physical copies.

**Item patterns:** a subpath entry that contains `*` matches one or more characters inside one path segment, so one entry covers every module. The daemon adopts a new match without a reload. An entry that starts with `*` must be quoted, because YAML reads a leading `*` as an alias.

```yaml
project-c:
  target: /Users/username/workspace/project-c
  subpath:
    - module-*/docs/adr
    - "*/GLOSSARY.md"
```

See [Item patterns](docs/configuration-reference.md#item-patterns) for the rules and what is rejected. When entries of one shape pile up, `blf pattern add "module-*/docs/adr"` replaces them with the pattern.

**Multiple targets:** The `target` key accepts a string or list in all formats.

`copy: true` is not a valid option. Every projection is already a copy; leftover `copy: true` in a mapping or subpath entry is rejected at config load:

```
Unsupported option 'copy: true' (project: my-project, mapping: 1, key: copy)
```

For detailed examples, see [docs/configuration-reference.md](docs/configuration-reference.md).

### Configuration set

One daemon process loads one **configuration set** — the mapping yaml files that worker uses.

Resolution order:

1. `-c` / `--config PATH` — a **singleton set** identified by that file's resolved path
2. `~/.blf/config` — the **global set**, a pointer list of mapping yaml paths
3. `config.yml` in the current directory — a singleton set

```yaml
# ~/.blf/config — pointer list (not itself a mapping document)
config_file: ~/my-dev-files/config.yml

# Or combine personal and company mapping files in one daemon process
config_file:
  - ~/personal/config.yml
  - ~/company/config.yml
```

A mapping file already loaded by a running set is served by that process — `-c` does not start a second watcher. Starting a set that shares a mapping file with another running set is an error.

See [Configuration set](docs/cli-reference.md#configuration-set) in the CLI reference for full details.

## Available Commands

`blf --help` lists commands in two groups.

**Run anywhere** — works from any directory:

| Command | Description |
|---------|-------------|
| `blf daemon start` | Start the background runtime that copies, observes, and applies mappings |
| `blf daemon stop` | Stop the running daemon |
| `blf daemon status` | Show whether the daemon is running, plus out-of-sync paths and held copies |
| `blf daemon reload` | Apply external mapping edits from the set's mapping files |
| `blf link check [PROJECT]` | Check copy projections and Git excludes |
| `blf logs` | Show recent request, daemon, and idle work, then follow (Ctrl-C stops following, not the daemon) |
| `blf managed [PATH]` | Report as JSON what is projected into PATH (default: current directory). `--schema` prints the output's JSON Schema |
| `blf pattern add PATTERN [PATH]` | Replace the declared entries a pattern matches with that one [item pattern](docs/configuration-reference.md#item-patterns). `--dry-run` prints the plan only |
| `blf debug notice` | Send one desktop notice so you can see whether this machine shows it |
| `blf upgrade` | Upgrade to the latest version (auto-detects install method) |

**Run inside a target project** — `PATH` must be inside the current directory, which is the target project:

| Command | Description |
|---------|-------------|
| `blf revlink create PATH` | Adopt an existing file or directory as a copy projection |
| `blf revlink restore PATH` | Stop managing PATH and leave the target file in place |
| `blf remove PATH` | Permanently remove a managed item and its projections. `--force` clears it when a copy is absent or does not match |

There is no `link sync`. The daemon is the runtime.

A caller that runs `blf` for you, such as an agent skill, can read the program name from `BLF_CMD` and fall back to `blf`. blf itself never reads it. See [Setting `BLF_CMD`](#setting-blf_cmd).

### Live updates, out-of-sync, and held copies

The managed project is the hub. After a successful hub apply, the daemon fans the change out to the other in-sync replicas of that managed project.

When a change cannot be applied cleanly, the daemon does not lose data. It does one of two things, each with a stable reason:

- **Held copy**: the live path moves on and the replaced bytes are kept under `~/.blf/held/<sha256 of the managed project path>/`.
- **Out-of-sync**: one target replica is excluded from one path. Fan-out skips it and its further edits to that path are discarded. The hub and the other target replicas keep moving.

`blf daemon status` lists both. `reload` warns and asks you to continue. On a TTY, `o` on status opens the resolve UI; Submit writes the confirmed fact as a new hub generation onto every target replica of that path. The reasons and examples are in [Live sync edge cases](docs/live-sync-edge-cases.md).

When an out-of-sync mark or held copy is first persisted, the daemon shows a desktop notice naming the kind, the managed project, and the path. It does not open the resolve UI. `BLF_NOTIFY=0` turns notices off. On macOS the notice is posted as Script Editor. Alert Style **Temporary** lets the banner leave after a few seconds; **Persistent** keeps it until you close it. The tool leaves that setting as you set it.

### Mapping edits

Edit a mapping file by hand, then run `blf daemon start` (if the daemon is down) or `blf daemon reload` (if it is already up). Adds apply automatically. Removals print one plan and require confirmation; decline commits nothing. The daemon does not watch mapping files.

For full option details and usage examples, see [docs/cli-reference.md](docs/cli-reference.md).

## Documentation

Comprehensive documentation is available in the [docs/](docs/) directory:

- **[Documentation Hub](docs/README.md)** - Complete documentation index
- **[Configuration Reference](docs/configuration-reference.md)** - Complete configuration documentation
- **[CLI Reference](docs/cli-reference.md)** - Complete command-line interface documentation
- **[Shell Completion](docs/shell-completion.md)** - Tab completion setup for bash, zsh, and fish
- **[Config Format Guide](docs/config-format-clarification.md)** - Understanding configuration
- **[Live Sync Edge Cases](docs/live-sync-edge-cases.md)** - Every held-copy and out-of-sync reason, with examples
- **[Architecture Design](docs/architecture-design.md)** - Internal architecture
- **[Platform Support](docs/platform-support.md)** - Cross-platform compatibility
- **[Windows Support](docs/windows-support.md)** - Windows-specific guide
- **[Development Guide](docs/development.md)** - Contributing and development

## Important Notes

- Every projection is a regular file or directory inside the target project
- Leftover blf symlinks from older versions become copies on the first daemon catch-up
- Only use in local development environments; do not commit projected copies to Git
- If you move the managed project, restart the daemon so catch-up can rewrite projections
- Shells (`link check`, `revlink`, `remove`) require a running daemon

## Platform Support

Tested on macOS, Linux, and Windows 10. See [docs/platform-support.md](docs/platform-support.md) for details.

Projections are copies, so Windows Developer Mode is not required for ordinary files and directories. Enable it when a directory item contains nested symlinks (venv interpreters). See [docs/windows-support.md](docs/windows-support.md) for path and install notes.

## Contributing

Contributions are welcome! See [docs/development.md](docs/development.md) for development setup and guidelines.

## How the author uses it

I maintain two managed-project repos with `beyond-local-file` — one for personal GitHub
projects (`viclau-local-files`, a private repo), one for company work. They're completely
independent, each with its own `config.yml`, and the tool doesn't need to know about either.

The company-scoped repo's most involved config entry projects an entire AI-assisted development
environment into a backend project: Kiro hooks for code review, requirement breakdown, and
weekly report generation; `.qoder` agent definitions, rules, and skills; `.vscode` settings;
a `Taskfile.yml` with build and deploy tasks; and a structured `local-file/` directory that
AI agents read and write into during development. Those trees are physical copies, including
directory items such as `.kiro/hooks`, so tools that refuse workspace-escape can read them
inside the target workspace.

The personal repo has a single entry: `beyond-local-file` itself. The tool manages its own
development environment — a local task tracker, per-release archived changelogs, and an
agentic workspace for drafts and analysis — none of it committed to the main repo.

## License

MIT License — see the LICENSE file for details.
