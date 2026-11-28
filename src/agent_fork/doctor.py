"""Aggregated environment and dependency diagnostics."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from agent_fork.agents import (
    AGENT_NAMES,
    CLAUDE_FORK_MIN,
    CODEX_ENV_MIN,
    assess_agent_signals,
    missing_recipe_flags,
    parse_version,
    read_help,
    recipe_flags,
)
from agent_fork.config import ConfigError, resolve_discovered_config, worktree_root
from agent_fork.git import PRODUCT_GIT_MIN
from agent_fork.include import SETUP_HOOK_RELATIVE_PATH, setup_hook_eligibility
from agent_fork.text import escape_terminal_text

# Muse and OpenCode are probed whenever installed, selected or not, so a
# hanging install must not hang doctor. Git, Claude, and Codex keep their
# unbounded probe unchanged.
DOCTOR_PROBE_TIMEOUT = 10


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    ok: bool
    detail: str


def _recipe_flag_check(env: Mapping[str, str], selected: str) -> DoctorCheck:
    """A4: report recipe flags the installed CLIs no longer document.

    This is where both preflight notices send the user, so it must actually
    answer the question they were warned about. An absent CLI or unreadable
    help is not evidence of drift and is reported as unverified, not failure.

    Only the selected agent's drift can fail the check. An unused CLI that
    happens to be installed must not fail an otherwise healthy diagnosis,
    matching how the version checks are made optional below.
    """
    name = "agent recipe flags"
    details: list[str] = []
    drifted = False
    for agent in AGENT_NAMES:
        binary = shutil.which(agent, path=env.get("PATH"))
        if binary is None:
            details.append(f"{agent}: not installed (skipped)")
            continue
        help_output = read_help(agent, binary, env)
        if help_output is None:
            details.append(f"{agent}: help unreadable (unverified)")
            continue
        absent = missing_recipe_flags(agent, help_output)
        if not absent:
            details.append(f"{agent}: {len(recipe_flags(agent))} documented")
            continue
        scope = "" if agent == selected else " (unselected)"
        drifted = drifted or agent == selected
        details.append(f"{agent}: undocumented {', '.join(absent)}{scope}")
    return DoctorCheck(name, not drifted, "; ".join(details))


def _version_check(
    name: str,
    executable: str | None,
    floor: tuple[int, int, int] | None,
    env: Mapping[str, str],
    *,
    bounded: bool = False,
) -> DoctorCheck:
    """`floor=None` means no version is required (Muse: 1.4.20 and OpenCode:
    2.2.7 are observed, not minimums)."""
    minimum = ".".join(map(str, floor)) if floor is not None else None
    if executable is None:
        return DoctorCheck(
            name, False, f"missing; requires >= {minimum}" if minimum else "missing"
        )
    if bounded:
        # Muse's and OpenCode's rows are probed on every run, even for Claude or
        # Codex users, so a broken install must not hang or crash their
        # diagnosis, nor print control sequences.
        try:
            completed = subprocess.run(
                [executable, "--version"],
                env=dict(env),
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL,
                timeout=DOCTOR_PROBE_TIMEOUT,
            )
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError) as error:
            return DoctorCheck(
                name, False, f"unreadable version: {escape_terminal_text(str(error))}"
            )
        output = escape_terminal_text((completed.stdout or completed.stderr).strip())
    else:
        completed = subprocess.run(
            [executable, "--version"], env=dict(env), capture_output=True, text=True
        )
        output = (completed.stdout or completed.stderr).strip()
    try:
        version = parse_version(output)
    except ValueError:
        return DoctorCheck(name, False, f"unreadable version: {output}")
    return DoctorCheck(
        name,
        completed.returncode == 0 and (floor is None or version >= floor),
        f"{'.'.join(map(str, version))} "
        + (f"(minimum {minimum})" if minimum else "(no minimum)"),
    )


def _setup_hook_check(
    cwd: Path, env: Mapping[str, str], policy: str | None, timeout: int
) -> DoctorCheck:
    """A12: report whether this repository's setup hook would actually run.

    Unlike every other row here, this one describes the repository's working
    tree rather than machine readiness, and it is allowed to fail: a hook that
    is present but ineligible under the default `tracked` policy will silently
    not run, which the owner chose to surface as a hard failure rather than a
    note. It stays `ok` under `any` (the hook is explicitly allowed to run),
    under `off` (it is not evaluated), and when no hook is present.

    Evaluated against `HEAD`, which the detail says explicitly: `fork` resolves
    its own anchor and on a detached HEAD the two can differ.
    """
    name = "repository setup hook"
    if policy is None:
        return DoctorCheck(
            name,
            True,
            "not evaluated: configuration could not be resolved (see config validity)",
        )
    if policy == "off":
        return DoctorCheck(name, True, "disabled by config (setup_hook_policy = off)")
    try:
        root = worktree_root(cwd, env)
    except ConfigError:
        return DoctorCheck(name, True, f"not evaluated: {cwd} is not a worktree")
    eligibility, reason = setup_hook_eligibility(
        root, "HEAD", reference_label="HEAD", env=env
    )
    if eligibility == "absent":
        return DoctorCheck(name, True, f"none in {root}")
    if eligibility == "eligible":
        return DoctorCheck(
            name,
            True,
            f"{SETUP_HOOK_RELATIVE_PATH} present, eligible at HEAD, "
            f"policy={policy}, timeout={timeout}s",
        )
    if eligibility == "unchecked":
        # `reason` here names a read failure ("HEAD could not be read"), not a
        # provenance verdict — composing it straight after the path the way
        # the other reasons do ("present but ...") reads as though the hook
        # was checked and rejected, when the check itself could not run
        # (CodeRabbit, PR #65).
        detail = (
            f"{SETUP_HOOK_RELATIVE_PATH} present, but provenance could not be "
            f"checked: {reason}"
        )
        if policy == "any":
            return DoctorCheck(
                name,
                True,
                f"{detail} (allowed to run under policy=any, timeout={timeout}s)",
            )
        return DoctorCheck(
            name,
            False,
            f"{detail} (blocked under policy=tracked; "
            "override --setup-hook-policy any)",
        )
    if policy == "any":
        return DoctorCheck(
            name,
            True,
            f"{SETUP_HOOK_RELATIVE_PATH} {reason} (allowed to run under "
            f"policy=any, timeout={timeout}s)",
        )
    return DoctorCheck(
        name,
        False,
        f"{SETUP_HOOK_RELATIVE_PATH} {reason} (blocked under policy=tracked; "
        "override --setup-hook-policy any)",
    )


def run_doctor(
    cwd: Path,
    env: Mapping[str, str],
    *,
    agent_mode: str | None = None,
    output: str | None = None,
) -> tuple[tuple[DoctorCheck, ...], str]:
    """Return the diagnostic checks plus the resolved `output` format.

    `agent_mode` and `output` are passed through as resolution flags, not
    just applied after the fact — an explicit `--require-agent`/`--no-agent`
    or `-o/--output` must be able to override an invalid lower-precedence
    `AGENT_FORK_AGENT_MODE`/`AGENT_FORK_OUTPUT`, the same as every other
    consumer. `output` falls back to `"text"` when configuration itself
    fails to resolve — the "config validity" check below already reports
    that failure; rendering the report still needs a format to render it in.
    """
    flags = {
        key: value
        for key, value in {"agent_mode": agent_mode, "output": output}.items()
        if value is not None
    }
    git = _version_check(
        "git PRODUCT_GIT_MIN",
        shutil.which("git", path=env.get("PATH")),
        PRODUCT_GIT_MIN,
        env,
    )
    claude = _version_check(
        "Claude CLI",
        shutil.which("claude", path=env.get("PATH")),
        CLAUDE_FORK_MIN,
        env,
    )
    codex = _version_check(
        "Codex CLI",
        shutil.which("codex", path=env.get("PATH")),
        CODEX_ENV_MIN,
        env,
    )
    muse = _version_check(
        "Muse CLI", shutil.which("muse", path=env.get("PATH")), None, env, bounded=True
    )
    opencode = _version_check(
        "OpenCode CLI",
        shutil.which("opencode", path=env.get("PATH")),
        None,
        env,
        bounded=True,
    )
    borg1 = _version_check(
        "borg1 CLI",
        shutil.which("borg1", path=env.get("PATH")),
        None,
        env,
        bounded=True,
    )
    hook_policy: str | None = None
    hook_timeout = 0
    try:
        resolved = resolve_discovered_config(cwd, env, flags=flags)
        selected_mode = agent_mode or resolved.agent_mode
        hook_policy = resolved.setup_hook_policy
        hook_timeout = resolved.setup_hook_timeout
        resolved_output = resolved.output
        config = DoctorCheck(
            "config validity", True, f"valid ({resolved.config_path or 'defaults'})"
        )
    except ConfigError as error:
        selected_mode = agent_mode or "auto"
        # An explicit -o/--output must still win even when a *different* key
        # is the one that failed to resolve; absent that, prefer a *valid*
        # AGENT_FORK_OUTPUT over the bare "text" default, so a JSON consumer
        # still gets a JSON report precisely when the config is broken —
        # the case it most needs to machine-read.
        env_output = env.get("AGENT_FORK_OUTPUT")
        resolved_output = output or (
            env_output if env_output in ("text", "json") else "text"
        )
        config = DoctorCheck("config validity", False, str(error))
    setup_hook = _setup_hook_check(cwd, env, hook_policy, hook_timeout)
    assessment = assess_agent_signals(env)
    if selected_mode == "git-only":
        selected = "git-only"
        signals_ok = True
    elif assessment.status == "incomplete":
        selected = "claude"
        signals_ok = False
    elif assessment.status == "ambiguous":
        selected = "ambiguous"
        signals_ok = False
    elif assessment.status == "absent":
        selected = "git-only"
        signals_ok = selected_mode == "auto"
    else:
        assert assessment.context is not None
        selected = assessment.context.agent
        signals_ok = True
    recipes = _recipe_flag_check(env, selected)
    present = ", ".join(assessment.present)
    missing = ", ".join(assessment.missing)
    signals = DoctorCheck(
        "environment signals",
        signals_ok,
        f"status={assessment.status}, present=[{present}], missing=[{missing}], "
        f"mode={selected_mode}, selected={selected}",
    )

    def optional(check: DoctorCheck) -> DoctorCheck:
        return DoctorCheck(check.name, True, f"{check.detail} (optional)")

    # Only the selected agent's CLI is required; under ambiguity none is
    # selected, so every agent's row keeps its real result.
    if selected_mode == "git-only" or assessment.status == "absent":
        claude, codex = optional(claude), optional(codex)
        muse, opencode, borg1 = optional(muse), optional(opencode), optional(borg1)
    elif assessment.status != "ambiguous":
        claude = claude if selected == "claude" else optional(claude)
        codex = codex if selected == "codex" else optional(codex)
        muse = muse if selected == "muse" else optional(muse)
        opencode = opencode if selected == "opencode" else optional(opencode)
        borg1 = borg1 if selected == "borg1" else optional(borg1)
    else:
        # Under ambiguity no agent is selected; an agent with no signal at all
        # is not one of the candidates, so its CLI is not required.
        if "MUSE_SESSION_ID" not in assessment.present:
            muse = optional(muse)
        if "OPENCODE_SESSION_ID" not in assessment.present:
            opencode = optional(opencode)
        if "BORG1_SESSION_ID" not in assessment.present:
            borg1 = optional(borg1)
    state = Path(
        env.get(
            "XDG_STATE_HOME",
            Path(env.get("HOME", "~")).expanduser() / ".local/state",
        )
    )
    data = Path(
        env.get(
            "XDG_DATA_HOME",
            Path(env.get("HOME", "~")).expanduser() / ".local/share",
        )
    )
    paths_ok = True
    details: list[str] = []
    for label, path in (("state", state), ("data", data)):
        try:
            path.mkdir(parents=True, exist_ok=True)
            ok = os.access(path, os.W_OK)
        except OSError:
            ok = False
        paths_ok &= ok
        details.append(f"{label}={path} ({'writable' if ok else 'not writable'})")
    xdg = DoctorCheck("XDG paths", paths_ok, ", ".join(details))
    return (
        git,
        claude,
        codex,
        muse,
        opencode,
        borg1,
        recipes,
        signals,
        config,
        xdg,
        setup_hook,
    ), resolved_output
