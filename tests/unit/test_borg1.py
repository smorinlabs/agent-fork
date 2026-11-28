"""P11 — borg1 as a full agent (tier U).

Matrix: docs/testing/TEST-MATRIX.md §G-BRG.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

PARENT = "01960000-0000-7000-8000-111111111111"
CHILD = "01960000-0000-7000-8000-222222222222"
GRANDPARENT = "01960000-0000-7000-8000-000000000001"

BORG1_HELP = """\
borg1 1.0.5
Minimal coding agent CLI, TUI, and session server

Usage: borg1 [OPTIONS] [COMMAND]

Options:
  -c, --continue
          Continue the most recent non-empty saved session
  -r, --resume [<RESUME>]
          Resume a saved session by id, prefix, or name
      --fork [<FORK>]
          Fork a saved session into a new child session
      --back-turns <N>
          Go back N completed turns when creating a --fork
      --cut-seq <SEQ>
          Fork at an exact parent log sequence boundary
      --session-id <SESSION_ID>
          Pin a specific UUID for a new or forked session
  -n, --name <NAME>
          Set an initial human-readable name for the session
      --all
          Widen lookups across all workspaces
"""


def _write_borg1_log(
    path: Path,
    session_id: str,
    *,
    parent_session_id: str | None = None,
    entries: Sequence[Mapping[str, object]] | None = None,
    repo_root: str = "/repo",
    trailing_raw: bytes = b"",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    header: dict[str, object] = {
        "type": "header",
        "format_version": 3,
        "session_id": session_id,
        "created_ms": 1,
        "repo_root": repo_root,
        "cwd": repo_root,
    }
    if parent_session_id is not None:
        header["parent_session_id"] = parent_session_id
        header["forked_from_seq"] = 3
    lines = [json.dumps(header)]
    for idx, record in enumerate(entries or (), start=1):
        lines.append(json.dumps({"seq": idx, "ts_ms": idx + 1, **record}))
    payload = ("\n".join(lines) + "\n").encode("utf-8") + trailing_raw
    path.write_bytes(payload)
    return path


def _completed_turn(prompt: str, reply: str) -> list[dict[str, object]]:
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


def _open_fork_turn() -> list[dict[str, object]]:
    return [
        {"type": "user_message", "text": "fork this session"},
        {
            "type": "assistant_message",
            "provider": "test",
            "model": "m",
            "blocks": [
                {
                    "type": "tool_use",
                    "id": "call-fork",
                    "name": "Bash",
                    "args": {"command": "agent-fork fork"},
                }
            ],
            "stop_reason": "tool_use",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        },
        {
            "type": "tool_dispatched",
            "call_id": "call-fork",
            "name": "Bash",
            "args": {"command": "agent-fork fork"},
        },
    ]


def _fake_borg1(
    tmp_path: Path,
    *,
    version: str = "borg1 1.0.5",
    help_text: str = BORG1_HELP,
    version_rc: int = 0,
    help_rc: int = 0,
) -> Path:
    bin_dir = tmp_path / "borg1-bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / "borg1"
    exe.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        f"  --version) printf '%s\\n' {json.dumps(version)}; exit {version_rc} ;;\n"
        f"  --help) cat <<'__HELP__'\n{help_text}\n__HELP__\nexit {help_rc} ;;\n"
        "esac\n"
        "exit 0\n"
    )
    exe.chmod(0o755)
    return exe


def _borg1_env(world, tmp_path: Path, **extra: str) -> dict[str, str]:
    exe = _fake_borg1(tmp_path)
    return {
        **world.env,
        "HOME": str(tmp_path / "home"),
        "PATH": f"{exe.parent}{os.pathsep}{world.env['PATH']}",
        **extra,
    }


# --- detection ---------------------------------------------------------------


@pytest.mark.matrix("T-BRG-01")
def test_borg1_session_id_alone_detects_borg1():
    from agent_fork.agents import (
        AgentContext,
        assess_agent_signals,
        detect_agent,
        resolve_agent_mode,
    )

    env = {"BORG1_SESSION_ID": PARENT}
    assessment = assess_agent_signals(env)
    assert assessment.status == "detected"
    assert assessment.context == AgentContext("borg1", PARENT)
    assert assessment.present == ("BORG1_SESSION_ID",)
    assert assessment.missing == ()
    assert detect_agent(env) == AgentContext("borg1", PARENT)
    for mode in ("auto", "strict"):
        assert resolve_agent_mode(mode, env) == AgentContext("borg1", PARENT)
    assert resolve_agent_mode("git-only", env) is None


@pytest.mark.matrix("T-BRG-02")
def test_borg1_with_any_other_agent_signal_is_ambiguous():
    from agent_fork.agents import (
        assess_agent_signals,
        detect_agent,
        resolve_agent_mode,
    )
    from agent_fork.errors import AgentDetectionError

    others = (
        {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": CHILD},
        {"CLAUDECODE": "1"},
        {"CLAUDE_CODE_SESSION_ID": CHILD},
        {"CODEX_THREAD_ID": CHILD},
        {"MUSE_SESSION_ID": CHILD},
        {"OPENCODE_SESSION_ID": "ses_abc123"},
    )
    for other in others:
        env = {**other, "BORG1_SESSION_ID": PARENT}
        assessment = assess_agent_signals(env)
        assert assessment.status == "ambiguous"
        assert assessment.context is None
        assert "BORG1_SESSION_ID" in assessment.present
        assert "borg1" in assessment.diagnosis()
        with pytest.raises(AgentDetectionError, match="--agent"):
            detect_agent(env)
        with pytest.raises(AgentDetectionError):
            resolve_agent_mode("auto", env)


@pytest.mark.matrix("T-BRG-03")
def test_explicit_borg1_agent_and_five_agent_error():
    from agent_fork.agents import detect_agent
    from agent_fork.errors import AgentDetectionError

    explicit = detect_agent({}, explicit_agent="borg1", explicit_parent_session=CHILD)
    assert (explicit.agent, explicit.parent_session_id) == ("borg1", CHILD)
    from_env = detect_agent(
        {"BORG1_SESSION_ID": PARENT, "CLAUDECODE": "1"}, explicit_agent="borg1"
    )
    assert from_env.parent_session_id == PARENT
    with pytest.raises(AgentDetectionError, match="--parent-session"):
        detect_agent({}, explicit_agent="borg1")
    with pytest.raises(
        AgentDetectionError, match="claude, codex, muse, opencode, or borg1"
    ):
        detect_agent({}, explicit_agent="alien", explicit_parent_session="x")


# --- preflight ---------------------------------------------------------------


@pytest.mark.matrix("T-BRG-04")
def test_borg1_preflight_refuses_missing_cli_bad_version_non_uuid_and_missing_log(
    repo_scenario, tmp_path
):
    from agent_fork.agents import AgentContext, preflight_agent
    from agent_fork.errors import AgentPreflightError

    world = repo_scenario()
    env = _borg1_env(world, tmp_path)
    log = Path(env["HOME"]) / ".borg1" / "sessions" / f"{PARENT}.jsonl"
    _write_borg1_log(log, PARENT, entries=_completed_turn("hi", "hello"))

    with pytest.raises(AgentPreflightError, match="borg1 CLI is missing"):
        preflight_agent(AgentContext("borg1", PARENT), {**env, "PATH": "/nonexistent"})

    with pytest.raises(AgentPreflightError, match="version was unreadable"):
        preflight_agent(
            AgentContext("borg1", PARENT), env, version_output="borg1 dev-build"
        )

    with pytest.raises(AgentPreflightError, match="not a session UUID"):
        preflight_agent(AgentContext("borg1", "not-a-uuid"), env)

    # Ephemeral / missing log file refuses with session_not_found (exit 3).
    with pytest.raises(AgentPreflightError) as caught:
        preflight_agent(AgentContext("borg1", CHILD), env)
    assert caught.value.code == "session_not_found"
    assert caught.value.exit_code == 3
    assert CHILD in str(caught.value)
    assert "doctor" in str(caught.value)


@pytest.mark.matrix("T-BRG-05")
def test_borg1_preflight_resolves_log_and_validates_back_turns(
    repo_scenario, tmp_path, monkeypatch
):
    import agent_fork.agents as agents_mod
    from agent_fork.agents import AgentContext, preflight_agent
    from agent_fork.errors import AgentPreflightError

    world = repo_scenario()
    env = _borg1_env(world, tmp_path)
    entries = (
        _completed_turn("t1", "a1") + _completed_turn("t2", "a2") + _open_fork_turn()
    )
    # Custom location via BORG1_SESSION_FILE when matching BORG1_SESSION_ID.
    custom_log = tmp_path / "custom-sessions" / f"{PARENT}.jsonl"
    _write_borg1_log(custom_log, PARENT, entries=entries)
    env_with_file = {
        **env,
        "BORG1_SESSION_ID": PARENT,
        "BORG1_SESSION_FILE": str(custom_log),
    }

    # No version floor enforced (0.0.1 passes); mid-turn automatically pins safe_tip=6.
    res = preflight_agent(
        AgentContext("borg1", PARENT), env_with_file, version_output="borg1 0.0.1"
    )
    assert res.agent == "borg1"
    assert res.version == (0, 0, 1)
    assert res.notices == ()
    assert res.cut_seq == 6

    # --back-turns 1 steps back 1 completed turn before safe_tip -> cut_seq=3.
    res_b1 = preflight_agent(AgentContext("borg1", PARENT), env_with_file, back_turns=1)
    assert res_b1.cut_seq == 3

    # --back-turns 2 steps back all 2 completed turns -> cut_seq=0.
    res_b2 = preflight_agent(AgentContext("borg1", PARENT), env_with_file, back_turns=2)
    assert res_b2.cut_seq == 0

    # --back-turns 3 exceeds 2 completed turns -> refused before mutation.
    with pytest.raises(AgentPreflightError, match="only has 2 completed turn"):
        preflight_agent(AgentContext("borg1", PARENT), env_with_file, back_turns=3)

    # Explicit parent different from BORG1_SESSION_ID ignores BORG1_SESSION_FILE.
    other_log = Path(env["HOME"]) / ".borg1" / "sessions" / f"{CHILD}.jsonl"
    _write_borg1_log(other_log, CHILD, entries=_completed_turn("only", "one"))
    res_other = preflight_agent(AgentContext("borg1", CHILD), env_with_file)
    assert res_other.cut_seq is None

    # Truncated log: --back-turns refuses before mutation; default emits an explicit
    # notice disclosing that open-turn status could not be checked / --cut-seq unpinned.
    header_len = len(custom_log.read_bytes().splitlines()[0])
    monkeypatch.setattr(agents_mod, "BORG1_LOG_BYTE_LIMIT", header_len + 32)
    with pytest.raises(AgentPreflightError) as truncated_err:
        preflight_agent(AgentContext("borg1", PARENT), env_with_file, back_turns=1)
    assert truncated_err.value.code == "session_not_found"
    assert truncated_err.value.exit_code == 3
    assert "bounded scan cap" in str(truncated_err.value)
    assert "--back-turns 1" in str(truncated_err.value)

    res_trunc = preflight_agent(AgentContext("borg1", PARENT), env_with_file)
    assert res_trunc.cut_seq is None
    assert any("bounded scan cap" in n and "--cut-seq" in n for n in res_trunc.notices)


@pytest.mark.matrix("T-BRG-06")
def test_borg1_help_drift_unverified_and_recipe_flags_coverage(repo_scenario, tmp_path):
    from agent_fork.agents import (
        BORG1_RECIPE_FLAGS,
        AgentContext,
        build_launch_command,
        preflight_agent,
        recipe_flags,
    )

    world = repo_scenario()
    env = _borg1_env(world, tmp_path)
    log = Path(env["HOME"]) / ".borg1" / "sessions" / f"{PARENT}.jsonl"
    _write_borg1_log(log, PARENT, entries=_completed_turn("t1", "a1"))

    drifted = preflight_agent(
        AgentContext("borg1", PARENT),
        env,
        help_output="Options:\n  --fork [<FORK>]  Fork\n",
    )
    assert any("--session-id" in n and "--cut-seq" in n for n in drifted.notices)

    unreadable = preflight_agent(AgentContext("borg1", PARENT), env, help_output="")
    assert any("unverified" in n for n in unreadable.notices)

    # Every flag rendered across idle and cut-seq launch modes is declared in
    # BORG1_RECIPE_FLAGS, and vice versa.
    rendered: set[str] = set()
    for cut_seq in (None, 3):
        launch = build_launch_command(
            AgentContext("borg1", PARENT),
            worktree=Path("/tmp/wt"),
            name="demo",
            cut_seq=cut_seq,
        )
        rendered.update(re.findall(r"(?<!\S)-{1,2}[A-Za-z][\w-]*", launch.command))
    assert rendered == set(recipe_flags("borg1")) == set(BORG1_RECIPE_FLAGS)


# --- log reader & turn cutoff ------------------------------------------------


@pytest.mark.matrix("T-BRG-07")
def test_borg1_log_reader_extracts_name_lineage_turn_bounds_and_handles_torn_and_large(
    tmp_path, monkeypatch
):
    import agent_fork.agents as agents_mod

    entries = (
        _completed_turn("u1", "a1")
        + [{"type": "session_renamed", "name": "first"}]
        + _completed_turn("u2", "a2")
        + [{"type": "session_renamed", "name": "second"}]
        + _open_fork_turn()
    )
    log = _write_borg1_log(
        tmp_path / f"{CHILD}.jsonl",
        CHILD,
        parent_session_id=PARENT,
        entries=entries,
        trailing_raw=b'{"seq":999,"truncated',
    )
    meta = agents_mod.read_borg1_log(log)
    assert meta is not None
    assert meta.session_id == CHILD
    assert meta.parent_session_id == PARENT
    assert meta.name == "second"
    assert meta.turn_open is True
    assert meta.safe_tip_seq == 7  # u1(1),a1(2),end(3),ren(4),u2(5),a2(6),end(7)
    assert meta.completed_user_seqs == (1, 5)
    assert meta.truncated is False

    # Rename cleared with null.
    cleared_log = _write_borg1_log(
        tmp_path / "cleared.jsonl",
        CHILD,
        entries=_completed_turn("u1", "a1")
        + [{"type": "session_renamed", "name": "temp"}]
        + [{"type": "session_renamed", "name": None}],
    )
    cleared = agents_mod.read_borg1_log(cleared_log)
    assert cleared is not None
    assert cleared.name is None
    assert cleared.turn_open is False
    assert cleared.safe_tip_seq == 5
    assert cleared.completed_user_seqs == (1,)

    # Oversized log stops at bound and flags truncated=True.
    header_len = len(log.read_bytes().splitlines()[0])
    monkeypatch.setattr(agents_mod, "BORG1_LOG_BYTE_LIMIT", header_len + 32)
    big = agents_mod.read_borg1_log(log)
    assert big is not None
    assert big.truncated is True
    assert big.parent_session_id == PARENT


# --- native commands ---------------------------------------------------------


@pytest.mark.matrix("T-BRG-08")
def test_borg1_native_commands_quote_pin_cutoff_and_refuse_unsafe_input():
    from agent_fork.agents import (
        AgentContext,
        UnsafeCommandInputError,
        build_launch_command,
        build_session_fork_command,
        build_session_resume_command,
    )

    ctx = AgentContext("borg1", PARENT)
    wt = Path("/tmp/my wt's dir")

    idle = build_launch_command(
        ctx,
        worktree=wt,
        name="try-redis",
        extra_args=("--model", "claude-sonnet"),
        child_session_id=CHILD,
    )
    assert idle.child_session_id == CHILD
    assert idle.command == (
        "cd '/tmp/my wt'\"'\"'s dir' && borg1 --fork "
        f"{PARENT} --session-id {CHILD} -n try-redis --model claude-sonnet"
    )

    pinned = build_launch_command(
        ctx,
        worktree=Path("/tmp/wt"),
        name="clean-branch",
        child_session_id=CHILD,
        cut_seq=6,
    )
    assert pinned.command == (
        f"cd /tmp/wt && borg1 --fork {PARENT} "
        f"--session-id {CHILD} --cut-seq 6 -n clean-branch"
    )

    sess_fork = build_session_fork_command(
        ctx, directory=Path("/tmp/wt"), child_session_id=CHILD, cut_seq=3
    )
    assert sess_fork.child_session_id == CHILD
    assert (
        sess_fork.command
        == f"cd /tmp/wt && borg1 --fork {PARENT} --session-id {CHILD} --cut-seq 3"
    )

    resume = build_session_resume_command(ctx, directory=Path("/tmp/wt"))
    assert resume.child_session_id is None
    assert resume.command == f"cd /tmp/wt && borg1 --resume {PARENT}"

    with pytest.raises(UnsafeCommandInputError):
        build_launch_command(
            AgentContext("borg1", f"{PARENT}\x1b[31m"),
            worktree=Path("/tmp/wt"),
            name="x",
        )


# --- session inspection & message route --------------------------------------


@pytest.mark.matrix("T-BRG-09")
def test_borg1_session_inspection_reports_lineage_route_and_cutoff(
    repo_scenario, tmp_path, monkeypatch
):
    import agent_fork.agents as agents_mod
    from agent_fork.session import inspect_session

    world = repo_scenario()
    home = tmp_path / "home"
    sessions_dir = home / ".borg1" / "sessions"
    _write_borg1_log(
        sessions_dir / f"{PARENT}.jsonl",
        PARENT,
        entries=_completed_turn("u1", "a1")
        + [{"type": "session_renamed", "name": "parent-title"}],
        repo_root=str(world.parent_path),
    )
    child_log = _write_borg1_log(
        sessions_dir / f"{CHILD}.jsonl",
        CHILD,
        parent_session_id=PARENT,
        entries=_completed_turn("u1", "a1")
        + [{"type": "session_renamed", "name": "child-title"}]
        + _open_fork_turn(),
        repo_root=str(world.parent_path),
    )

    env = {
        **world.env,
        "HOME": str(home),
        "BORG1_SESSION_ID": CHILD,
        "BORG1_SESSION_FILE": str(child_log),
    }
    inspected = inspect_session(
        env, cwd=world.parent_path, child_session_id=GRANDPARENT
    )
    assert inspected.agent == "borg1"
    assert inspected.current_session is not None
    assert inspected.current_session.id == CHILD
    assert inspected.current_session.id_source == "BORG1_SESSION_ID"
    assert inspected.current_session.name == "child-title"
    assert inspected.current_session.name_status == "resolved"
    assert inspected.current_session.name_source == "borg1-session-log"
    assert inspected.parent_session is not None
    assert inspected.parent_session.id == PARENT
    assert inspected.parent_session.id_source == "borg1-session-log"
    assert inspected.parent_session.name == "parent-title"
    assert inspected.parent_session.name_status == "resolved"
    assert inspected.lineage_status == "resolved"
    assert inspected.transcript.path == child_log.resolve()
    assert inspected.transcript.exists is True
    assert inspected.message_route.agent == "borg1"
    assert inspected.message_route.status == "address_only"
    assert inspected.message_route.address == CHILD
    assert inspected.message_route.name == "child-title"
    assert inspected.message_route.channel == "borg1-session"
    assert inspected.message_route.command is None
    assert inspected.fork_command.status == "available"
    # Live open turn -> fork_command automatically pins --cut-seq 3, with no notices.
    assert inspected.notices == ()
    assert inspected.fork_command.command == (
        f"cd {world.parent_path} && borg1 --fork {CHILD} "
        f"--session-id {GRANDPARENT} --cut-seq 3"
    )
    assert inspected.resume_command.status == "available"
    assert (
        inspected.resume_command.command
        == f"cd {world.parent_path} && borg1 --resume {CHILD}"
    )

    # Valid idle log emits no parsing-failure or truncation notices.
    idle_env = {**world.env, "HOME": str(home), "BORG1_SESSION_ID": PARENT}
    idle = inspect_session(
        idle_env, cwd=world.parent_path, child_session_id=GRANDPARENT
    )
    assert idle.notices == ()
    assert idle.fork_command.command == (
        f"cd {world.parent_path} && borg1 --fork {PARENT} --session-id {GRANDPARENT}"
    )

    # Truncated log omits --cut-seq and discloses that via notices.
    header_len = len(child_log.read_bytes().splitlines()[0])
    with monkeypatch.context() as mp:
        mp.setattr(agents_mod, "BORG1_LOG_BYTE_LIMIT", header_len + 32)
        truncated = inspect_session(
            env, cwd=world.parent_path, child_session_id=GRANDPARENT
        )
    assert truncated.fork_command.command == (
        f"cd {world.parent_path} && borg1 --fork {CHILD} --session-id {GRANDPARENT}"
    )
    assert any("bounded scan cap" in n and "--cut-seq" in n for n in truncated.notices)
    assert not any("could not be parsed" in n for n in truncated.notices)

    # Unparseable existing log omits --cut-seq and emits a parsing-failure notice.
    corrupt_log = sessions_dir / f"{GRANDPARENT}.jsonl"
    corrupt_log.write_text("not-valid-json\n")
    corrupt_env = {**world.env, "HOME": str(home), "BORG1_SESSION_ID": GRANDPARENT}
    corrupt = inspect_session(
        corrupt_env, cwd=world.parent_path, child_session_id=CHILD
    )
    assert corrupt.lineage_status == "unavailable"
    assert any("could not be parsed" in n and "--cut-seq" in n for n in corrupt.notices)


@pytest.mark.matrix("T-BRG-10")
def test_borg1_signal_acts_as_foreign_signal_and_ambiguous_message_route(
    repo_scenario, tmp_path
):
    from agent_fork.session import (
        _MESSAGING_NOT_APPLICABLE,
        _foreign_session_signals,
        _message_route,
    )

    assert _foreign_session_signals({"BORG1_SESSION_ID": PARENT}) is True
    route = _message_route(
        {"CLAUDECODE": "1", "BORG1_SESSION_ID": PARENT},
        _MESSAGING_NOT_APPLICABLE,
    )
    assert route.status == "ambiguous"
    assert route.agent is None
    assert route.command is None


# --- config ------------------------------------------------------------------


@pytest.mark.matrix("T-BRG-11")
def test_agents_borg1_extra_args_config_lifecycle(tmp_path):
    from agent_fork.config import (
        ConfigError,
        config_get,
        load_config,
        resolve_config,
        set_user_value,
    )

    cfg = tmp_path / "agent-fork_config.toml"
    cfg.write_text(
        '[fork]\nbranch_prefix = "fork/"\n\n'
        '[agents.borg1]\nextra_args = ["--model", "claude-opus"]\n'
    )
    loaded = load_config(cfg)
    assert loaded.borg1_extra_args == ("--model", "claude-opus")
    resolved = resolve_config(sources=[loaded])
    assert resolved.borg1_extra_args == ("--model", "claude-opus")
    assert (
        config_get(resolved, "agents.borg1.extra_args") == '["--model", "claude-opus"]'
    )

    with pytest.raises(ConfigError, match="cannot be set from the CLI"):
        set_user_value(cfg, "agents.borg1.extra_args", "--trust")

    # Setting an unrelated key preserves [agents.borg1].
    set_user_value(cfg, "branch_prefix", "exp/")
    reloaded = load_config(cfg)
    assert reloaded.branch_prefix == "exp/"
    assert reloaded.borg1_extra_args == ("--model", "claude-opus")

    # Unknown key under [agents.borg1] is rejected.
    bad = tmp_path / "bad.toml"
    bad.write_text("[agents.borg1]\nunknown = true\n")
    with pytest.raises(ConfigError, match=r"\[agents\.borg1\]"):
        load_config(bad)


# --- doctor bounded/escaped unselected ---------------------------------------


@pytest.mark.matrix("T-BRG-12")
def test_doctor_bounds_and_escapes_an_unselected_borg1(
    repo_scenario, tmp_path, monkeypatch
):
    import agent_fork.doctor as doctor

    world = repo_scenario()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "borg1"
    env = {**world.env, "PATH": f"{bin_dir}:{world.env['PATH']}"}
    monkeypatch.setattr(doctor, "DOCTOR_PROBE_TIMEOUT", 1)

    stub.write_text("#!/bin/sh\nsleep 5\n")
    stub.chmod(0o755)
    checks, _ = doctor.run_doctor(world.parent_path, env)
    row = next(check for check in checks if check.name == "borg1 CLI")
    assert row.ok is True
    assert "timed out" in row.detail and "(optional)" in row.detail

    stub.write_text("#!/bin/sh\nprintf 'borg1 \\033[31m1.0.5\\n'\n")
    checks, _ = doctor.run_doctor(world.parent_path, env)
    row = next(check for check in checks if check.name == "borg1 CLI")
    assert "\x1b" not in row.detail
