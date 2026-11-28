# P11 — borg1 as a full agent-fork agent

**References**
- **Trunk:** [PROJECTS.md](../PROJECTS.md)
- **Prior art:** [P08 — Muse as a full agent-fork agent](P08-muse-full-agent.md)
- **Prior art:** [P09 — OpenCode as a full agent-fork agent](P09-opencode-full-agent.md)
- **Spec:** [TEST-MATRIX.md](../docs/testing/TEST-MATRIX.md) (group `G-BRG`)

## Scope

Add `borg1` as a first-class supported agent in `agent-fork` with full parity
against Claude Code, Codex, Muse, and OpenCode:

- Ambient single-variable detection via `BORG1_SESSION_ID` (colliding as
  `ambiguous` with any other supported agent signal) and explicit
  `--agent borg1 [--parent-session <uuid>]`.
- Preflight verifying the `borg1` CLI, canonical parent UUID, on-disk session
  log (`BORG1_SESSION_FILE` when matching `BORG1_SESSION_ID`, else
  `~/.borg1/sessions/<id>.jsonl`), `--back-turns` bounds, and help flag
  documentation (no version floor enforced; verified on `borg1 1.0.5`).
- Lazy single-shot interactive paste command
  (`cd '<worktree>' && borg1 --fork '<parent>' --session-id '<child>' [--cut-seq <SEQ> | --back-turns <N>] -n '<name>' [extra_args...]`)
  plus in-place resume (`cd '<dir>' && borg1 --resume '<id>'`).
- Turn-cutoff safety: when invoked inside a live mid-turn `borg1` session,
  automatically pin `--cut-seq <safe_tip>` so the forked child excludes the
  invoking `"fork this session"` turn and opens idle; expose `--back-turns N`
  on `agent-fork fork` for stepping back `N` additional completed turns.
- Read-only, lock-free, bounded session inspection (`agent-fork session` and
  `agent-fork session validate --agent borg1`): transcript path, session name
  from `session_renamed` records, native `parent_session_id` lineage and parent
  name from sibling logs, and `address_only` `message_route` (`borg1-session`).
- `[agents.borg1]` `extra_args` configuration, `doctor` bounded/escaped row and
  recipe-flag check, shell completions, documentation (`README.md`,
  `docs/session-inspection.md`, `docs/testing/TEST-MATRIX.md`), and companion
  skill reference (`.agents/skills/agent-fork/references/output-borg1.md`).

## Out of scope

- Modifying existing Claude, Codex, Muse, or OpenCode behavior beyond additive
  `borg1` parity (e.g., listing `borg1` in multi-agent help/errors and treating
  `BORG1_SESSION_ID` as an ambiguous/foreign signal).
- Eagerly mutating `borg1` session logs during `agent-fork fork` or `--dry-run`.
- Implementing `--back-turns` for agents other than `borg1`.

## Decisions

- **Q1.A (2026-11-27):** Lazy single-shot interactive paste command
  (`borg1 --fork <parent> --session-id <child> ...`), matching Claude's
  zero-agent-mutation model rather than eager `borg1 exec --fork`.
- **Q2.A (2026-11-27):** Register P11 directly on the trunk with TDD tasks
  matching P08/P09.
- **Q3.C (2026-11-28):** Implement `--back-turns <N>` and `--cut-seq <SEQ>` in
  `borg1` first (`feat/fork-back-turns`), then wire full `borg1` support and
  turn-cutoff pinning into `agent-fork`.

## Tasks

- [x] **P11-TS01** — Add failing unit tests for `borg1` detection, ambiguity, explicit `--agent borg1`, preflight, log parsing, turn-cutoff calculation, native commands, and `[agents.borg1]` config (`G-BRG` U-tier rows)
- [x] **P11-TS02** — Add failing pipeline tests for `borg1` end-to-end git fork (idle, live mid-turn `--cut-seq` pinning, `--back-turns`, preflight rollback, no Claude lineage claim) (`G-BRG` F-tier rows)
- [x] **P11-TS03** — Add failing CLI, `session`, `doctor`, and skill-reference tests for `borg1` (`G-BRG` C-tier rows + `tests/skill/test_output_references.py`)
- [x] **P11-T01** — Implement `borg1` detection, lock-free bounded log parser, preflight, and native fork/resume command rendering in `src/agent_fork/agents.py`
- [x] **P11-T02** — Wire `borg1` planned child UUID, `cut_seq` / `back_turns` resolution, and Claude-only lineage guard in `src/agent_fork/pipeline.py`
- [x] **P11-T03** — Implement `borg1` transcript, lock-free name/lineage inspection, mid-turn `fork_command` cutoff, and `address_only` `message_route` in `src/agent_fork/session.py`
- [x] **P11-T04** — Add `[agents.borg1]` `extra_args` config, bounded `borg1 CLI` doctor row, CLI options (`--agent borg1`, `--back-turns`), and shell completions across `models.py`, `config.py`, `doctor.py`, `cli.py`, and `completion.py`
- [x] **P11-T05** — Update `docs/testing/TEST-MATRIX.md` (`G-BRG`), `README.md`, `docs/session-inspection.md`, `.agents/skills/agent-fork/SKILL.md`, and add `.agents/skills/agent-fork/references/output-borg1.md`
- [x] **P11-T06** — Run full verification gates (`just all`, `just check-matrix`, `just strict-collect`, `just clean-install`) and live end-to-end verification against the built `borg1` binary
