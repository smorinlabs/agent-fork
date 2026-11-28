# agent-fork

**Forking a session is easy; forking your files isn't. This Claude Code /
Codex skill gives the forked session its own branch and worktree with every
uncommitted file copied and verified.**

[![CI](https://github.com/smorinlabs/agent-fork/actions/workflows/ci.yml/badge.svg)](https://github.com/smorinlabs/agent-fork/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](https://github.com/smorinlabs/agent-fork/blob/main/LICENSE)

You are deep in a Claude Code, Codex, Muse, OpenCode, or borg1 session. The agent has context you do not
want to rebuild, and your working tree is full of uncommitted work. Now you want
to try a *second* approach — without stashing, without losing the first one, and
without starting the conversation over.

The `agent-fork` skill does that without leaving the conversation. Type
`/agent-fork try-redis` (Claude Code) or `$agent-fork try-redis` (Codex) and it
creates a new branch and a linked Git worktree, copies your current staged,
unstaged, and untracked files into it, verifies the copy matched, and prints
the exact command that continues *this conversation* in that new worktree. Your
original worktree and session are never touched.

Underneath the skill is a standalone `agent-fork` CLI that does the same work
from any terminal. Outside an agent session it prints a `cd` command instead of
a session-continuation command, so the same tool covers plain Git workflows.

## Demo

From inside your Claude Code or Codex session (the skill installs into those two; inside OpenCode, run the `agent-fork` CLI):

```text
/agent-fork try-redis       # fork without leaving the conversation
```

Don't have the skill yet? One command installs it for both agents:

```bash
npx skills@latest add smorinlabs/agent-fork
```

The skill previews the fork — target branch, destination worktree, the files it
would carry — and asks for confirmation before creating anything. It drives the
CLI below, which works directly from a terminal too:

```console
$ agent-fork fork try-redis --dry-run
branch: create fork/try-redis
worktree: create /Users/you/code/myapp-fork-try-redis
files-to-carry: staged=3 unstaged=7 untracked=2 ignored=0
setup-hook: none
paste command: cd /Users/you/code/myapp-fork-try-redis && claude --session-id 9b74b9f2-f3d2-4060-b233-0121ac17ed7c --resume c854b79c-16b2-4863-a095-03d35d195ec9 --fork-session -n try-redis
validation: local-only; no mutation performed
```

Drop `--dry-run` and the fork is created. Paste the final line into a fresh
terminal and the agent picks up where it left off — same context, new branch,
your uncommitted work already there.

## The skill

The full set of skill invocations:

```text
/agent-fork try-redis       # explicit fork name
/agent-fork try-redis --now # fork immediately, no confirmation
/agent-fork                 # fork with context-aware naming
/agent-fork --session       # inspect this agent session
/agent-fork --session-only  # print only the native session-fork command
```

Codex invokes the same skill as `$agent-fork`; every form above is otherwise
identical.

The skill delegates operations to the CLI. It first validates a session
inspection, then uses the selected runner for the operation's command:

| Skill form | CLI call | Result |
|---|---|---|
| The fork forms | `agent-fork fork ... --require-agent --json` | The branch, the worktree, and the paste command |
| `--session` | `agent-fork session --json` | The session inspection plus its transcript path and its native fork and resume commands |
| `--session-only` | `agent-fork session --json` | Only that native fork command |

The fork's name comes from one of three places:

- A name hint you typed is normalized to lowercase kebab-case
  (`"Review Auth"` becomes `review-auth`).
- With no hint on a topic branch — an ordinary feature branch — the CLI
  derives the name automatically (dated, with a suffix if it collides).
- With no hint on the default branch, a detached HEAD, or an unclassifiable
  branch, the skill proposes a name from the conversation.

Every fork is confirmed before it exists: the skill runs a dry run, shows you
the target branch, the destination worktree, and the files it would carry,
and creates the fork only after you approve. `--now` skips that confirmation;
the name is still chosen the same way.

The skill uses the installed `agent-fork` CLI when its output supports the
requested operation. If the CLI is missing or lacks a required field, the
assistant runs the operation through `uvx` from the official Git repository.
It uses `uv tool run` when only `uv` is available. Fetching the tool does not
add a confirmation question; the environment's execution permissions apply.

The assistant resolves one source commit and keeps the same command prefix
for inspection, the fork preview, and an authorized fork. A temporary run
does not replace the installed CLI. You can also ask the assistant to install
or upgrade it permanently, or to use a confirmed local checkout through
`uv run --project`. That checkout supplies the code while the command runs
in your active repository. The skill checks the reported directory before
accepting an inspection or proceeding to a fork.

Two limits are deliberate: the skill accepts no CLI flags beyond the forms
above (advanced flags are for direct CLI use), and the two inspection forms
always use the active session's directory (there is no directory option).

The skill ships as one copy: the Agent Skills artifact at
`.agents/skills/agent-fork` in this repository. Codex discovers it there as
`$agent-fork`; Claude Code discovers the same files through the repository's
`.claude/skills/agent-fork` symlink as `/agent-fork`. The user-level installs
above create the same two links under your home directory. The plugin manifests (`.claude-plugin/` for Claude
Code, `.codex-plugin/` for Codex) and the repo-root `skills/` directory all
point at that same artifact.

## Install

The skill installs with one command, for Claude Code and Codex at once:

```bash
npx skills@latest add smorinlabs/agent-fork
```

Claude Code can install it as a plugin instead — this repository is its own
marketplace:

```text
/plugin marketplace add smorinlabs/agent-fork
/plugin install agent-fork@agent-fork
```

### Optional: install the CLI

The skill can run the CLI through `uvx`, so a permanent installation is
optional. To make `agent-fork` available directly in any terminal, ask the
assistant to install it or run:

```bash
uv tool install git+https://github.com/smorinlabs/agent-fork
```

Or inspect the current session in a temporary tool environment. `--isolated`
avoids an older installed CLI; `--refresh` refreshes the cached source:

```bash
uvx --isolated --refresh --from git+https://github.com/smorinlabs/agent-fork agent-fork session --json
```

> After PyPI publication the no-install command becomes simply
> `uvx agent-fork`.

**Requirements:** Python 3.11+ and Git 2.19+. Forking an agent session
additionally needs Claude Code 2.0.73+, Codex 0.95+ (Codex's native `fork`
itself requires 0.81+), Muse Code (verified with 1.4.20; no minimum is
enforced), OpenCode with its background service (verified with 2.2.7; no
minimum is enforced), or borg1 (verified with 1.0.5; no minimum is enforced).
Run `agent-fork doctor` to check the CLIs at once.

### Alternative: local skill install

If you would rather not use the npx installer or the plugin, clone the
repository and symlink the canonical artifact into the user-level skill
directories for both agents:

```bash
git clone https://github.com/smorinlabs/agent-fork
cd agent-fork
mkdir -p ~/.claude/skills ~/.agents/skills
ln -sfn "$PWD/.agents/skills/agent-fork" ~/.claude/skills/agent-fork
ln -sfn "$PWD/.agents/skills/agent-fork" ~/.agents/skills/agent-fork
```

Claude Code then discovers it as `/agent-fork` and Codex as `$agent-fork`.

### Dev mode

Run these commands from the repository root. The editable `uv` tool install
keeps the command connected to this checkout; skill placement uses the same
two symlinks shown above.

```bash
uv tool install --editable --force .
mkdir -p ~/.claude/skills ~/.agents/skills
ln -sfn "$PWD/.agents/skills/agent-fork" ~/.claude/skills/agent-fork
ln -sfn "$PWD/.agents/skills/agent-fork" ~/.agents/skills/agent-fork
```

Verify the installed version and both placements:

```bash
agent-fork --version
readlink ~/.claude/skills/agent-fork ~/.agents/skills/agent-fork
```

The version command must print `agent-fork 1.6.0`. <!-- x-release-please-version -->
Both symlinks must resolve
to this repository's `.agents/skills/agent-fork` directory.

### Uninstall

```bash
uv tool uninstall agent-fork
npx skills@latest remove agent-fork
```

A symlink install is removed with
`rm ~/.claude/skills/agent-fork ~/.agents/skills/agent-fork`; a plugin install
with `/plugin uninstall agent-fork`.

## Quickstart

Inside a session, just type `/agent-fork` — the commands below are the
direct-CLI equivalents:

```bash
agent-fork doctor              # confirm Git, agent CLIs, config, XDG paths, setup hook
agent-fork fork try-redis      # create the fork, print the paste command
agent-fork session             # inspect context and print native fork/resume commands
agent-fork list                # see the forks you have created
agent-fork cleanup try-redis --yes   # remove one when you are done
```

## How it works

1. **Detect** the agent and parent session from `CLAUDE_CODE_SESSION_ID`,
   `CODEX_THREAD_ID`, `MUSE_SESSION_ID`, `OPENCODE_SESSION_ID`, or
   `BORG1_SESSION_ID` — or accept both explicitly as
   flags.
2. **Anchor** to the parent's current commit and create the fork branch.
3. **Create** a linked Git worktree at the destination.
4. **Copy** staged, then unstaged, then untracked files into it, preserving
   symlinks and the executable bit — then, per gitlink, carry each submodule
   the same way, recursively (see [Submodules](#submodules)).
5. **Verify** that the new worktree matches what was promised — Git-visible
   state, and the contents themselves: staged entries, file types, permissions,
   symlink targets, and a checksum of every carried file. The parent is
   snapshotted before the fork starts and rechecked afterwards, so a file that
   changes mid-fork fails rather than producing an ambiguous copy. A failed
   check rolls the fork back and reports exactly what to do.
6. **Emit** the launch command for the detected agent, and record the fork in a
   local registry so `list` and `cleanup` can find it later.

Why not just `git worktree add`? That gives you an empty worktree at `HEAD`.
`agent-fork` carries your uncommitted work across, proves the copy is faithful,
rolls back cleanly when it is not, and continues the agent conversation rather
than starting a new one.

## Command reference

| Command | Purpose |
|---|---|
| `agent-fork fork [NAME]` | Create a verified branch and worktree; print the paste command |
| `agent-fork session [validate]` | Inspect session evidence, construct its native fork and resume commands, or assert expected identity and lineage |
| `agent-fork list` | List forks created by `agent-fork` |
| `agent-fork cleanup <name\|branch\|worktree> --yes` | Remove a registered fork |
| `agent-fork prune [--dry-run] --yes` | Remove registry records that are gone or unusable; never touches a worktree |
| `agent-fork doctor` | Diagnose Git, agent, config, and XDG readiness, plus whether this repository's setup hook would run |
| `agent-fork config view\|get\|set\|validate` | Inspect or update configuration |
| `agent-fork completion bash\|zsh\|fish` | Generate a shell completion script |
| `agent-fork help [command]` | Show help for a command |

Global options: `-V/--version`, `-v/--verbose`, `-q/--quiet`, `--debug`, and
`--config PATH`. Commands that emit formatted results (`fork`, `list`,
`session`, `cleanup`, `doctor`, and `config view`) accept
`-o/--output {text,json}` and default to `text`; `--json` is an alias for
`-o json`.

`cleanup` acts only on a fork the invoking repository actually has. A registry
record names a candidate; the repository's live worktree list decides whether
that record still describes reality. A record whose worktree and branch are not
a live pair here is refused with `cleanup_registry_stale`, whether it belongs to
a different repository or to a fork that has since been removed — and `--force`
does not override that refusal, because it is the only evidence that the
worktree still belongs to the repository its record names. If several records
claim one target, `cleanup` refuses with `cleanup_registry_ambiguous` rather
than choosing. A target with no record, reached with `--force`, is checked again
after you confirm: if its worktree is now on another branch, or its path now
belongs to a different worktree, `cleanup` refuses with `cleanup_target_changed`
and removes nothing.

Two consequences are worth knowing. **Run `cleanup <name>` from inside the
repository**: a fork name is resolved against the invoking repository, so the
same name may legitimately exist in several repositories and outside a
repository there is nothing to resolve against. And **a record left behind by a
worktree you deleted yourself is cleared with `agent-fork prune`**, which
changes only the registry — it never removes a worktree or a branch. `prune`
removes a record when nothing is at its recorded path, and when the record
predates the repository field and so cannot identify its fork; a path now occupied
by something else is reported and kept, because that may be another
repository's live worktree.

`cleanup` is not atomic across Git's worktree removal, branch deletion, and the
registry update: an interruption can leave only some of those steps complete.
During that destructive section, SIGINT or SIGTERM kills the active Git process
group and exits `130` or `143` with a partial-removal warning. There is no
attempt to restore files Git already removed. Inspect the worktree and branch;
if the worktree is gone but its registry record remains, run
`agent-fork prune`.

`cleanup` always inspects the
target for uncommitted changes and commits that are not reachable from a remote.
Without the matching override, it refuses and lists up to 10 at-risk paths or
commits before reporting how many additional entries were omitted. Untracked
paths are grouped separately from modified paths.

`--force` keeps its 1.x behavior: it extends targeting beyond registered forks
and overrides both Git safety guards. `--allow-dirty` and `--allow-unpushed`
override only their named guard. None of these flags replaces consent via
`--yes`, and none overrides the refusal to remove the invoking working
directory. Agent-owned session files are never removed.

## Session inspection and validation

Use the same interface inside Claude Code, Codex, Muse, OpenCode, or borg1:

```bash
agent-fork session
agent-fork session -o json
agent-fork session validate --agent codex --has-parent
```

Inspection reports sourced evidence, the resolved invocation directory,
nullable Git repository context, and two shell-quoted native commands for the
one detected agent identity:

- `fork_command` — creates a *new* session: a fresh session ID, a new Git
  branch and worktree, carrying a copy of the current file state forward. The
  original session keeps running untouched.
- `resume_command` — re-enters the *same* session in place: same session ID,
  same directory, same branch/worktree, continuing the same transcript. Use
  this to pick a session back up after setting it aside ("rehydrate" it) —
  nothing new is created.

```text
fork:   cd '<resolved-directory>' && claude --session-id '<fresh-child-uuid>' --resume '<current-session-id>' --fork-session
        codex fork '<current-thread-id>' -C '<resolved-directory>'
        cd '<resolved-directory>' && child=$(opencode api session.fork --param sessionID=<current-session-id> -d '{}' | sed -n '…') && [ -n "$child" ] && opencode --session "$child"
        cd '<resolved-directory>' && borg1 --fork '<current-session-id>' --session-id '<fresh-child-uuid>' [--cut-seq <safe-tip>]
resume: cd '<resolved-directory>' && claude --resume '<current-session-id>'
        codex resume '<current-thread-id>' -C '<resolved-directory>'
        cd '<resolved-directory>' && opencode --session <current-session-id>
        cd '<resolved-directory>' && borg1 --resume '<current-session-id>'
```

OpenCode has no single command that forks a session and opens it without
first running a model turn (`opencode run --fork` requires a message), so its
`fork_command` is one line of two commands: fork through `opencode api`, then
open the child. The `sed` expression extracts the child's `ses_…` ID from the
JSON reply; the `[ -n "$child" ]` guard stops the line when the fork fails,
because the pipe hides `opencode api`'s own exit status.

Inspection also reports `transcript`: where this session's conversation is
stored on disk.

```text
claude: <CLAUDE_CONFIG_DIR|~/.claude>/projects/<encoded-directory>/<session-id>.jsonl
codex:  <CODEX_HOME|~/.codex>/sessions/<YYYY>/<MM>/<DD>/rollout-<timestamp>-<thread-id>.jsonl
borg1:  <BORG1_SESSION_FILE|~/.borg1/sessions/<session-id>.jsonl>
```

`transcript.path` is the absolute path and `transcript.exists` says whether a
file is there right now. OpenCode keeps every session's history in one shared
database instead of a per-session file, so an OpenCode session reports
`{path: null, exists: false}`; `opencode session export <id>` prints one
session's history as JSON. Claude Code and Codex store transcripts differently, and the
difference is visible in the field. The Claude path is *derived* from the
session ID and the resolved invocation directory — every non-alphanumeric
character of that directory becomes `-` — so it can be reported before the
file is flushed. Because the derivation keys on the directory `agent-fork`
itself was invoked in, running it from somewhere other than the session's
working directory derives a path that does not exist and reports
`exists: false`. Claude Code re-keys its transcript folder when the session's
directory changes, so an ordinary in-session invocation — including from a
linked worktree the session moved into — resolves correctly. The Codex path is
*discovered* by search, because the rollout filename embeds a timestamp, so a
Codex `transcript.path` is null whenever no rollout matches. A session ID that
is not `[A-Za-z0-9-]+` never reaches the filesystem and reports a null path.
Inspection reports the location only; it never reads the transcript.

For a Claude Code session, inspection also reports `messaging`: the name other
Claude Code sessions can message this one by (the `to` value for
`SendMessage`, and the name `ListAgents` shows), printed as `message as:`.

```text
message as: c-87 (live)
```

It comes from Claude Code's live-session registry,
`<CLAUDE_CONFIG_DIR|~/.claude>/sessions/<pid>.json`: the entry whose
`sessionId` matches and whose process is still running. This is a different
value from the session name, which is only a `/rename` title read from the
transcript. `messaging.status` is `live` when the entry is found,
`not_running` when there is no entry or its process has exited,
`unavailable` when the registry exceeds agent-fork's read bounds, and
`not_applicable` for Codex or when no agent is detected. The name exists only
while the session runs, and Claude Code can change a derived name, so treat it
as an address for now, not as the session's identity.

Inspection also reports `message_route`: how another session can send this
one a message, for Claude Code, Codex, Muse, OpenCode, and borg1. It is printed
as `message route:`. Muse, OpenCode, and borg1 are full agents (see
[Muse sessions](#muse-sessions),
[Forking an OpenCode session](#forking-an-opencode-session), and
[borg1 sessions](#borg1-sessions)); their routes stay `address_only`.

| Tool | Detected by | `status` | `address` | `command` (message goes…) |
|---|---|---|---|---|
| Claude Code | `CLAUDECODE=1` | `address_only`, or `not_running` | live registry name, as in `messaging` | none: use the `SendMessage` tool |
| Codex | `CODEX_THREAD_ID` | `available` | thread ID | `codex queue --thread <id> --message` (as the final argument) |
| Muse | `MUSE_SESSION_ID` | `address_only` | session ID; `name` from `muse sessions --json` | none: `muse session-message send` refuses unverified senders |
| OpenCode | `OPENCODE=1` or `OPENCODE_SESSION_ID` | `address_only` | `ses_…` session ID | none |
| borg1 | `BORG1_SESSION_ID` | `address_only` | session ID; `name` from borg1 session log | none |

Other statuses: `not_detected` (no tool's signal), `ambiguous` (signals from
more than one tool: presence alone cannot show which session is nested in
which, so none is guessed), and `unsafe_input` (an ID with characters that
are unsafe to print or quote). When Muse, OpenCode, or borg1 signals are
present, `messaging` reports `not_applicable`, so a nested session never
borrows the outer Claude session's name.

What has been verified (2026-11-12; Codex 0.167.2, Muse Code 1.4.18, OpenCode
2.2.7): `codex queue` queued a message to a thread; Muse and OpenCode
detection and the Muse name lookup were run inside live sessions. Muse is
address-only because `muse session-message send --target <id>` found an
interactive target session but refused the sender with `sender_unverified`,
both from a plain shell and from inside a headless `muse exec` session; Muse
appears to accept messages only through its own in-session tool. OpenCode has
no messaging command that agent-fork reports: `opencode run --session <id>` starts a model turn and
creates the session if the ID is unknown, so it is not offered as a send
command.

JSON inspection also reports `agent_signal`, an additive object with
`status`, `present`, and `missing`. Its status is `absent`, `incomplete`,
`detected`, or `ambiguous`. The detail lists contain supported environment
variable names, never session or thread values. An incomplete Claude signal
remains observational in `session`: it reports no current session, retains
`lineage.status: not_detected`, `fork_command.status: not_detected`, and
`resume_command.status: not_detected`, and names the missing value in
`notices`.

JSON inspection also reports `parent_inference`, an additive object that
surfaces a recorded Claude parent inference even when it is no longer fully
current. Its `status` is one of `not_consulted`, `absent`, `current`,
`last_known_good`, `freshness_unknown`, `superseded`, or `unreadable`. Only
`current` is strict parent evidence — `parent_session` and
`session validate --has-parent` never see anything less than `current`, no
matter what `parent_inference` reports. `last_known_good` and
`freshness_unknown` still show the previously inferred parent ID and analysis
timestamp, with a notice naming the rerun command; `superseded` shows only its
status. `session` never triggers a new inference to compute this field — it
only reads what a prior `session claude-parent infer --record` already wrote.
See [`docs/session-inspection.md`](docs/session-inspection.md) for the full
status vocabulary and field shape.

Inspection never executes the returned command, mutates agent or repository
state, or makes a network call; in an ordinary terminal it succeeds with
`not_detected`. Validation asserts expected identity and lineage: optional
`--agent`, `--session-id`, `--parent-session-id`, and
`--has-parent`/`--no-parent` constraints compose with AND semantics.

Claude does not expose an authoritative historical parent ID for ordinary
forks; the explicit `agent-fork session claude-parent infer` analysis can infer
likely relationships from transcript structure and record them as local
evidence. The complete semantics — repository-context fields, availability
rules, parent-evidence caveats, and the inference commands, caching, and
evidence labels — are documented in
[docs/session-inspection.md](docs/session-inspection.md).

## `cleanup` options

| Flag | Effect |
|---|---|
| `TARGET` | Select a fork by registered name, branch, or worktree path |
| `--force` | Allow an unregistered target and override both the dirty and unpushed guards |
| `--allow-dirty` | Override only the guard against uncommitted changes |
| `--allow-unpushed` | Override only the guard against commits absent from every remote |
| `--keep-branch` | Remove the worktree but preserve its branch |
| `--yes` | Supply non-interactive consent; it does not override safety guards |
| `--no-input` | Never prompt; fail unless required consent was supplied with `--yes` |
| `--dry-run` | Run the full safety inspection and preview removal without mutating |
| `-o/--output {text,json}` | Select the result format; default: `text` |
| `--json` | Alias for `--output json` |

Examples:

```bash
agent-fork cleanup review-auth --dry-run
agent-fork cleanup review-auth --allow-dirty --yes
agent-fork cleanup ../unregistered-worktree --force --dry-run
agent-fork cleanup review-auth --force --dry-run --json
```

A human forced preview writes its removal plan to stdout and its at-risk warning
to stderr. A JSON guard refusal places `details` inside the stderr error object;
a JSON dry-run result places the same object at the top level on stdout:

```json
{
  "dirty": [
    {"status": " M", "path": "tracked.txt"},
    {"status": "??", "path": "important_untracked.txt"}
  ],
  "dirty_count": 2,
  "dirty_truncated": false,
  "unpushed": [
    {"sha": "a1b2c3d", "subject": "wip: parser rewrite"}
  ],
  "unpushed_count": 1,
  "unpushed_truncated": false
}
```

Each array contains at most 10 entries. Its `*_count` field reports the complete
count, and its `*_truncated` field is `true` when additional entries were
omitted. Human diagnostics render backslashes, terminal control characters, and
undecodable path bytes as visible C-style escapes such as `\\x1b`; structured
JSON retains the underlying string values. Dry runs that find overridden risk
still exit `0`; a dirty or unpushed guard refusal exits `5`.

By default, cleanup never removes a target's planned Claude parent claim,
inferred parent record, or freshness corroboration — the forked session
remains resumable and this is `agent-fork`'s strongest local parent evidence.
Both real and `--dry-run` cleanup runs disclose what is retained: an additive
`retained_metadata` object (`lineage_claims`, `inferred_records`,
`freshness_entries`, and one source-qualified `removal_commands` entry per
retained record) in JSON output, and matching `notice:` lines in human output.
Run the disclosed `agent-fork session claude-parent delete --session-id <ID>
--source {planned,inferred} --yes` command yourself to remove a specific
record; cleanup adds no flag that prunes this metadata automatically.

## `fork` options

| Flag | Effect |
|---|---|
| `NAME` | Fork identity; derived from the current branch when omitted |
| `--agent {claude,codex,muse,opencode,borg1}` | Host agent; detected when omitted |
| `--parent-session ID_OR_NAME` | Parent session/thread ID (Claude, Codex, Muse, or borg1 UUID, OpenCode `ses_` ID), or a renamed Codex session name |
| `--back-turns N` | Exclude the last `N` completed turns from the forked session (`borg1` only) |
| `--require-agent` | Refuse unless a single usable agent session is available |
| `--no-agent` | Ignore agent signals; create only the branch and worktree |
| `--branch BRANCH` | Explicit fork branch name |
| `--worktree-dir PATH` | Use this exact worktree destination |
| `--worktree-base-dir DIR` | Replace only the derived parent directory |
| `--worktree-name COMPONENT` | Replace only the derived directory name |
| `--with-state` / `--no-with-state` | Carry staged, unstaged, and untracked state (default: enabled) |
| `--with-ignored` / `--no-with-ignored` | Also carry ignored files (default: disabled) |
| `--with-submodules` / `--no-with-submodules` | Carry each submodule's working-tree state, recursively (default: enabled) |
| `--verify` / `--no-verify` | Verify the completed fork (default: enabled) |
| `--strict` | Refuse and roll back when any carried entry must be skipped |
| `--codex-session-name-resolution` / `--no-codex-session-name-resolution` | Resolve renamed Codex sessions (default: enabled) |
| `--setup-hook-policy {tracked,any,off}` | Repository setup-hook policy: `tracked` runs it only when it is committed at the fork anchor and unchanged on disk, `any` runs it regardless, `off` never runs it (default: `tracked`) |
| `--setup-hook-timeout SECONDS` | Seconds the setup hook may run before its process group is terminated (default: `300`) |
| `--force` | Override only the Git-version floor |
| `--dry-run` | Preview every planned mutation without changing anything |
| `--copy` / `--no-copy` | Copy the paste command to the clipboard |

Examples:

```bash
agent-fork fork review-auth                 # auto-detect agent or Git-only
agent-fork fork terminal-copy --no-agent    # explicitly Git-only
agent-fork fork session-copy --require-agent
agent-fork fork review-auth --with-ignored
agent-fork fork review-auth --no-with-submodules
agent-fork fork --no-with-state --dry-run
agent-fork fork --no-with-state --dry-run -o json
agent-fork fork review-auth -o json
agent-fork fork experiment --branch review/manual \
  --worktree-base-dir /work/forks --worktree-name 'Manual Worktree'
```

Dry-run JSON is a preview schema rather than a completed-fork result. It sets
`dry_run: true` and reports the planned branch and worktree creates, staged,
unstaged, untracked, and ignored file counts, the paste command, notices,
local validation status, and `mutation_performed: false`.

### Skipped carried entries

A fork does not fail solely because one untracked or ignored entry cannot be
copied. The entry is omitted, the successful command names it once on stderr,
and `fork --json` records it in both `notices[]` and `skipped[]`:

```json
{"skipped":[{"path":"locked.txt","phase":"capture","reason":"unreadable"}]}
```

Each `skipped[]` entry has the stable string fields `path`, `reason`, and
`phase`. Entries are ordered byte-wise by path. A skip is permitted only when
the path is untracked or ignored, its `lstat` metadata was observed, and the
fork carries no deletion. A tracked path, a failed `lstat`, or a deletion that
could be the other half of a rename fails with `entry_unreadable` instead.
Parent changes during the fork still fail verification and roll the fork back.

`--strict` changes any otherwise-permitted skip into the exit-1
`strict_skip_refused` error and rolls the fork back. It is an invocation-only
flag: there is no configuration key or environment variable for it.

The default `auto` mode detects the agent and parent session from
`CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID`, `MUSE_SESSION_ID`,
`OPENCODE_SESSION_ID`, or `BORG1_SESSION_ID`. Signals from more than one agent are ambiguous, because
presence alone cannot show which session is nested in which, so automatic
detection refuses with `agent_not_detected` and `--agent` chooses. They can be
supplied explicitly:

```bash
agent-fork fork review-auth \
  --agent claude --parent-session '<session-uuid>' \
  --branch review/auth --worktree-dir '../auth-review'

# A renamed Codex thread can be supplied instead of its UUID.
agent-fork fork review-auth \
  --agent codex --parent-session 'hello-codex' --dry-run
```

`--agent` with an explicit `--parent-session` works without any of these
environment variables and implies strict agent behavior. `--require-agent` refuses unless a
single usable session is available; `--no-agent` ignores agent signals. Set the
default with `[fork] agent_mode = "auto" | "strict" | "git-only"` or
`AGENT_FORK_AGENT_MODE`.

### Forking an OpenCode session

OpenCode keeps sessions in its background service rather than in files, and
its CLI has no fork command that opens the new session without first running
a model turn. So for OpenCode, `agent-fork` makes the fork itself, as the last
step of the pipeline:

1. Preflight confirms the parent with `opencode api session.get`, because
   `opencode --session <unknown-id>` silently creates a new session. An unknown
   or unconfirmable parent refuses with `session_not_found` (exit 3) before
   anything is created.
2. The worktree, file copy, verification, setup hook, and fork registry run
   exactly as for Claude Code and Codex.
3. Only after all of them succeed, `agent-fork` forks the parent
   (`session.fork`) and moves the child session into the new worktree
   (`session.move`). If anything fails after the fork, the registry record is
   removed and the worktree rolled back, and the child is deleted on a best
   effort basis: a child that cannot be deleted is named in the error with
   the `opencode api session.remove` command that removes it. A fork that
   times out or gets no readable answer may still have created a child whose
   ID was never returned; the error says so. An interrupt during the fork
   call can leave one too, and carries no such hint.
   OpenCode 2.3.0 starts a turn in a child as soon as it is moved: it adds
   its own fork notice and the model keeps working, before you open the
   child. So `agent-fork` immediately interrupts that turn
   (`session.interrupt` with `resume=true`, which still applies the move),
   and the child waits for you, as Claude Code and Codex forks do. The
   child's history keeps OpenCode's fork notice and one empty interrupted
   step. If the interrupt fails, the fork is kept and a notice says so.
4. The printed command opens the child there:
   `cd '<worktree>' && opencode --session <child-session-id>`.

A parent session with no messages cannot be forked; OpenCode refuses it only
at this last step, so the worktree is created and then rolled back. A dry run
confirms the parent but never forks it, and never starts a stopped background
service: it skips the confirmation with a notice instead. It previews the command
with `<forked session ID>` in place of the child's ID. `agent-fork cleanup`
removes the worktree but leaves the forked OpenCode session in OpenCode's own
session list. When the fork runs from inside an OpenCode turn, the child's
history ends with the prompt that asked for the fork, unanswered.

`agent-fork session` never starts OpenCode's background service: it checks
`opencode service status` first and reports the name and lineage as
`unavailable` when the service is stopped. `opencode api`, which the fork path
uses, starts a stopped service on its own.

### Choosing where the worktree lands

`--worktree-dir` selects one exact destination. Alternatively,
`--worktree-base-dir` and `--worktree-name` independently replace the parent and
leaf of the configured/default destination and may be combined. An explicit base
must already exist. The exact-path flag cannot be mixed with either partial
override.

### Renamed Codex sessions

Codex stores a rename separately from the rollout filename, so a name such as
`hello-codex` cannot be used directly with `codex fork`. When an explicit Codex
parent is not a UUID, `agent-fork` asks the installed local Codex app-server for
exact name matches, replaces the name with the canonical thread UUID, verifies
that UUID's rollout is present, and emits the normal
`codex fork <uuid> -C <worktree>` command. UUID input bypasses this lookup. The
lookup is local and bounded; `agent-fork` never reads Codex's internal SQLite
database directly.

Name resolution is enabled by default. Disable it for a strict UUID-only path
with `--no-codex-session-name-resolution`, or persist that choice:

```toml
[agents.codex]
session_name_resolution = false
```

The corresponding config key is `agents.codex.session_name_resolution`. With
resolution disabled, a non-UUID Codex parent is rejected before repository
mutation. Missing and duplicate names are also rejected; duplicate diagnostics
list the candidate UUIDs. This option is intentionally Codex-specific. If
another agent later needs the same facility, a future design may add a generic
option while retaining this name as a compatible alias.

### Muse sessions

Muse (Muse Code) has no fork command. It forks sessions only through its
session-host protocol, MSP, served by `muse serve`. So the Muse paste command
forks when you run it, the way Claude Code's and Codex's do:

```bash
cd '<worktree>' && muse resume "$('<agent-fork>' muse-fork '<parent-uuid>')"
```

`agent-fork muse-fork <parent-uuid>` is an internal command (absent from
`--help`). It starts `muse serve`, calls `session/fork`, leaves the new session
cleanly, and prints only the new session's UUID. `<agent-fork>` is the absolute
path of the `agent-fork` that printed the command (or its Python with
`-m agent_fork.cli` when it was started that way), so the paste works even
when `agent-fork` is not on `PATH`. Under `uvx` that path is inside the uv
cache, so `uv cache clean` or `uv cache prune` before pasting breaks the
command; the paste then fails without opening a session. If the fork fails,
`muse-fork` exits 3 with `muse_fork_failed`, and `muse resume ""` refuses, so
no session opens. Once Muse has created the fork, `muse-fork` prints its UUID
even if leaving it cleanly fails: the fork already exists and cannot be
deleted, so opening it beats losing it. It warns on stderr, and Muse may
report on the first resume that the session "ended abnormally". The command is tested in bash and zsh; fish 3.4+ supports
its `"$(…)"` substitution but has not been tested.

What to expect:

- Muse's default sandbox blocks agent-fork's own state writes
  (`~/.local/state/agent-fork`), so `agent-fork fork` run by Muse fails with
  `runtime_error`. In the observed run it failed before creating anything; if
  the error names a rollback or recovery step, follow it before retrying.
  Approve running it outside the sandbox when Muse asks, or run it yourself.
- `muse resume` binds the fork to the directory it runs in, so the forked
  session works in the new worktree. Muse asks whether to trust that
  worktree the first time; agent-fork never passes `--trust-workspace`.
- A fork copies the parent's completed turns. Muse has no command to delete a
  session, and running the paste command twice makes two forks.
- The parent must be a session UUID (`MUSE_SESSION_ID`); session names are not
  resolved. Preflight refuses with `session_not_found` when the parent's
  `session.jsonl` is not under `$XDG_DATA_HOME/muse/sessions` (default
  `~/.local/share/muse`).
- `agent-fork session` reports the transcript (`session.jsonl`), the session
  name from `muse sessions --json`, and, for a fork, its parent from the log's
  first `session.fork.created` record.

### borg1 sessions

`borg1` stores each session as an append-only JSONL file
(`~/.borg1/sessions/<session-id>.jsonl`, or `BORG1_SESSION_FILE` when launched
with `--sessions-dir` / `--home`) with native header lineage
(`parent_session_id`, `forked_from_seq`, `git_common_dir`) and supports
lock-free single-shot interactive forking:

```bash
cd '<worktree>' && borg1 --fork '<parent-uuid>' --session-id '<child-uuid>' [--cut-seq <SEQ>] -n '<name>'
```

- **Lazy, zero-mutation fork:** `agent-fork fork` never mutates `borg1` session
  logs; the child session is created only when you paste the printed command.
  Interactive `borg1 --fork` always opens idle (never auto-runs a turn) and
  prompts once to trust the new worktree (`~/.borg1/trust.toml`).
- **Turn-cutoff safety (`--cut-seq` and `--back-turns`):** When invoked from
  inside a live `borg1` turn (for example, after asking the agent to fork this
  session), `agent-fork` reads the parent log lock-free (bounded) and
  automatically pins `--cut-seq <safe-tip>` to the last completed `TurnEnded`
  boundary so pasting the command later excludes the invoking `"fork this
  session"` turn. If a log exceeds the bounded scan cap, `agent-fork` omits
  `--cut-seq` and emits an explicit notice that open-turn status could not be
  verified. Pass `--back-turns N` on `agent-fork fork` to exclude `N`
  additional completed turns; this is validated against the log before any Git
  mutation and refuses before mutation if the log exceeds the scan cap or has
  fewer than `N` completed turns.
- **Ephemeral runs:** `borg1 exec --no-session-persistence` sets
  `BORG1_SESSION_ID` without writing a log file (`BORG1_SESSION_FILE` is
  scrubbed). `agent-fork session` reports `transcript.exists: false` and
  `lineage.status: unavailable`, and `agent-fork fork` refuses with
  `session_not_found` (exit 3).
- **Zero-subprocess inspection:** `agent-fork session` reads the parent log
  directly (bounded, lock-free) to report the transcript path, custom name from
  `session_renamed` records, native `parent_session_id`, sibling parent name,
  and `address_only` `message_route` (`borg1-session`).

## Configuration

Configuration is TOML, discovered per the XDG/project precedence documented in
[REQUIREMENTS.md](https://github.com/smorinlabs/agent-fork/blob/main/REQUIREMENTS.md).
`--config PATH` replaces discovery entirely. State — the fork registry backing
`list` and `cleanup` — lives under `$XDG_STATE_HOME/agent-fork`.

The registry is one file per user account, shared by every repository, and each
record names the repository it belongs to. Records written by agent-fork 1.2
and earlier predate that field. They are read and preserved, not rejected, and no
repository is inferred for them: the only path such a record carries is where
its worktree was when the record was written, which is not evidence about what
is there now.

Such a record **authorizes nothing**. It still appears in `list`, but
`cleanup <name>` refuses it, and forking will not fill in its repository —
matching a live worktree is not proof, because two repositories can hold the
same path on the same branch name, which the `central` worktree layout makes
ordinary since it keys on a repository's basename alone.

The forks themselves are unaffected. To finish an older fork:

```bash
agent-fork prune                                  # clears the unusable records
agent-fork cleanup /path/to/the/worktree --force  # removes the fork itself
```

`prune` never touches a worktree, so the order does not matter. Note that once
agent-fork 1.3 writes the registry, earlier versions will not read it.

| `[fork]` key | Default | Environment variable | Notes |
|---|---|---|---|
| `with_state` | `true` | — | Carry staged, unstaged, and untracked files |
| `with_ignored` | `false` | — | Also carry ignored files; implies `with_state` |
| `with_submodules` | `true` | — | Carry each submodule's state recursively; does not imply `with_state` |
| `branch_prefix` | `"fork/"` | — | Whitespace falls back to the default; must compose into a valid Git branch name |
| `worktree_location` | `"sibling"` | — | `sibling`, `central` (XDG data), `subdirectory`, or a path template — see below |
| `agent_mode` | `"auto"` | `AGENT_FORK_AGENT_MODE` | `auto`, `strict`, or `git-only` |
| `verify` | `true` | — | Run the verification ladder |
| `copy` | `false` | — | Copy the paste command to the clipboard |
| `output` | `"text"` | `AGENT_FORK_OUTPUT` | `text` or `json`, for every command that resolves configuration |
| `setup_hook_policy` | `"tracked"` | — | `tracked`, `any`, or `off`; see "Repository hooks" |
| `setup_hook_timeout` | `300` | — | Whole seconds, greater than zero; there is no "no timeout" value |

A path-template `worktree_location` may use only the bare placeholders
`{repo-name}`, `{repo-root}` (the repo root's *parent* directory), `{branch}`,
and `{branch-escaped}` — no format specifier, conversion, or subscript (e.g.
`{repo-name:>10}`, `{repo-name!r}`, `{repo-root[0]}`), and the template must
render to an absolute path (start with `/`, `~`, or `{repo-root}`). A `~user`
form is rejected; a bare `~/` is accepted. `{session-id}` is not a supported
placeholder — no session ID exists yet when the destination is derived, and
none is planned to be added.

If `config validate` (or `doctor`, or a dry run) rejects a value, the message
names the exact key, the value, the allowed forms, and which of TOML/environment/flag
supplied the winning value.

Per-agent tables append arguments to the emitted command, each element
individually shell-quoted:

```toml
[agents.claude]
extra_args = []

[agents.codex]
extra_args = []
session_name_resolution = true

[agents.muse]
extra_args = []

[agents.opencode]
extra_args = []

[agents.borg1]
extra_args = []
```

`AGENT_FORK_CONFIG` selects a config file, equivalent to `--config`.
`AGENT_FORK_OUTPUT` selects `text` or `json` for commands that resolve effective
configuration and defaults to `text`; it is equivalent to the `output` key
above and can also be set via `config set output <text|json>`.

Every effective key is addressable with `config get`/`config set`, using
either the bare `[fork]` name (e.g. `branch_prefix`) or a fully dotted form
(e.g. `fork.branch_prefix`, `agents.claude.extra_args`,
`agents.codex.session_name_resolution`). The `extra_args` arrays are
readable but not settable from the CLI — `config set` on any of them refuses with
the exact TOML file and table to hand-edit instead; general array-editing
syntax is out of scope.

An explicit flag beats config **and** suppresses dependent config settings — a
config `with_ignored = true` combined with `--no-with-state` carries no state.

### Repository hooks

`.worktreeinclude` may list ignored files to copy after verification.

An unreadable matching file follows the same skip policy and appears with
`phase: "include"`. Include copying deliberately remains after verification,
and copied include files do not have a per-copy stability bracket. A file
changed during copying can therefore produce stale or torn child content
without detection. Closing that accepted limit requires a separate
copy-bracketing design.

An optional `.agent-fork/worktree-setup.sh` runs non-fatally in the new worktree
with `REPO_ROOT` and `WORKTREE_PATH` set. The hook lives in the repository being
forked, not in `agent-fork`, so the repository supplies its content and
`agent-fork` only supplies the execution mechanism — the same division as `npm`
and a package's `postinstall` script.

**Which hooks run.** `--setup-hook-policy` (or `[fork] setup_hook_policy`)
decides:

| Policy | What runs |
|---|---|
| `tracked` (default) | Only a hook committed in the fork anchor's tree as a regular file whose bytes on disk are identical to the committed blob |
| `any` | The hook runs whatever its provenance; the observed eligibility is still reported, never masked |
| `off` | Nothing runs and eligibility is never evaluated |

Eligibility is evaluated in the new worktree, immediately before execution,
because `agent-fork` carries your uncommitted state across: checking the copy
that will actually execute is the only version of this check that means
anything. A hook that fails the check is **skipped, not refused** — the fork
still succeeds, with a named reason and the exact override to run it anyway.

`tracked` is a provenance control, not a safety one. It stops a cloned
repository from silently running *new, unreviewed* code on your next fork. A
committed hook is one a reviewer *could* have read; it is not one that is safe,
and a malicious committed hook runs exactly as before.

**Bounds.** The hook runs in its own process group with `stdin` connected to
`/dev/null`, and gets `--setup-hook-timeout` seconds (default 300) before that
whole group is terminated. The group is the exact unit of the guarantee: a
timeout, or an interrupt, kills the hook and every process it started **that
stayed in the group**. A process that calls `setsid()` puts itself in a
different group, where `killpg` cannot reach it — that is how Unix works, not
something `agent-fork` can override.

What is guaranteed for such an escaped process is that it cannot make your fork
hang. `agent-fork` waits a bounded moment for the hook's output to close, then
lets go, reports the hook's own exit code, and sets `descendants_cleared` to
`false` in `--json` with a matching notice, so a process left running is stated
rather than hidden. On the success path nothing is killed at all: a hook that
deliberately starts a background process keeps it.

A timeout bounds how long the hook runs; it cannot undo work the hook already
did. A hook killed at the timeout may already have pushed a branch, written
`~/.npmrc`, or changed shared repository configuration, and none of that is
rolled back. The `/dev/null` stdin is a behavior change from earlier versions:
a hook that used to prompt interactively now reads end-of-file instead of your
terminal.

**Visibility.** `fork` narrates the hook on stderr in human output and carries a
`setup_hook` object in `--json`, including a bounded tail of the hook's own
stdout and stderr whether it succeeded or failed. `fork --dry-run` and `doctor`
both disclose the hook before anything runs. `doctor` evaluates against `HEAD`
in the current worktree while `fork` resolves its own anchor; on a detached
`HEAD` those can differ, which is why `doctor`'s message names `HEAD`
explicitly.

Note that this makes `doctor` able to fail on your repository's working-tree
state, not only on machine readiness: a hook that is present but ineligible
under the default `tracked` policy is reported as a failure, because it will
silently not run. It stays passing under `any` (the hook is explicitly allowed
to run), under `off` (it is not evaluated), and when no hook is present.

## Safety and guarantees

- **Your parent worktree and session transcript are never modified.** The fork
  is additive.
- **Verification is on by default, and it compares contents.** Matching
  `git status` output is not enough: the fork's carried files are compared by
  checksum, along with staged entries, file types, permissions, and symlink
  targets. Configuration that would silently rewrite content in transit — such
  as `apply.whitespace`, end-of-line conversion, or content filters — is
  therefore caught rather than reported as a successful copy. A failed check
  rolls the fork back and reports the exact manual recovery steps.
- **Ignored files stay put unless you ask.** `--with-ignored` may copy
  secret-bearing files such as `.env` between working trees, which is precisely
  why it is off by default.
- **Skipped entries are named and bracketed.** A final metadata sentinel catches
  a skipped target that changes before publication. The sentinel covers the
  target, not every ancestor: an ancestor permission or rename race between
  `lstat` and the later read can be reported as an unreadable skip even when the
  target itself was readable at the fork boundaries. The omission is named;
  closing this accepted limit requires descriptor-based traversal.
- **`cleanup` is deliberately hard to misuse.** It is registry-scoped and
  refuses dirty or unpushed worktrees unless `--force` or the matching granular
  override is supplied. It always refuses to delete the directory you are
  standing in and requires separate consent through `--yes`. Agent-owned
  session files are never removed.
- **Interrupts are handled.** SIGINT and SIGTERM exit 130 and 143 after rollback
  where applicable, with the stable codes `interrupted_sigint` and
  `interrupted_sigterm`. A running repository setup hook, and every process it
  started that remained in its process group, are terminated before rollback
  removes the worktree; one that left the group by calling `setsid()` cannot be
  reached, and is reported rather than waited for
  ([details](#repository-hooks)). Cleanup cannot restore files Git already
  removed, so it stops the active Git process group and reports that removal
  may be partial.
- **No network, no telemetry.** `agent-fork` makes no runtime network calls and
  collects no data ([details](#telemetry-and-networking)).

## Submodules

By default, `agent-fork` carries a dirty submodule the same way it carries any
other uncommitted state: the child sees the same staged, unstaged, and
untracked content inside the submodule that the parent had, at every nesting
depth. This includes submodules the parent's own index does not record as
carriable on its own — for example a submodule advanced to a commit only its
own `HEAD` knows about, which a plain `git worktree add` cannot represent.

Per submodule, the recipe is: skip it if the parent itself never initialized
it and its checkout path is empty; otherwise refuse cold paths containing
content before mutation. An initialized copy is cloned offline from the
parent's own checkout rather than the remote. Effective `url.*.insteadOf`
configuration that could rewrite that pinned local path is refused, and the
clone command independently denies network protocols. The fork restores every
`remote.origin.url` value in its original order, checks out the parent
submodule's exact commit detached, copies its working-tree state, and recurses.
Verification re-checks initialization, commit identity, detached state, exact
remote URL values, and content, so a wrong commit or changed remote fails the
fork rather than passing silently. Unmerged index stages inside any initialized
submodule are also refused before branch or worktree creation.

The one fidelity limit: only the ordered `remote.origin.url` values are restored inside each
carried submodule. Other configuration — fetch refspecs, sparse-checkout
settings, hooks — is whatever the fresh `git submodule add` step produced, not
a copy of the parent's own local overrides. A completed fork's notices name
this limit and list what was carried.

`--no-with-submodules` reproduces the older, pre-carry behavior: submodules
are left as opaque gitlinks, a notice explains what was not carried, and an
unstaged submodule advance the child cannot represent is refused before any
mutation (`submodule_unrepresentable`, exit 5) rather than silently dropped.

## Compatibility policy

The v1 JSON result schema is open and stable within major version 1 as documented
in
[REQUIREMENTS.md](https://github.com/smorinlabs/agent-fork/blob/main/REQUIREMENTS.md).
Incompatible CLI or schema changes require a major version change; compatible
additions may appear in a minor release. Deprecated interfaces will be
documented before removal.

## Exit codes and error catalog

Under any machine format, a failure prints a single error object on stderr:

```json
{"error":{"code":"config_error","message":"cannot discover project config: /tmp/notrepo is not a worktree"}}
```

Codes are stable compatibility identifiers; messages may gain detail without
changing their meaning. Error objects may add a documented `details` object;
cleanup guard refusals use the cleanup schema shown above.
Interruption errors use `interrupted_sigint` or `interrupted_sigterm`; their
`details` object contains the signal name and resulting process exit code, for
example `{"exit_code":143,"signal":"SIGTERM"}`.

`entry_unreadable` details contain one escaped `entry` object and a byte-wise
ordered `deletion_blockers[]` array. `strict_skip_refused` details contain the
byte-wise ordered `skipped[]` entries plus `count`; its human message names the
same paths.

| Exit | Meaning | Codes |
|---|---|---|
| 0 | Success | — |
| 1 | Runtime or verification failure | `runtime_error`, `verify_failed`, `registry_busy`, `entry_unreadable`, `strict_skip_refused` |
| 2 | Usage error or required prompt disabled | `config_error` |
| 3 | Agent, session, assertion, or target not found | `agent_not_detected`, `agent_signal_incomplete`, `session_not_found`, `session_name_ambiguous`, `session_resolution_unavailable`, `session_validation_failed`, `muse_fork_failed`, `cleanup_target_unknown`, `claude_parent_unavailable`, `claude_parent_not_recordable`, `claude_parent_partial_record`, `claude_parent_incomplete_analysis` |
| 5 | Conflict or precondition refusal | `conflict_branch_exists`, `conflict_branch_worktree`, `conflict_worktree_path`, `parent_mid_operation`, `repo_no_commits`, `unmerged_index`, `not_git_repository`, `git_version_unsupported`, `invalid_branch`, `invalid_worktree_base`, `invalid_worktree_name`, `cleanup_target_is_cwd`, `cleanup_dirty_worktree`, `cleanup_unpushed_commits`, `submodule_unrepresentable`, `submodule_cold_content`, `submodule_transport_unsafe`, `conflict_fork_registered`, `cleanup_registry_stale`, `cleanup_registry_ambiguous`, `cleanup_target_changed` |
| 130 / 143 | Interrupted by SIGINT / SIGTERM | `interrupted_sigint`, `interrupted_sigterm` |

Exit 4 remains reserved because this local tool has no authentication failure
class.

## Development

The default gate is hermetic: it excludes authenticated real-agent tests and
the two process-group signal tests that require an unrestricted runner.

```bash
make check         # environment and dependency preflight
flox activate
just all
just check-matrix
just strict-collect
just clean-install
just test-git-matrix
```

`just test-git-matrix` runs the intent-to-add compatibility gate with macOS
Apple Git and the GNU Git pinned by Flox. Linux runs use the system Git and the
same Flox Git.

`just measure-clone-cost` reports fork wall-clock time for a fixture with a
50,000-file submodule versus one without. It has no pass/fail threshold. CI
runs it on pushes to `main`, nightly, on demand, and on pull requests that
change the clone or submodule-carry code.

Flox owns the reproducible Python, Git, and test toolchain. Claude Code and
Codex remain host-managed prerequisites because their release cadence and
platform availability differ from the four-system Flox environment, including
Intel macOS. Install and update those CLIs with their native package managers.

Run the external-capability gates explicitly:

```bash
just test-live       # real Claude and Codex calls; may consume account quota
just test-signals    # unrestricted process-group signaling; Linux CI owns this
```

`just test-live` first prints the selected path, resolved path, and version for
both host CLIs. It stops before pytest unless both are installed and
authenticated, `~/.claude` and `~/.codex` are writable, and the Anthropic and
ChatGPT endpoints are reachable. A failed real-agent command includes its
captured stdout and stderr. Override only the network probe hosts with
`AGENT_FORK_LIVE_NETWORK_HOSTS=host1,host2` when an approved provider or proxy
uses different endpoints.

The design and evidence corpus is in [DESIGN-DECISIONS.md](DESIGN-DECISIONS.md),
[REQUIREMENTS.md](REQUIREMENTS.md), [EXPERIMENTS.md](EXPERIMENTS.md), and
[CONFORMANCE.md](CONFORMANCE.md).

## Telemetry and networking

None. `agent-fork` makes no runtime network calls and collects no data. Git
operations against already configured local repository metadata remain local;
package managers own installation and updates. The explicit `just test-live`
development gate is separate from the product runtime and calls the installed
Claude and Codex CLIs after its network/authentication preflight.

## Contributing

Contributions are welcome — the loop is short:

1. Fork the repository and create a topic branch. A Git worktree keeps your
   main checkout clean; `agent-fork fork` can create it for you.
2. Install [dev mode](#dev-mode) and run the gate before pushing: `make check`,
   then `flox activate` and `just all` (format, lint, typecheck, tests).
3. Write [Conventional Commits](https://www.conventionalcommits.org)
   (`feat:`, `fix:`, `docs:`, …).
4. Open a pull request; CI runs the same hermetic gate.

The design and evidence corpus — [DESIGN-DECISIONS.md](DESIGN-DECISIONS.md),
[REQUIREMENTS.md](REQUIREMENTS.md), [EXPERIMENTS.md](EXPERIMENTS.md), and
[CONFORMANCE.md](CONFORMANCE.md) — explains why things work the way they do;
check it before proposing behavior changes.

## License

MIT
