#!/usr/bin/env bash
set -euo pipefail

# Split out of scripts/check_git_matrix.sh so the ITA compatibility gate no
# longer pays for this benchmark on every pull request: in CI the benchmark
# took ~238s of a ~280s step (fixture build ~98s, the measured fork ~88s,
# fixture teardown ~50s), while the compatibility tests took ~41s.
# .github/workflows/clone-cost.yml runs it on push to main, nightly, on
# demand, and on pull requests that touch the clone/submodule-carry path.

worktree_root=$(git rev-parse --show-toplevel)

# agent_fork_bin points into the project venv; check_git_matrix.sh used to
# create it as a side effect of `uv run pytest`, so build it explicitly here.
echo "TEMP-PHASE start $SECONDS" >&2
(cd "$worktree_root" && uv sync --locked)

# Clone-cost measurement (A6b step 7). Fork a fixture with one large
# submodule versus a size-matched fixture with none, wall-clock both, and
# report the delta. No numeric gate: one data point is not a regression
# budget. But an unrecorded number is the same silent-"acceptable" failure
# gate-4 pass 1 finding 3 already complained about, in a different shape --
# so the number gets measured and written down, not assumed.
#
# Measured 2026-08-21, this machine, system Git (Apple Git), a 50,002-object
# submodule (50,000 tracked files, one commit, gc.auto disabled so the
# object count stays representative rather than getting silently packed):
# with-submodule fork = 40-63s across repeated runs (system-load-sensitive),
# without-submodule fork = 1s. Re-run this function and update the comment
# if the recipe's cost profile changes materially.
measure_clone_cost() {
  local agent_fork_bin
  # Gate-6 finding 8: this benchmark used the caller's REAL, shared XDG
  # registry with fixed names (bench-with/bench-without) -- add_entry()
  # replaces any same-name record, so a real fork the user happened to have
  # registered under either name would be silently overwritten, and `set -e`
  # meant a failing benchmark command skipped cleanup entirely. Isolating
  # XDG_STATE_HOME to this run's own tmp dir removes both risks at once.
  #
  # Gate-6 round 2 finding 2: a RETURN trap only fires when the function
  # actually returns; `set -e` (the script's top-level `set -euo pipefail`)
  # does not "return" from a failing function, it exits the whole process,
  # so a RETURN trap here left the large temp fixture on disk on any
  # mid-benchmark failure (confirmed empirically: a probe script with an
  # identical RETURN trap printed no trap output and exited 1 on a `false`
  # inside the function). An EXIT trap fires in both cases.
  #
  # `tmp` is deliberately NOT `local`: an EXIT trap fires at PROCESS exit,
  # after this function has already returned, so a `local tmp` binding
  # would be out of scope by then (confirmed empirically -- `set -u` killed
  # it with "tmp: unbound variable"). Baking the path into the trap command
  # as a literal string (via double-quoting) was gate-6 round 2's own first
  # fix for that, but round 3 found IT unsafe too: if `$tmp` ever contains
  # a single quote (possible if `$TMPDIR` itself does), the baked-in
  # `rm -rf '$tmp'` string breaks on the embedded quote. A plain global
  # variable sidesteps both problems: the trap can stay single-quoted
  # (safe, normal deferred evaluation) and still see `$tmp` at fire time
  # because the variable was never local to begin with.
  #
  # The removal runs in the background: deleting the 100k-file fixture took
  # ~22s locally and ~50s in CI, and nothing after this script needs it gone.
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp" >/dev/null 2>&1 &' EXIT
  export XDG_STATE_HOME="$tmp/xdg-state"
  agent_fork_bin="$worktree_root/.venv/bin/agent-fork"

  echo "TEMP-PHASE after-uv-sync $SECONDS" >&2
  local sub="$tmp/big-submodule"
  git init -q "$sub"
  git -C "$sub" config user.email bench@example.com
  git -C "$sub" config user.name bench
  # 50k loose objects exceeds the default gc.auto threshold (~6700): the
  # commit below spawns a background `git gc --auto`, which races the
  # submodule-add clone immediately after it and intermittently fails with
  # "failed to copy file ... No such file or directory" when gc prunes a
  # loose object the clone is mid-copy on. Disable it in this throwaway
  # fixture rather than fixing the race by ordering (found by running this
  # script for real: 3/3 failures until this fix, 0/N after).
  git -C "$sub" config gc.auto 0
  local i
  for i in $(seq 1 50000); do
    printf '%d' "$i" >"$sub/file-$i.txt"
  done
  echo "TEMP-PHASE after-file-writes $SECONDS" >&2
  # Fixture build time is not measured, and a serial `git add -A` writing
  # 50k loose objects was its largest cost (~48s locally). Write the same
  # loose objects with parallel `hash-object -w` workers, then stage them
  # from the computed OIDs. The result is identical to `add -A`: 50,002
  # loose objects after the commit and the same tree OID (verified against
  # the serial build). The refresh fills in the index stat data `add -A`
  # would have recorded.
  local jobs chunk
  jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)
  seq 1 50000 | sed 's/.*/file-&.txt/' >"$tmp/paths"
  split -l "$(((50000 + jobs - 1) / jobs))" "$tmp/paths" "$tmp/paths-chunk."
  for chunk in "$tmp"/paths-chunk.*; do
    (cd "$sub" && git hash-object -w --stdin-paths <"$chunk" | paste -d' ' - "$chunk" >"$chunk.oid") &
  done
  wait
  cat "$tmp"/paths-chunk.*.oid |
    awk '{ print "100644 " $1 "\t" $2 }' |
    git -C "$sub" update-index --add --index-info
  git -C "$sub" update-index -q --refresh
  git -C "$sub" commit -q -m 'seed 50k objects'
  echo "TEMP-PHASE after-objects-and-commit $SECONDS" >&2
  local loose
  loose=$(git -C "$sub" count-objects | cut -d' ' -f1)
  if [ "$loose" -ne 50002 ]; then
    echo "clone-cost: fixture has $loose loose objects, expected 50002" >&2
    exit 1
  fi

  local with_sub="$tmp/parent-with-submodule"
  git init -q "$with_sub"
  git -C "$with_sub" config user.email bench@example.com
  git -C "$with_sub" config user.name bench
  git -C "$with_sub" -c protocol.file.allow=always submodule add -q "$sub" vendor/big
  git -C "$with_sub" commit -q -m 'add big submodule'

  echo "TEMP-PHASE after-submodule-add $SECONDS" >&2
  local without_sub="$tmp/parent-without-submodule"
  git init -q "$without_sub"
  git -C "$without_sub" config user.email bench@example.com
  git -C "$without_sub" config user.name bench
  printf 'placeholder\n' >"$without_sub/placeholder.txt"
  git -C "$without_sub" add placeholder.txt
  git -C "$without_sub" commit -q -m 'placeholder, no submodule'

  local t0 t1 with_elapsed without_elapsed
  t0=$(date +%s)
  (
    cd "$with_sub"
    GIT_AUTHOR_NAME=bench GIT_AUTHOR_EMAIL=bench@example.com \
      GIT_COMMITTER_NAME=bench GIT_COMMITTER_EMAIL=bench@example.com \
      "$agent_fork_bin" fork bench-with --no-agent -o json >/dev/null
  )
  t1=$(date +%s)
  with_elapsed=$((t1 - t0))

  t0=$(date +%s)
  (
    cd "$without_sub"
    GIT_AUTHOR_NAME=bench GIT_AUTHOR_EMAIL=bench@example.com \
      GIT_COMMITTER_NAME=bench GIT_COMMITTER_EMAIL=bench@example.com \
      "$agent_fork_bin" fork bench-without --no-agent -o json >/dev/null
  )
  t1=$(date +%s)
  without_elapsed=$((t1 - t0))

  printf 'clone-cost: with-submodule=%ss without-submodule=%ss delta=%ss\n' \
    "$with_elapsed" "$without_elapsed" "$((with_elapsed - without_elapsed))"

  # Deregister before the EXIT trap removes $tmp (which now also holds the
  # isolated registry): agent-fork's own cleanup needs the worktree path to
  # still exist, so this must run first or it leaves an orphaned registry
  # entry with no path left to clean it up by (the cleanup command needs to
  # cd into the target). Harmless either way now that XDG_STATE_HOME is
  # isolated -- this is a smoke test of the real cleanup path, not a safety
  # requirement.
  "$agent_fork_bin" cleanup bench-with --force --yes >/dev/null 2>&1 || true
  "$agent_fork_bin" cleanup bench-without --force --yes >/dev/null 2>&1 || true
}

measure_clone_cost
