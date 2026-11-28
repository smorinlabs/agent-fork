# Agent Fork output examples — borg1

Load this file only after `agent-fork session --json` (or a fork run) reports
`"agent": "borg1"`. These examples fix formatting only: every rule in
SKILL.md still governs, every command string in real output is the CLI's
exact value character-for-character, and all session- and
repository-controlled values are terminal-escaped before display. The IDs,
paths, names, and counts below are illustrative examples, never material to
reconstruct a command from.

## `--session` — inspection summary

| Field | Value |
|---|---|
| Session | `11111111-1111-7111-8111-111111111111` (from `BORG1_SESSION_ID`) |
| Session name | `review-auth` (via borg1 session log) |
| Message route | `11111111-1111-7111-8111-111111111111` via `borg1-session` (address only; name: `review-auth`) |
| Parent | none recorded (lineage: `not_found`) |
| Repository | `/Users/dev/project` |
| Branch | `main` (default branch) |
| Status | clean |
| Transcript | `/Users/dev/.borg1/sessions/11111111-1111-7111-8111-111111111111.jsonl` (on disk) |

Fork command — paste in a new terminal to fork this session in place:

```bash
cd /Users/dev/project && borg1 --fork 11111111-1111-7111-8111-111111111111 --session-id 33333333-3333-4333-8333-333333333333 --cut-seq 6
```

The `--session-id` value is the fork's new session ID, minted fresh on each
inspection. When inspected mid-turn, `--cut-seq` pins the last completed turn
boundary so the invoking turn is excluded when you paste the command later.

Resume command — paste in a new terminal to rehydrate this exact session in
place (no new session ID, branch, or worktree):

```bash
cd /Users/dev/project && borg1 --resume 11111111-1111-7111-8111-111111111111
```

The Transcript row is `transcript.path`, terminal-escaped like every other
session- and repository-controlled value in this table, and never otherwise
rewritten. `(on disk)` renders `transcript.exists: true` and `(not yet written)`
renders `false` (for example under `--no-session-persistence`). When
`transcript.path` is null the row reads `not located`.

Row variants: an unnamed session shows `—` for Session name; a known parent
shows its ID (and name when resolved from the sibling parent log) with the
lineage status, for example
`22222222-2222-7222-8222-222222222222 (lineage: resolved)`; a dirty repository
shows the counts, for example `staged 2 · unstaged 1 · untracked 3`. Append
any `notices` afterward as a "Notices:" list, verbatim.

## `--session-only`

The entire reply is the exact `fork_command.command` string on one line — no
label, no code fence, no explanation. For example, the reply body is exactly:

cd /Users/dev/project && borg1 --fork 11111111-1111-7111-8111-111111111111 --session-id 33333333-3333-4333-8333-333333333333 --cut-seq 6

## Fork confirmation (dry run)

**Fork plan** (dry run — nothing has been created)

| | |
|---|---|
| Current branch | `main` |
| New branch | `fork/review-auth` |
| Worktree | `/Users/dev/project-fork-review-auth` |

Files to carry:

| Staged | Unstaged | Untracked | Ignored |
|---|---|---|---|
| 2 | 1 | 3 | 0 |

Copy mode and rules:

| Rule | Value |
|---|---|
| Carry working-tree state (`with_state`) | default: true |
| Carry ignored files (`with_ignored`) | default: false |
| Your current checkout is modified | never |
| Anything created before you confirm | nothing |
| After creation | full verification ladder (anchor, branch, worktree registration, copy fidelity, parent untouched) |

The `with_state` and `with_ignored` values are the documented defaults, not
read from the dry run; user-level agent-fork configuration may override them,
and the files-to-carry counts always reflect the effective mode. This plan
text goes immediately before the single three-option question SKILL.md
specifies.

## Fork result (confirmed fork or `--now`)

**Fork created: review-auth**

- Branch: `fork/review-auth`
- Worktree: `/Users/dev/project-fork-review-auth`
- Verification: all checks passed

Continue in the fork — paste in a new terminal:

```bash
cd /Users/dev/project-fork-review-auth && borg1 --fork 11111111-1111-7111-8111-111111111111 --session-id 33333333-3333-4333-8333-333333333333 --cut-seq 6 -n review-auth
```

`borg1` opens the forked session idle (it never auto-runs a turn) and excludes
the invoking turn via `--cut-seq`. It may prompt once to trust the new worktree
on first launch. Append any `notices` verbatim.
