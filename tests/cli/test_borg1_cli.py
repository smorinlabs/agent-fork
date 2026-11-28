"""P11 — borg1 CLI, session, config, completion, and doctor tests (tier C).

Matrix: docs/testing/TEST-MATRIX.md §G-BRG.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

PARENT = "01960000-0000-7000-8000-111111111111"
CHILD = "01960000-0000-7000-8000-222222222222"

BORG1_HELP = """\
Options:
  -c, --continue           Continue
  -r, --resume [<RESUME>]  Resume
      --fork [<FORK>]      Fork
      --back-turns <N>     Back turns
      --cut-seq <SEQ>      Cut seq
      --session-id <ID>    Session id
  -n, --name <NAME>        Name
"""


def _write_log(
    path: Path,
    session_id: str,
    entries: Sequence[Mapping[str, object]],
    repo: Path,
    *,
    parent_session_id: str | None = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    header: dict[str, object] = {
        "type": "header",
        "format_version": 3,
        "session_id": session_id,
        "created_ms": 1,
        "repo_root": str(repo),
        "cwd": str(repo),
    }
    if parent_session_id is not None:
        header["parent_session_id"] = parent_session_id
        header["forked_from_seq"] = 3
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


def _install_fake_borg1(tmp_path: Path, *, record_file: Path | None = None) -> Path:
    bin_dir = tmp_path / "borg1-bin"
    bin_dir.mkdir(exist_ok=True)
    exe = bin_dir / "borg1"
    recorder = ""
    if record_file is not None:
        rec = json.dumps(str(record_file))
        recorder = (
            f'printf "%s\\n" "$PWD" > {rec}\n'
            f'for a in "$@"; do printf "%s\\n" "$a" >> {rec}; done\n'
        )
    exe.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  --version) printf 'borg1 1.0.5\\n'; exit 0 ;;\n"
        f"  --help) cat <<'__H__'\n{BORG1_HELP}\n__H__\nexit 0 ;;\n"
        "esac\n"
        f"{recorder}"
        "exit 0\n"
    )
    exe.chmod(0o755)
    return exe


def _borg1_cli_env(
    world, tmp_path: Path, *, record_file: Path | None = None, **extra: str
):
    exe = _install_fake_borg1(tmp_path, record_file=record_file)
    home = tmp_path / "home"
    return {
        **world.env,
        "HOME": str(home),
        "PATH": f"{exe.parent}{os.pathsep}{world.env['PATH']}",
        **extra,
    }, home


@pytest.mark.matrix("T-BRG-15")
def test_borg1_dry_run_and_back_turns_cli_guards(repo_scenario, tmp_path):
    from conftest import run_cli

    world = repo_scenario()
    env, home = _borg1_cli_env(world, tmp_path)
    log = home / ".borg1" / "sessions" / f"{PARENT}.jsonl"
    _write_log(
        log,
        PARENT,
        _turn("t1", "a1") + _turn("t2", "a2"),
        world.parent_path,
    )

    dry = run_cli(
        [
            "fork",
            "try-b",
            "--agent",
            "borg1",
            "--parent-session",
            PARENT,
            "--back-turns",
            "1",
            "--dry-run",
            "--json",
        ],
        env,
        world.parent_path,
    )
    assert dry.returncode == 0, dry.stderr
    doc = json.loads(dry.stdout)
    assert doc["dry_run"] is True
    assert doc["mutation_performed"] is False
    assert f"borg1 --fork {PARENT} --session-id " in doc["command"]
    assert " --cut-seq 3 -n try-b" in doc["command"]

    # Negative --back-turns is a usage error (exit 2).
    neg = run_cli(
        [
            "fork",
            "x",
            "--agent",
            "borg1",
            "--parent-session",
            PARENT,
            "--back-turns",
            "-1",
        ],
        env,
        world.parent_path,
    )
    assert neg.returncode == 2

    # --back-turns with --no-agent or non-borg1 agent refuses (exit 2).
    no_agent = run_cli(
        ["fork", "x", "--no-agent", "--back-turns", "1"], env, world.parent_path
    )
    assert no_agent.returncode == 2
    other_agent = run_cli(
        [
            "fork",
            "x",
            "--agent",
            "claude",
            "--parent-session",
            PARENT,
            "--back-turns",
            "1",
        ],
        env,
        world.parent_path,
    )
    assert other_agent.returncode == 2


@pytest.mark.matrix("T-BRG-16")
def test_borg1_session_and_session_validate_cli(repo_scenario, tmp_path):
    from conftest import run_cli

    world = repo_scenario()
    env, home = _borg1_cli_env(world, tmp_path)
    sessions = home / ".borg1" / "sessions"
    _write_log(
        sessions / f"{PARENT}.jsonl",
        PARENT,
        _turn("t1", "a1") + [{"type": "session_renamed", "name": "root-work"}],
        world.parent_path,
    )
    child_log = sessions / f"{CHILD}.jsonl"
    _write_log(
        child_log,
        CHILD,
        _turn("t1", "a1") + [{"type": "session_renamed", "name": "child-work"}],
        world.parent_path,
        parent_session_id=PARENT,
    )
    live_env = {
        **env,
        "BORG1_SESSION_ID": CHILD,
        "BORG1_SESSION_FILE": str(child_log),
    }

    inspected = run_cli(["session", "--json"], live_env, world.parent_path)
    assert inspected.returncode == 0, inspected.stderr
    doc = json.loads(inspected.stdout)
    assert doc["agent"] == "borg1"
    assert doc["current_session"]["id"] == CHILD
    assert doc["current_session"]["name"] == "child-work"
    assert doc["parent_session"]["id"] == PARENT
    assert doc["parent_session"]["name"] == "root-work"
    assert doc["lineage"] == {"has_parent_evidence": True, "status": "resolved"}
    assert doc["transcript"] == {"path": str(child_log.resolve()), "exists": True}
    assert doc["message_route"]["channel"] == "borg1-session"
    assert doc["message_route"]["status"] == "address_only"
    assert f"borg1 --fork {CHILD} --session-id " in doc["fork_command"]["command"]
    assert (
        doc["resume_command"]["command"]
        == f"cd {world.parent_path} && borg1 --resume {CHILD}"
    )

    human = run_cli(["session"], live_env, world.parent_path)
    assert human.returncode == 0
    assert b"agent: borg1" in human.stdout

    ok = run_cli(
        [
            "session",
            "validate",
            "--agent",
            "borg1",
            "--has-parent",
            "--parent-session-id",
            PARENT,
            "--json",
        ],
        live_env,
        world.parent_path,
    )
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["valid"] is True

    wrong = run_cli(
        ["session", "validate", "--agent", "claude", "--json"],
        live_env,
        world.parent_path,
    )
    assert wrong.returncode == 3


@pytest.mark.matrix("T-BRG-17")
def test_config_view_and_completions_include_borg1(repo_scenario, tmp_path):
    from conftest import run_cli

    world = repo_scenario()
    cfg = tmp_path / "cfg.toml"
    cfg.write_text('[agents.borg1]\nextra_args = ["--trust"]\n')
    view = run_cli(
        ["--config", str(cfg), "config", "view", "--json"],
        world.env,
        world.parent_path,
    )
    assert view.returncode == 0, view.stderr
    assert json.loads(view.stdout)["agents"]["borg1"] == {"extra_args": ["--trust"]}

    for shell in ("bash", "zsh", "fish"):
        comp = run_cli(["completion", shell], world.env, world.parent_path)
        assert comp.returncode == 0, comp.stderr
        assert b"borg1" in comp.stdout
        if shell == "fish":
            assert b"-l 'back-turns'" in comp.stdout
        else:
            assert b"--back-turns" in comp.stdout


@pytest.mark.matrix("T-BRG-18")
def test_doctor_reports_borg1_cli_signals_and_recipe_flags(repo_scenario, tmp_path):
    from conftest import run_cli

    world = repo_scenario()
    env, _home = _borg1_cli_env(world, tmp_path, BORG1_SESSION_ID=PARENT)

    selected = run_cli(["doctor"], env, world.parent_path)
    assert selected.returncode == 0, selected.stdout + selected.stderr
    text = selected.stdout.decode()
    assert "ok borg1 CLI: 1.0.5 (no minimum)" in text
    assert "borg1: 5 documented" in text
    assert "selected=borg1" in text

    # Unselected (no signal): borg1 CLI stays optional.
    unselected = run_cli(["doctor"], {**env, "BORG1_SESSION_ID": ""}, world.parent_path)
    assert unselected.returncode == 0
    assert b"borg1 CLI: 1.0.5 (no minimum) (optional)" in unselected.stdout

    # Selected and missing: doctor fails on borg1 CLI.
    missing_env = {**world.env, "BORG1_SESSION_ID": PARENT}
    missing = run_cli(["doctor"], missing_env, world.parent_path)
    assert missing.returncode != 0
    assert b"FAIL borg1 CLI: missing" in missing.stdout


@pytest.mark.matrix("T-BRG-19")
def test_printed_borg1_paste_command_runs_under_bash_and_zsh(repo_scenario, tmp_path):
    from conftest import run_cli

    world = repo_scenario()
    recorded = tmp_path / "argv.txt"
    env, home = _borg1_cli_env(world, tmp_path, record_file=recorded)
    log = home / ".borg1" / "sessions" / f"{PARENT}.jsonl"
    _write_log(
        log,
        PARENT,
        _turn("t1", "a1") + _turn("t2", "a2"),
        world.parent_path,
    )
    cfg = tmp_path / "cfg.toml"
    cfg.write_text('[agents.borg1]\nextra_args = ["--model", "claude-sonnet"]\n')

    dest = tmp_path / "wt with space"
    completed = run_cli(
        [
            "--config",
            str(cfg),
            "fork",
            "shell-test",
            "--worktree-dir",
            str(dest),
            "--back-turns",
            "1",
            "--json",
        ],
        {**env, "BORG1_SESSION_ID": PARENT, "BORG1_SESSION_FILE": str(log)},
        world.parent_path,
    )
    assert completed.returncode == 0, completed.stderr
    command = json.loads(completed.stdout)["command"]

    for shell_name in ("bash", "zsh"):
        shell = shutil.which(shell_name)
        if shell is None:
            continue
        recorded.unlink(missing_ok=True)
        ran = subprocess.run(
            [shell, "-c", command],
            env=env,
            capture_output=True,
            text=True,
        )
        assert ran.returncode == 0, ran.stderr
        lines = recorded.read_text().splitlines()
        assert lines[0] == str(dest.resolve())
        assert lines[1:3] == ["--fork", PARENT]
        assert lines[3] == "--session-id"
        assert lines[5:] == [
            "--cut-seq",
            "3",
            "-n",
            "shell-test",
            "--model",
            "claude-sonnet",
        ]


@pytest.mark.matrix("T-BRG-20")
def test_borg1_ephemeral_session_reports_unavailable_and_refuses_fork(
    repo_scenario, tmp_path
):
    from conftest import run_cli

    world = repo_scenario()
    env, home = _borg1_cli_env(world, tmp_path, BORG1_SESSION_ID=PARENT)

    inspected = run_cli(["session", "--json"], env, world.parent_path)
    assert inspected.returncode == 0, inspected.stderr
    doc = json.loads(inspected.stdout)
    assert doc["agent"] == "borg1"
    expected_path = (home / ".borg1" / "sessions" / f"{PARENT}.jsonl").resolve()
    assert doc["transcript"] == {"path": str(expected_path), "exists": False}
    assert doc["lineage"] == {"has_parent_evidence": False, "status": "unavailable"}

    forked = run_cli(["fork", "eph", "--json"], env, world.parent_path)
    assert forked.returncode == 3
    err = json.loads(forked.stderr)
    assert err["error"]["code"] == "session_not_found"
