# P12 — CI parallel tests and faster clone-cost fixture

**References**
- **Trunk:** [PROJECTS.md](../PROJECTS.md)
- **Discussion:** https://github.com/smorinlabs/agent-fork/pull/90 (this project's PR)
- **Prior art:** [P10 — CI macOS compatibility job speedup](P10-ci-macos-compat-speedup.md) (split the clone-cost benchmark into `clone-cost.yml`)

## [x] Project P12: CI parallel tests and faster clone-cost fixture (CI only, no release)
**Goal**: cut `ci.yml` wall-clock to ≤2 minutes, and `clone-cost.yml` as far as
possible, without dropping any coverage.

Evidence before (run 50459654984 on `main`): `ci.yml` 2m37s–3m24s. The critical
path was the ubuntu job "Matrix, strict collection, and tests" at 2m32s, of
which `just all` (the serial hermetic suite) took 1m58s. `clone-cost.yml` run
50484615085 took 3m00s, with `just measure-clone-cost` at 2m49s.

- Run the hermetic suite (`just test`, and so `just all`) and `just test-cli`
  with `pytest-xdist -n auto`. `test-signals`, `check-matrix`, and
  `strict-collect` stay serial.
- Make tests that were sensitive to load or thread count safe to run in parallel, without changing what they assert.
- Build the clone-cost fixture faster, producing the same fixture: same tree
  OID and 50,002 loose objects. Leave the measured fork untouched.
- `just ci-local` keeps running `measure-clone-cost` on macOS (owner decision,
  2026-12-19).

**Out of Scope**
- Changing what the clone-cost benchmark measures, or making it a required check.
- Caching the Flox install: the macOS job is no longer the critical path.

**TDD: not applicable** — CI and test-harness changes; verified by CI timings
and repeated green runs.

### Tests & Tasks
- [x] [P12-T01] Add `pytest-xdist` to the dev group; run `just test` with `-n auto`
- [x] [P12-T02] Make T-INC-19 and the `test_cli.py` SIGINT-window test signal the main thread (`pthread_kill`) so the per-thread mask holds under xdist's extra execnet thread
- [x] [P12-T03] Restore the default timeouts in T-RBK-21 and the OpenCode lookup test after their deliberately slow case
- [x] [P12-T04] Run `just test-cli` with `-n auto`
- [x] [P12-T05] Clone-cost fixture: parallel `hash-object -w` + `update-index --index-info`, a loose-object count check, parallel submodule checkout, and background teardown
- [x] [P12-T06] Refresh the runtime comments in `ci.yml` and `clone-cost.yml`
- [x] [P12-TS01] PR CI: `ci.yml` ≤2 minutes
      PR #90 run on dff6729: slowest job 82s (macOS compat), ubuntu tests 69s, conformance 31s. Clone-cost 182s → 167s on 43c6260 (setup ~85s: file writes 6s, objects+commit 31s, submodule add 48s; measured fork 50–67s), so clone-cost did not reach ≤2 minutes. Across PR runs the job took 132–182s (was 169–326s on `main`); the measured fork stayed within its historical 50–95s spread (51–72s on the new fixture). `checkout.workers=0` had no clear effect on CI (setup ~80s and ~97s against ~99s without it); kept as harmless.
- [x] [P12-TS02] Stability: 5 consecutive green `ci.yml` runs on the PR head
      Green on dff6729, 43c6260, d9f4d77, and 4 attempts of run 50591778727 on 9cbb302 (slowest job 71–93s, ubuntu tests 65–80s, conformance 24–32s).
- [x] [P12-T07] Close P12 after PR #90 merges
      PR #90 merged as ecf1da2 on 2026-12-20; main checkout fast-forwarded.
