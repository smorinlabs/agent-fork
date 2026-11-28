"""P11 — borg1 fork pipeline (tier F).

Matrix: docs/testing/TEST-MATRIX.md §G-BRG.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

PARENT = "01960000-0000-7000-8000-111111111111"
CHILD = "01960000-0000-7000-8000-222222222222"

BORG1_HELP = """\
Options:
  -r, --resume [<RESUME>]  Resume
      --fork [<FORK>]      Fork
      --back-turns <N>     Back turns
      --cut-seq <SEQ>      Cut seq
      --session-id <ID>    Session id
  -n, --name <NAME>        Name
"""


def _write_log(
    path: Path, session_id: str, entries: Sequence[Mapping[str, object]], repo: Path
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {
        "type": "header",
        "format_version": 3,
        "session_id": session_id,
        "created_ms": 1,
        "repo_root": str(repo),
        "cwd": str(repo),
    }
    lines = [json.dumps(header)]
    for idx, rec in enumerate(entries, start=1):
        lines.append(json.dumps({"seq": idx, "ts_ms": idx + 1, **rec}))
    path.write_text("\n".join(lines) + "\n")


def _turn(prompt: str, reply: str) -> list[dict[str, object]]:
    return [
        {"type": "user_message", "text": prompt},
        {
            "type": "assistant_message",
            "provider": "test",
            "model": "m",
            "blocks": [{"type": "text", "text": reply}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        },
        {"type": "turn_ended", "outcome": "completed"},
    ]


def _fake_borg1(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / "borg1"
    exe.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  --version) printf 'borg1 1.0.5\\n'; exit 0 ;;\n"
        f"  --help) cat <<'__H__'\n{BORG1_HELP}\n__H__\nexit 0 ;;\n"
        "esac\n"
        "exit 0\n"
    )
    exe.chmod(0o755)
    return exe


@pytest.mark.matrix("T-BRG-13")
def test_borg1_idle_fork_pipeline_creates_verified_worktree_without_claude_lineage(
    repo_scenario, tmp_path
):
    from agent_fork.agents import AgentContext
    from agent_fork.lineage import find_lineage
    from agent_fork.pipeline import ForkRequest, fork

    world = repo_scenario()
    exe = _fake_borg1(tmp_path)
    home = tmp_path / "home"
    log = home / ".borg1" / "sessions" / f"{PARENT}.jsonl"
    _write_log(log, PARENT, _turn("turn 1", "ans 1"), world.parent_path)
    before_bytes = log.read_bytes()

    env = {
        **world.env,
        "HOME": str(home),
        "PATH": f"{exe.parent}{os.pathsep}{world.env['PATH']}",
    }
    dest = tmp_path / "wt-idle"
    result = fork(
        ForkRequest(
            parent=world.parent_path,
            destination=dest,
            name="try-borg1",
            branch="fork/try-borg1",
            agent=AgentContext("borg1", PARENT),
            child_session_id=CHILD,
            extra_args=("--trust",),
        ),
        env=env,
    )
    assert result.creation.path == dest.resolve()
    assert result.launch.child_session_id == CHILD
    assert result.launch.command == (
        f"cd {dest.resolve()} && borg1 --fork {PARENT} "
        f"--session-id {CHILD} -n try-borg1 --trust"
    )
    assert log.read_bytes() == before_bytes
    assert find_lineage("claude", CHILD, env=env) is None


@pytest.mark.matrix("T-BRG-14")
def test_borg1_mid_turn_fork_pins_cut_seq_and_back_turns_validates_before_mutation(
    repo_scenario, tmp_path, monkeypatch
):
    import agent_fork.agents as agents_mod
    from agent_fork.agents import AgentContext
    from agent_fork.errors import AgentPreflightError
    from agent_fork.pipeline import ForkRequest, fork

    world = repo_scenario()
    exe = _fake_borg1(tmp_path)
    home = tmp_path / "home"
    log = home / ".borg1" / "sessions" / f"{PARENT}.jsonl"
    entries = (
        _turn("turn 1", "ans 1")
        + _turn("turn 2", "ans 2")
        + [
            {"type": "user_message", "text": "fork this session"},
            {
                "type": "tool_dispatched",
                "call_id": "c1",
                "name": "Bash",
                "args": {"command": "agent-fork fork"},
            },
        ]
    )
    _write_log(log, PARENT, entries, world.parent_path)
    env = {
        **world.env,
        "HOME": str(home),
        "PATH": f"{exe.parent}{os.pathsep}{world.env['PATH']}",
        "BORG1_SESSION_ID": PARENT,
        "BORG1_SESSION_FILE": str(log),
    }

    # Mid-turn default pins --cut-seq 6 (excludes open invoking turn).
    dest1 = tmp_path / "wt-mid"
    r1 = fork(
        ForkRequest(
            parent=world.parent_path,
            destination=dest1,
            name="mid-turn",
            branch="fork/mid-turn",
            agent=AgentContext("borg1", PARENT),
            child_session_id=CHILD,
        ),
        env=env,
    )
    assert r1.launch.command == (
        f"cd {dest1.resolve()} && borg1 --fork {PARENT} "
        f"--session-id {CHILD} --cut-seq 6 -n mid-turn"
    )

    # --back-turns 1 excludes open turn + turn 2 -> --cut-seq 3.
    dest2 = tmp_path / "wt-bt1"
    r2 = fork(
        ForkRequest(
            parent=world.parent_path,
            destination=dest2,
            name="back-one",
            branch="fork/back-one",
            agent=AgentContext("borg1", PARENT),
            child_session_id=CHILD,
            back_turns=1,
        ),
        env=env,
    )
    assert r2.launch.command == (
        f"cd {dest2.resolve()} && borg1 --fork {PARENT} "
        f"--session-id {CHILD} --cut-seq 3 -n back-one"
    )

    # Out-of-range --back-turns 5 refuses BEFORE creating dest3 or branch.
    dest3 = tmp_path / "wt-bad"
    with pytest.raises(AgentPreflightError, match="only has 2 completed turn"):
        fork(
            ForkRequest(
                parent=world.parent_path,
                destination=dest3,
                name="bad-bt",
                branch="fork/bad-bt",
                agent=AgentContext("borg1", PARENT),
                back_turns=5,
            ),
            env=env,
        )
    assert not dest3.exists()

    # Truncated log + --back-turns refuses BEFORE creating dest4 or branch.
    header_len = len(log.read_bytes().splitlines()[0])
    monkeypatch.setattr(agents_mod, "BORG1_LOG_BYTE_LIMIT", header_len + 32)
    dest4 = tmp_path / "wt-trunc-bt"
    with pytest.raises(AgentPreflightError, match="bounded scan cap"):
        fork(
            ForkRequest(
                parent=world.parent_path,
                destination=dest4,
                name="trunc-bt",
                branch="fork/trunc-bt",
                agent=AgentContext("borg1", PARENT),
                back_turns=1,
            ),
            env=env,
        )
    assert not dest4.exists()
