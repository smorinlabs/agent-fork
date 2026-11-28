"""agent-fork command-line boundary."""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import signal
import subprocess
import sys
import traceback
from importlib.metadata import version
from pathlib import Path
from typing import cast

from agent_fork.config import (
    XDG_RELATIVE_PATH,
    ConfigError,
    resolve_discovered_config,
    set_user_value,
)
from agent_fork.xdg import xdg_path


def _user_config_path(environment: dict[str, str]) -> Path:
    return xdg_path(environment, "XDG_CONFIG_HOME", ".config", *XDG_RELATIVE_PATH.parts)


def _machine_error_output(args, environment: dict[str, str]) -> bool:
    """Decide human vs. machine rendering for an error raised by `main()`.

    An explicit `-o`/`--json` flag decides outright, full stop — including
    when it says "text" and `AGENT_FORK_OUTPUT` says "json". Only when no
    explicit flag was given at all does a valid `AGENT_FORK_OUTPUT` act as a
    fallback signal, covering the case where resolution failed on a
    *different* key before the per-command output mutations above ever ran
    (F16). Consulting the environment unconditionally would let it override
    an explicit flag it has no precedence to override.
    """
    explicit_json = bool(getattr(args, "json", False))
    explicit_output = getattr(args, "output", None)
    if explicit_json or explicit_output is not None:
        return explicit_json or explicit_output == "json"
    return environment.get("AGENT_FORK_OUTPUT") == "json"


# Subcommands for agent-fork's own use, kept out of help and completion.
HIDDEN_COMMANDS = frozenset({"muse-fork"})


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-fork",
        allow_abbrev=False,
        description=(
            "Create a verified Git branch and worktree, with adaptive coding-agent "
            "session integration."
        ),
        epilog=(
            "Exit codes:\n"
            "  0 success\n"
            "  1 runtime or verification failure\n"
            "  2 usage error or required prompt disabled\n"
            "  3 agent/session/target not found\n"
            "  5 conflict or precondition refusal\n"
            "  130/143 interrupted by SIGINT/SIGTERM"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"agent-fork {version('agent-fork')}",
    )
    parser.add_argument(
        "-v", "--verbose", action="count", default=0, help="Increase diagnostics"
    )
    parser.add_argument(
        "-q", "--quiet", action="store_true", help="Suppress optional diagnostics"
    )
    parser.add_argument("--config", type=Path, help="Use exactly this TOML config")
    parser.add_argument(
        "--debug", action="store_true", help="Include debugging diagnostics"
    )
    commands = parser.add_subparsers(dest="command")

    def output_options(action, *, default: str | None = "text", suppress: bool = False):
        """Declare the shared ``-o/--output`` and ``--json`` pair.

        ``suppress`` gives both arguments ``argparse.SUPPRESS`` so a subcommand
        leaves the attribute absent unless the flag is passed, letting the
        parent parser's value stand. Only ``session validate`` and the
        ``claude-parent`` actions need that.
        """
        action.add_argument(
            "-o",
            "--output",
            choices=("text", "json"),
            default=argparse.SUPPRESS if suppress else default,
            help="Select result format",
        )
        action.add_argument(
            "--json",
            action="store_true",
            default=argparse.SUPPRESS if suppress else False,
            help="Alias for --output json",
        )

    def parent_output(action):
        output_options(action, suppress=True)

    fork = commands.add_parser(
        "fork",
        allow_abbrev=False,
        help="Create a verified branch and worktree",
        description="Create a verified branch and worktree carrying the current state.",
    )
    fork.add_argument(
        "name",
        nargs="?",
        metavar="NAME",
        help="Fork identity; derived from the current branch when omitted",
    )
    fork.add_argument(
        "--agent",
        metavar="{claude,codex,muse,opencode,borg1}",
        help=(
            "Host agent (claude, codex, muse, opencode, or borg1); "
            "detected when omitted"
        ),
    )
    fork.add_argument(
        "--parent-session",
        metavar="ID_OR_NAME",
        help=(
            "Parent session/thread ID (Claude, Codex, Muse, or borg1 UUID, "
            "OpenCode ses_ ID) or renamed Codex session name; detected when omitted"
        ),
    )
    fork.add_argument(
        "--back-turns",
        type=int,
        default=None,
        metavar="N",
        help="Exclude the last N completed turns from the forked session (borg1 only)",
    )
    agent_mode = fork.add_mutually_exclusive_group()
    agent_mode.add_argument(
        "--require-agent",
        action="store_true",
        help="Require an unambiguous supported agent session",
    )
    agent_mode.add_argument(
        "--no-agent",
        action="store_true",
        help="Create only the Git branch and worktree",
    )
    fork.add_argument(
        "--codex-session-name-resolution",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Resolve renamed Codex sessions through the local app-server "
            "(default: enabled; UUIDs bypass it)"
        ),
    )
    fork.add_argument("--branch", metavar="BRANCH", help="Explicit fork branch name")
    fork.add_argument(
        "--worktree-dir",
        type=Path,
        metavar="PATH",
        help="Use this exact worktree destination",
    )
    fork.add_argument(
        "--worktree-base-dir",
        type=Path,
        metavar="DIRECTORY",
        help="Replace only the derived worktree parent directory",
    )
    fork.add_argument(
        "--worktree-name",
        metavar="COMPONENT",
        help="Replace only the derived worktree directory name",
    )
    fork.add_argument(
        "--with-state",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Carry staged, unstaged, and untracked state (default: enabled)",
    )
    fork.add_argument(
        "--with-ignored",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Also carry ignored files (default: disabled)",
    )
    fork.add_argument(
        "--with-submodules",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Carry submodule working-tree state identically (default: enabled)",
    )
    fork.add_argument(
        "--verify",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Verify the completed fork (default: enabled)",
    )
    fork.add_argument(
        "--strict",
        action="store_true",
        help="Refuse and roll back a fork that skips any carried entry",
    )
    fork.add_argument(
        "--setup-hook-policy",
        choices=("tracked", "any", "off"),
        default=None,
        help=(
            "Repository setup-hook policy: tracked runs it only when it is "
            "committed at the fork anchor and unchanged on disk, any runs it "
            "regardless, off never runs it (default: tracked)"
        ),
    )
    fork.add_argument(
        "--setup-hook-timeout",
        type=int,
        metavar="SECONDS",
        default=None,
        help=(
            "Seconds the repository setup hook may run before its process "
            "group is terminated (default: 300)"
        ),
    )
    fork.add_argument(
        "--force", action="store_true", help="Override only the Git-version floor"
    )
    fork.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview every planned local mutation without changing anything",
    )
    fork.add_argument(
        "--copy",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Copy the paste command to the clipboard",
    )
    output_options(fork, default=None)
    session = commands.add_parser(
        "session",
        allow_abbrev=False,
        help="Inspect or validate the current agent session",
        description=(
            "Report agent-neutral current-session evidence, locate its transcript "
            "file, and construct its native fork command and resume (rehydrate) "
            "command without executing either."
        ),
        epilog=(
            "Examples:\n"
            "  agent-fork session          # human inspection, transcript, commands\n"
            "  agent-fork session --json   # exact commands in fork_command.command "
            "and resume_command.command; transcript file in transcript.path; "
            "messaging name in messaging.name\n\n"
            "Command availability means constructible, not preflighted.\n"
            "A transcript path is reported even when the file is not yet on disk; "
            "transcript.exists says which.\n"
            "messaging.name is the name other Claude Code sessions can message this "
            "one by; it exists only while the session runs and can change.\n"
            "message_route says how to message this session from Claude Code, "
            "Codex, Muse, OpenCode, or borg1: an exact message_route.command "
            "(message as its final argument or on stdin, per "
            "message_route.message_via), or an address only."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    output_options(session, default=None)
    session_actions = session.add_subparsers(dest="session_action")
    session_validate = session_actions.add_parser(
        "validate", allow_abbrev=False, help="Assert detected session facts"
    )
    session_validate.add_argument(
        "--agent", choices=("claude", "codex", "muse", "opencode", "borg1")
    )
    session_validate.add_argument("--session-id", metavar="ID")
    session_validate.add_argument("--parent-session-id", metavar="ID")
    parent_assertion = session_validate.add_mutually_exclusive_group()
    parent_assertion.add_argument("--has-parent", action="store_true")
    parent_assertion.add_argument("--no-parent", action="store_true")
    output_options(session_validate, suppress=True)
    claude_parent = session_actions.add_parser(
        "claude-parent", allow_abbrev=False, help="Manage Claude parent evidence"
    )
    parent_actions = claude_parent.add_subparsers(
        dest="claude_parent_action", required=True
    )

    parent_list = parent_actions.add_parser("list", allow_abbrev=False)
    parent_list.add_argument(
        "--source", choices=("planned", "inferred", "all"), default="all"
    )
    parent_output(parent_list)
    parent_show = parent_actions.add_parser("show", allow_abbrev=False)
    parent_show.add_argument("--session-id", required=True, metavar="ID")
    parent_show.add_argument("--source", choices=("planned", "inferred"))
    parent_output(parent_show)
    parent_infer = parent_actions.add_parser("infer", allow_abbrev=False)
    target = parent_infer.add_mutually_exclusive_group(required=True)
    target.add_argument("--current", action="store_true")
    target.add_argument("--session-id", metavar="ID")
    target.add_argument("--all", action="store_true")
    parent_infer.add_argument("--record", action="store_true")
    parent_infer.add_argument("--record-all", action="store_true")
    parent_output(parent_infer)
    parent_delete = parent_actions.add_parser("delete", allow_abbrev=False)
    parent_delete.add_argument("--session-id", required=True, metavar="ID")
    parent_delete.add_argument("--source", choices=("planned", "inferred"))
    parent_delete.add_argument("--yes", action="store_true")
    parent_delete.add_argument("--no-input", action="store_true")
    parent_output(parent_delete)
    listing = commands.add_parser(
        "list",
        allow_abbrev=False,
        help="List forks created by agent-fork",
        description="List registered forks in deterministic creation order.",
    )
    output_options(listing, default=None)
    pruning = commands.add_parser(
        "prune",
        allow_abbrev=False,
        help="Remove registry records that are gone or cannot identify their fork",
        description=(
            "Clear registry records whose worktree no longer exists, and "
            "records written before agent-fork recorded which repository a "
            "fork belongs to, which can no longer identify one. Only the "
            "registry is changed; no worktree or branch is touched."
        ),
    )
    pruning.add_argument(
        "--dry-run", action="store_true", help="Show what would be removed"
    )
    pruning.add_argument(
        "--yes", action="store_true", help="Confirm removal non-interactively"
    )
    output_options(pruning, default=None)
    cleanup = commands.add_parser(
        "cleanup",
        allow_abbrev=False,
        help="Remove a registered fork",
        description="Remove a fork worktree and, by default, its branch.",
        epilog="Safety: Never remove the invoking working directory.",
    )
    cleanup.add_argument(
        "target", metavar="TARGET", help="Fork name, branch, or worktree path"
    )
    cleanup.add_argument(
        "--force",
        action="store_true",
        help="Allow unregistered targets and override dirty/unpushed guards",
    )
    cleanup.add_argument(
        "--allow-dirty",
        action="store_true",
        help="Override only the guard against uncommitted changes",
    )
    cleanup.add_argument(
        "--allow-unpushed",
        action="store_true",
        help="Override only the guard against unpushed commits",
    )
    cleanup.add_argument(
        "--keep-branch", action="store_true", help="Remove only the worktree"
    )
    cleanup.add_argument(
        "--yes", action="store_true", help="Confirm removal non-interactively"
    )
    cleanup.add_argument(
        "--no-input", action="store_true", help="Never prompt for confirmation"
    )
    cleanup.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect safety and print the removal plan without changing anything",
    )
    output_options(cleanup, default=None)
    doctor = commands.add_parser(
        "doctor",
        allow_abbrev=False,
        help="Diagnose Git, agent, config, and XDG readiness",
    )
    output_options(doctor, default=None)
    doctor_mode = doctor.add_mutually_exclusive_group()
    doctor_mode.add_argument("--require-agent", action="store_true")
    doctor_mode.add_argument("--no-agent", action="store_true")
    completion = commands.add_parser(
        "completion", allow_abbrev=False, help="Generate shell completion"
    )
    completion.add_argument(
        "shell", choices=("bash", "zsh", "fish"), help="Shell syntax to generate"
    )
    help_command = commands.add_parser(
        "help", allow_abbrev=False, help="Show help for a command"
    )
    help_command.add_argument("topic", nargs="?", help="Command to explain")
    config = commands.add_parser(
        "config", allow_abbrev=False, help="Inspect or update configuration"
    )
    actions = config.add_subparsers(dest="config_action", required=True)
    viewer = actions.add_parser(
        "view", allow_abbrev=False, help="Show effective configuration"
    )
    output_options(viewer, default=None)
    getter = actions.add_parser(
        "get", allow_abbrev=False, help="Get one effective configuration value"
    )
    getter.add_argument("key", help="Configuration key")
    setter = actions.add_parser(
        "set", allow_abbrev=False, help="Set a user configuration value"
    )
    setter.add_argument("key", help="Configuration key")
    setter.add_argument("value", help="New value")
    actions.add_parser(
        "validate", allow_abbrev=False, help="Validate effective configuration"
    )
    # Run by Muse's paste command, not by people: forks the parent over MSP and
    # prints only the new session ID. Added without `help=`, so it gets no line
    # in the command list, and left out of the usage metavar below.
    muse_fork = commands.add_parser("muse-fork", allow_abbrev=False)
    muse_fork.add_argument("parent_session_id", metavar="PARENT_SESSION_UUID")
    commands.metavar = (
        "{"
        + ",".join(name for name in commands.choices if name not in HIDDEN_COMMANDS)
        + "}"
    )
    return parser


def _path_for_name(info, config, name, branch, environment, args=None, cwd=None):
    from agent_fork.location import compose_worktree_destination, derive_worktree_path

    root = info.worktree_root or info.common_dir
    data = xdg_path(environment, "XDG_DATA_HOME", ".local/share")
    derived = derive_worktree_path(
        root,
        branch,
        name,
        config.worktree_location,
        xdg_data_home=data,
        parent_path=info.parent_path,
        parent_is_linked=info.linked_worktree,
        bare_at_root=info.bare,
        location_explicit=config.worktree_location_explicit,
    )
    if args is None or args.worktree_dir is not None:
        return derived
    return compose_worktree_destination(
        derived,
        invocation_cwd=cwd or Path.cwd(),
        base_dir=args.worktree_base_dir,
        worktree_name=args.worktree_name,
    )


def _setup_hook_plan(parent_path, anchor, config, environment) -> dict[str, object]:
    """Predict the setup-hook step for `--dry-run`, without mutating anything.

    Evaluated parent-side against the resolved anchor, because `materialize()`
    has not run yet. `prediction: true` says so in the document rather than
    implying certainty about the child that does not exist yet.
    """
    from agent_fork.include import SETUP_HOOK_RELATIVE_PATH, setup_hook_eligibility

    hook = parent_path / SETUP_HOOK_RELATIVE_PATH
    try:
        hook.lstat()
        present = True
    except OSError:
        present = False
    if config.setup_hook_policy == "off":
        eligibility, reason, would_run = "unchecked", None, False
    elif not present:
        eligibility, reason, would_run = "absent", None, False
    else:
        eligibility, reason = setup_hook_eligibility(
            parent_path, anchor, env=environment
        )
        would_run = config.setup_hook_policy == "any" or eligibility == "eligible"
    return {
        "path": SETUP_HOOK_RELATIVE_PATH,
        "present": present,
        "policy": config.setup_hook_policy,
        "eligibility": eligibility,
        "would_run": would_run,
        "reason": reason,
        "timeout_seconds": config.setup_hook_timeout,
        "prediction": True,
    }


def _fork_cli(args, environment: dict[str, str]) -> int:
    from agent_fork.agents import (
        LaunchCommand,
        build_launch_command,
        build_opencode_dry_run_command,
        preflight_agent,
        preflight_git,
        resolve_agent_mode,
    )
    from agent_fork.config import resolve_discovered_config
    from agent_fork.git import run_git
    from agent_fork.materialize import submodule_loss_notices
    from agent_fork.naming import (
        derive_auto_name,
        naming_plan,
        sanitize_name,
        unique_auto_name,
    )
    from agent_fork.output import DryRunOutput, ForkOutput, copy_to_clipboard
    from agent_fork.pipeline import ForkRequest, fork
    from agent_fork.repository import (
        count_paths,
        current_branch,
        inspect_repository,
        resolve_anchor,
        validate_fork_guards,
    )

    cwd = Path.cwd()
    flags = {
        key: value
        for key, value in {
            "with_state": args.with_state,
            "with_ignored": args.with_ignored,
            "with_submodules": args.with_submodules,
            "verify": args.verify,
            "copy": args.copy,
            "output": "json" if args.json else args.output,
            "agent_mode": (
                "strict"
                if args.require_agent
                or args.agent is not None
                or args.parent_session is not None
                else "git-only"
                if args.no_agent
                else None
            ),
            "codex_session_name_resolution": args.codex_session_name_resolution,
            "setup_hook_policy": args.setup_hook_policy,
            "setup_hook_timeout": args.setup_hook_timeout,
        }.items()
        if value is not None
    }
    # Resolving the output mode and publishing it are one critical section, held
    # under a blocked mask. `main()`'s exception boundary otherwise sees only the
    # raw flags and renders a human error for a fork put into JSON mode by
    # `AGENT_FORK_OUTPUT`, breaking R7.8's one-JSON-object-on-stderr contract
    # exactly when it matters, on the interrupt path. Position alone cannot close
    # that: these are three statements and CPython runs signal handlers between
    # bytecodes, so an interrupt landing between the resolution and the
    # assignment unwinds with nothing published. Blocking exactly the pair
    # `rollback.run_with_rollback()` handles defers such a signal — it is not
    # dropped — to the `SIG_SETMASK` below, which restores whatever mask the
    # caller had rather than assuming it was empty. The section covers reading
    # local configuration files and two assignments; nothing in it waits.
    restore_mask = signal.pthread_sigmask(
        signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM}
    )
    try:
        config = resolve_discovered_config(
            cwd, environment, explicit_path=args.config, flags=flags
        )
        # Two publications, both inside the critical section. `args.output` is
        # A11's mechanism, read by every downstream `output_kind = args.output`
        # and by `_machine_error_output()`; `_resolved_machine` is A12's, read
        # by `main()`'s `_machine()` closure, which prefers it outright.
        args.output = "json" if args.json else (args.output or config.output)
        args._resolved_machine = args.output == "json"
    finally:
        # A `ConfigError` raised inside leaves `_resolved_machine` unpublished,
        # which is correct: no resolved mode exists yet, so the boundary's raw-
        # flag/environment fallback is all there is to go on.
        signal.pthread_sigmask(signal.SIG_SETMASK, restore_mask)
    context = resolve_agent_mode(
        config.agent_mode,
        environment,
        explicit_agent=args.agent,
        explicit_parent_session=args.parent_session,
    )
    info = inspect_repository(cwd, env=environment)
    parent_path = info.worktree_root or info.parent_path
    if parent_path != info.parent_path:
        info = inspect_repository(parent_path, env=environment)
    parent_branch = current_branch(parent_path, env=environment)
    anchor = resolve_anchor(info.parent_path, env=environment)
    auto = derive_auto_name(parent_branch, detached_sha=anchor)

    def candidate_resources(candidate: str):
        plan = naming_plan(candidate, branch_prefix=config.branch_prefix)
        branch = args.branch or plan.branch
        destination = (
            args.worktree_dir.expanduser().resolve()
            if args.worktree_dir is not None
            else _path_for_name(
                info, config, candidate, branch, environment, args=args, cwd=cwd
            )
        )
        return branch, destination

    def collision_state(candidate: str):
        branch, destination = candidate_resources(candidate)
        branch_exists = (
            run_git(
                parent_path,
                ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
                env=environment,
                check=False,
            ).returncode
            == 0
        )
        return branch_exists, destination.exists() or destination.is_symlink()

    if args.name is None:

        def collides(candidate: str) -> bool:
            branch_collision, path_collision = collision_state(candidate)
            if not (branch_collision or path_collision):
                return False
            next_name = f"{auto}-2" if candidate == auto else None
            if next_name is None:
                prefix = f"{auto}-"
                suffix = candidate.removeprefix(prefix)
                next_name = f"{auto}-{int(suffix) + 1}"
            branch, destination = candidate_resources(candidate)
            next_branch, next_destination = candidate_resources(next_name)
            from agent_fork.errors import PreconditionError

            if branch_collision and next_branch == branch:
                raise PreconditionError(
                    "conflict_branch_exists", f"branch already exists: {branch}"
                )
            if path_collision and next_destination == destination:
                raise PreconditionError(
                    "conflict_worktree_path",
                    f"worktree destination already exists: {destination}",
                )
            return True

        name = unique_auto_name(auto, collides)
    else:
        name = sanitize_name(args.name)
    identity = naming_plan(name, branch_prefix=config.branch_prefix)
    branch = args.branch or identity.branch
    # Runs for every branch, not only an explicit --branch: branch_prefix's
    # own composed-sample validation (branch_prefix_reason(), a "x"-suffixed
    # check at config-resolution time) is necessary but not sufficient — a
    # prefix and a real sanitized name can compose into an illegal ref at
    # their boundary even when both check out independently (A11 Gate-4
    # finding F7, e.g. a prefix ending "foo.loc" plus a name starting "k").
    valid = run_git(
        parent_path,
        ["check-ref-format", "--branch", branch],
        env=environment,
        check=False,
    )
    if valid.returncode != 0:
        from agent_fork.errors import PreconditionError

        raise PreconditionError("invalid_branch", f"invalid branch name: {branch}")
    destination = (
        args.worktree_dir.expanduser().resolve()
        if args.worktree_dir is not None
        else _path_for_name(info, config, name, branch, environment, args=args, cwd=cwd)
    )
    extra_args = (
        {
            "claude": config.claude_extra_args,
            "codex": config.codex_extra_args,
            "muse": config.muse_extra_args,
            "opencode": config.opencode_extra_args,
            "borg1": config.borg1_extra_args,
        }[context.agent]
        if context is not None
        else ()
    )
    if args.back_turns is not None and (context is None or context.agent != "borg1"):
        from agent_fork.config import ConfigError

        raise ConfigError("--back-turns is only supported for borg1 sessions")
    output_kind = args.output

    if args.dry_run:
        if context is not None:
            agent_check = preflight_agent(
                context,
                environment,
                codex_session_name_resolution=config.codex_session_name_resolution,
                start_service=False,
                back_turns=args.back_turns,
            )
            context = agent_check.context or context
            launch = (
                build_opencode_dry_run_command(
                    destination=destination, extra_args=extra_args
                )
                if context.agent == "opencode"
                else build_launch_command(
                    context,
                    worktree=destination,
                    name=name,
                    extra_args=extra_args,
                    cut_seq=agent_check.cut_seq,
                    back_turns=agent_check.back_turns,
                )
            )
        else:
            launch = LaunchCommand(f"cd {shlex.quote(str(destination))}", None, ())
        git_version = subprocess.run(
            ["git", "--version"], env=environment, capture_output=True, text=True
        ).stdout
        preflight_git(git_version, force=args.force, verify=config.verify)
        validate_fork_guards(
            parent_path,
            branch,
            destination,
            with_state=config.with_state,
            with_submodules=config.with_submodules,
            env=environment,
        )

        def count(arguments):
            return count_paths(parent_path, arguments, env=environment)

        unstaged_args = ["diff", "--name-only", "-z", "--no-renames"]
        staged_args = ["diff", "--cached", "--name-only", "-z", "--no-renames"]
        if config.with_submodules:
            # Mirrors collect_inventory's own flag (gate-6 round 2 finding
            # 4's second half): a local `submodule.<name>.ignore` value
            # hides a staged gitlink advance from this listing and the `-c`
            # pin cannot defeat it, only the explicit flag can. Without it
            # here, the preview undercounts exactly what the real fork
            # (materialize/collect_inventory, already carrying this flag)
            # correctly carries.
            unstaged_args.append("--ignore-submodules=none")
            staged_args.append("--ignore-submodules=none")
        else:
            unstaged_args.append("--ignore-submodules=dirty")
        dry = DryRunOutput(
            branch,
            destination,
            count(staged_args) if config.with_state else 0,
            count(unstaged_args) if config.with_state else 0,
            count(["ls-files", "--others", "--exclude-standard", "-z"])
            if config.with_state
            else 0,
            count(["ls-files", "--others", "--ignored", "--exclude-standard", "-z"])
            if config.with_state and config.with_ignored
            else 0,
            launch.command,
            (
                (agent_check.notices if context is not None else ())
                + (
                    submodule_loss_notices(parent_path, env=environment)
                    if config.with_state and not config.with_submodules
                    else ()
                )
            ),
            _setup_hook_plan(parent_path, anchor, config, environment),
        )
        print(dry.render(output_kind))
        return 0

    def announce(line: str) -> None:
        print(line, file=sys.stderr)

    result = fork(
        ForkRequest(
            parent=parent_path,
            destination=destination,
            name=name,
            branch=branch,
            agent=context,
            with_state=config.with_state,
            with_ignored=config.with_ignored,
            with_submodules=config.with_submodules,
            verify=config.verify,
            force=args.force,
            strict=args.strict,
            extra_args=extra_args,
            codex_session_name_resolution=config.codex_session_name_resolution,
            setup_hook_policy=config.setup_hook_policy,
            setup_hook_timeout=config.setup_hook_timeout,
            # Suppressed in machine mode: stderr is reserved there for exactly
            # one JSON error object, which plain progress text would break.
            progress=None if output_kind == "json" else announce,
            back_turns=args.back_turns,
        ),
        env=environment,
    )
    hook = result.setup_hook
    if output_kind != "json" and hook.status == "ran":
        # Axis C1: human mode always gets the one-line status through
        # `announce`, and the bounded tails as well when the hook failed, timed
        # out, or `--debug` asked for diagnostics. The tails arrive already
        # escaped and already bounded by `include.py`; re-cutting or re-escaping
        # them here would either lose content or double-escape it.
        if hook.timed_out or hook.exit_code != 0 or args.debug:
            for stream, tail in (
                ("stdout", hook.stdout_tail),
                ("stderr", hook.stderr_tail),
            ):
                if tail:
                    print(f"setup hook {stream}: {tail}", file=sys.stderr)
    notices = list(result.notices)
    if config.copy:
        notices.extend(copy_to_clipboard(result.launch.command))
    presented = ForkOutput(
        agent=result.agent.agent if result.agent is not None else None,
        parent_session_id=(
            result.agent.parent_session_id if result.agent is not None else None
        ),
        parent_session_name=result.parent_session_name,
        mode="agent" if context is not None else "git-only",
        name=name,
        branch=branch,
        worktree=result.creation.path,
        anchor_commit=result.creation.anchor,
        with_state=config.with_state,
        with_ignored=config.with_ignored,
        with_submodules=config.with_submodules,
        verification={"enabled": config.verify, "passed": config.verify},
        command=result.launch.command,
        notices=tuple(notices),
        setup_hook=result.setup_hook.document(),
        skipped=result.skipped,
    )
    print(presented.render(output_kind))
    for notice in notices:
        print(notice, file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    parser = _parser()
    args = parser.parse_args(argv)
    if (
        args.command == "fork"
        and args.worktree_dir is not None
        and (args.worktree_base_dir is not None or args.worktree_name is not None)
    ):
        parser.error(
            "--worktree-dir cannot be combined with --worktree-base-dir or "
            "--worktree-name"
        )
    if (
        args.command == "fork"
        and args.no_agent
        and (args.agent is not None or args.parent_session is not None)
    ):
        parser.error("--no-agent cannot be combined with --agent or --parent-session")
    if args.command == "fork" and args.back_turns is not None:
        if args.back_turns < 0:
            parser.error("--back-turns must be a non-negative integer")
        if args.no_agent:
            parser.error("--back-turns cannot be combined with --no-agent")
        if args.agent is not None and args.agent != "borg1":
            parser.error("--back-turns is only supported for --agent borg1")
    if (
        args.command == "session"
        and args.session_action == "validate"
        and args.no_parent
        and args.parent_session_id is not None
    ):
        parser.error("--no-parent cannot be combined with --parent-session-id")
    if (
        args.command == "session"
        and args.session_action == "claude-parent"
        and args.claude_parent_action == "infer"
    ):
        if args.record and args.record_all:
            parser.error("--record and --record-all are mutually exclusive")
        if args.all and args.record:
            parser.error("--all requires --record-all for bulk recording")
        if not args.all and args.record_all:
            parser.error("--record-all requires --all")
    environment = dict(os.environ)
    from agent_fork.rollback import OperationInterrupted

    def _machine() -> bool:
        # `_fork_cli()` publishes the fully resolved mode once it has one.
        # Everything that fails before resolution falls back to A11's
        # flag-then-environment rule, which is all there is to go on there.
        resolved = getattr(args, "_resolved_machine", None)
        if resolved is not None:
            return resolved
        return _machine_error_output(args, environment)

    try:
        if args.verbose and not args.quiet:
            print(f"agent-fork: command={args.command or 'help'}", file=sys.stderr)
            if args.verbose > 1:
                print(f"agent-fork: cwd={Path.cwd()}", file=sys.stderr)
        if args.command == "help":
            parser = _parser()
            if args.topic is None:
                parser.print_help()
                return 0
            subparsers = next(
                action
                for action in parser._actions
                if isinstance(action, argparse._SubParsersAction)
            )
            selected = subparsers.choices.get(args.topic)
            if selected is None:
                parser.error(f"unknown help topic: {args.topic}")
            selected = cast(argparse.ArgumentParser, selected)
            selected.print_help()
            return 0
        if args.command == "muse-fork":
            from agent_fork.errors import MuseForkError
            from agent_fork.muse_server import fork_session

            executable = shutil.which("muse", path=environment.get("PATH"))
            if executable is None:
                raise MuseForkError("Muse fork failed: muse CLI is missing from PATH")

            def warn(line: str) -> None:
                # A closed stderr must not kill the helper (SIGPIPE is default
                # here) while it still owns a running `muse serve`.
                from agent_fork.codex_app_server import _sigpipe_ignored

                with _sigpipe_ignored():
                    try:
                        print(f"agent-fork: {line}", file=sys.stderr, flush=True)
                    except OSError:
                        pass

            try:
                fork_id = fork_session(
                    executable, args.parent_session_id, environment, warn=warn
                )
            except MuseForkError:
                raise
            except Exception as error:
                # The paste command depends on exit 3 and an empty stdout for
                # every failure, not only the ones the client anticipates.
                raise MuseForkError(f"Muse fork failed: {error}") from error
            print(fork_id)
            return 0
        if args.command == "completion":
            from agent_fork.completion import render_completion

            print(render_completion(args.shell), end="")
            return 0
        if args.command == "doctor":
            from agent_fork.doctor import run_doctor
            from agent_fork.output import json_line

            doctor_mode = (
                "strict"
                if args.require_agent
                else "git-only"
                if args.no_agent
                else None
            )
            # Lock in the explicit flag (if any) before resolving, so it can
            # override an invalid lower-precedence AGENT_FORK_OUTPUT — and so
            # any error raised after this point still renders per this
            # decision, via the mutated args.output the exception handler
            # below reads.
            args.output = "json" if args.json else args.output
            checks, resolved_output = run_doctor(
                Path.cwd(), environment, agent_mode=doctor_mode, output=args.output
            )
            args.output = args.output or resolved_output
            output_kind = args.output
            machine = output_kind == "json"
            if machine:
                print(
                    json_line(
                        {
                            "checks": [
                                {
                                    "name": check.name,
                                    "ok": check.ok,
                                    "detail": check.detail,
                                }
                                for check in checks
                            ],
                            "ok": all(check.ok for check in checks),
                        }
                    )
                )
            else:
                for check in checks:
                    print(
                        f"{'ok' if check.ok else 'FAIL'} {check.name}: {check.detail}"
                    )
            return 0 if all(check.ok for check in checks) else 1
        if args.command == "fork":
            return _fork_cli(args, environment)
        if args.command == "session":
            from agent_fork.output import json_line, terminal_text
            from agent_fork.session import (
                SessionAssertions,
                inspect_session,
                validate_session,
            )

            # Lock in the explicit flag (if any) before resolving, so it can
            # override an invalid lower-precedence AGENT_FORK_OUTPUT — and so
            # any error raised after this point still renders per this
            # decision, via the mutated args.output the exception handler
            # below reads.
            args.output = "json" if args.json else args.output
            resolved_session_config = resolve_discovered_config(
                Path.cwd(),
                environment,
                explicit_path=args.config,
                flags={"output": args.output} if args.output else None,
                require_repo=False,
            )
            args.output = args.output or resolved_session_config.output
            output_kind = args.output
            machine = output_kind == "json"
            if args.session_action == "claude-parent":
                from agent_fork.claude_lineage_inference import (
                    ClaudeLineageCorpus,
                    CorpusLimitError,
                    map_timeout_to_limit_error,
                    to_record,
                )
                from agent_fork.errors import (
                    AgentSignalIncompleteError,
                    ClaudeParentError,
                    ClaudeParentIncompleteAnalysisError,
                    ClaudeParentNotRecordableError,
                    ClaudeParentPartialRecordError,
                )

                def _incomplete_analysis_document(error, *, session_id=None):
                    return {
                        "agent": "claude",
                        "session_id": session_id,
                        "relationship": {"status": "incomplete"},
                        "limit": {
                            "name": error.limit,
                            "allowed": error.allowed,
                            "observed": error.observed,
                            "scope": error.scope,
                        },
                        "recorded": False,
                        "remediation": (
                            "the Claude transcript corpus exceeds agent-fork's bounded "
                            "analysis limit; archive or relocate older project "
                            "transcripts under ~/.claude/projects, then rerun. "
                            "agent-fork does not record a parent inferred from an "
                            "incomplete corpus."
                        ),
                    }

                from agent_fork.lineage import (
                    find_lineage,
                    read_lineage,
                    remove_lineage,
                )
                from agent_fork.lineage_inference_store import (
                    add_inference,
                    find_inference,
                    read_inferences,
                    remove_index_freshness,
                    remove_inference,
                )

                action = args.claude_parent_action

                def emit(document):
                    if machine:
                        print(json_line(document))
                    else:
                        if isinstance(document, list):
                            for item in document:
                                fields = (
                                    item["child_session_id"],
                                    item["parent_session_id"],
                                    item["source"],
                                    item["status"],
                                )
                                print("  ".join(str(value) for value in fields))
                        else:
                            for key, value in document.items():
                                if isinstance(value, list):
                                    for entry in value:
                                        print(f"{key}: {terminal_text(entry)}")
                                else:
                                    print(f"{key}: {terminal_text(value)}")

                def records():
                    values = []
                    if getattr(args, "source", "all") in ("planned", "all"):
                        values += [
                            {**x.__dict__, "source": "planned", "status": "claimed"}
                            for x in read_lineage(env=environment)
                            if x.agent == "claude"
                        ]
                    if getattr(args, "source", "all") in ("inferred", "all"):
                        values += [
                            {**x.document(), "source": "inferred"}
                            for x in read_inferences(env=environment)
                        ]
                    return sorted(
                        values, key=lambda x: (x["child_session_id"], x["source"])
                    )

                if action == "list":
                    emit(records())
                    return 0
                if action == "show":
                    found = [
                        x for x in records() if x["child_session_id"] == args.session_id
                    ]
                    if len(found) != 1:
                        raise ClaudeParentError(
                            "Claude parent record not found or source is ambiguous"
                        )
                    emit(found[0])
                    return 0
                if action == "delete":
                    found = [
                        x for x in records() if x["child_session_id"] == args.session_id
                    ]
                    if len(found) != 1:
                        raise ClaudeParentError(
                            "Claude parent record not found or source is ambiguous"
                        )
                    if not args.yes:
                        if (
                            machine
                            or args.no_input
                            or not sys.stdin.isatty()
                            or not sys.stderr.isatty()
                        ):
                            raise ConfigError(
                                "Claude parent delete requires --yes when prompting "
                                "is unavailable"
                            )
                        selected = found[0]
                        print("Delete Claude parent metadata?", file=sys.stderr)
                        print(
                            f"child: {terminal_text(selected['child_session_id'])}",
                            file=sys.stderr,
                        )
                        print(
                            f"parent: {terminal_text(selected['parent_session_id'])}",
                            file=sys.stderr,
                        )
                        print(
                            f"source: {terminal_text(selected['source'])}",
                            file=sys.stderr,
                        )
                        if selected["source"] == "inferred":
                            will_remove_freshness = True
                        else:
                            will_remove_freshness = (
                                find_inference(args.session_id, env=environment) is None
                            )
                        removed_bits = [f"the {selected['source']} record"]
                        if will_remove_freshness:
                            removed_bits.append("its corroborating freshness entry")
                        print(
                            f"This will remove {' and '.join(removed_bits)}.",
                            file=sys.stderr,
                        )
                        print(
                            "This will not remove Claude transcripts, Git "
                            "resources, or the shared transcript screen cache.",
                            file=sys.stderr,
                        )
                        if selected["source"] == "planned":
                            print(
                                "Warning: this removes Agent Fork's strongest local "
                                "parent evidence.",
                                file=sys.stderr,
                            )
                        print("Continue? [y/N] ", end="", file=sys.stderr, flush=True)
                        if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
                            print("Claude parent delete cancelled", file=sys.stderr)
                            return 2
                    delete_notices = []

                    def _remove_freshness_entry_tolerantly(session_id):
                        # An advisory, unrelated cache/state fault must never
                        # block removing the user's own primary record.
                        try:
                            return remove_index_freshness(session_id, env=environment)
                        except ValueError:
                            delete_notices.append(
                                "could not confirm freshness-entry removal: the "
                                "freshness index is unreadable"
                            )
                            return False

                    if found[0]["source"] == "inferred":
                        removed_freshness_entry = _remove_freshness_entry_tolerantly(
                            args.session_id
                        )
                        remove_inference(args.session_id, env=environment)
                        retained_planned_record = (
                            find_lineage("claude", args.session_id, env=environment)
                            is not None
                        )
                        retained_inferred_record = False
                    else:
                        surviving_inferred = find_inference(
                            args.session_id, env=environment
                        )
                        if surviving_inferred is None:
                            removed_freshness_entry = (
                                _remove_freshness_entry_tolerantly(args.session_id)
                            )
                        else:
                            removed_freshness_entry = False
                            delete_notices.append(
                                "freshness entry retained: an inferred record for "
                                "this child still relies on it"
                            )
                        remove_lineage("claude", args.session_id, env=environment)
                        retained_planned_record = False
                        retained_inferred_record = surviving_inferred is not None
                    delete_notices.append(
                        "shared transcript screen cache retained at "
                        "~/.cache/agent-fork/claude-lineage-index-v3/; it holds no "
                        "parent conclusion and is rebuilt on demand"
                    )
                    emit(
                        {
                            "deleted": True,
                            "session_id": args.session_id,
                            "source": found[0]["source"],
                            "removed_record": found[0]["source"],
                            "removed_freshness_entry": removed_freshness_entry,
                            "retained_planned_record": retained_planned_record,
                            "retained_inferred_record": retained_inferred_record,
                            "retained_screen_cache": True,
                            "notices": delete_notices,
                        }
                    )
                    return 0
                ids = []
                if args.current:
                    from agent_fork.agents import assess_agent_signals

                    assessment = assess_agent_signals(environment)
                    if assessment.status == "incomplete":
                        raise AgentSignalIncompleteError(
                            assessment.present, assessment.missing
                        )
                    if assessment.status == "ambiguous":
                        raise ClaudeParentError(
                            "current agent signals are ambiguous: "
                            f"{assessment.diagnosis()}",
                            details=assessment.document(),
                        )
                    if (
                        assessment.context is None
                        or assessment.context.agent != "claude"
                    ):
                        raise ClaudeParentError("no current Claude session detected")
                    ids = [assessment.context.parent_session_id]
                elif args.session_id:
                    ids = [args.session_id]
                try:
                    corpus = ClaudeLineageCorpus(environment)
                except CorpusLimitError as error:
                    raise ClaudeParentIncompleteAnalysisError(
                        str(error),
                        details={"analysis": _incomplete_analysis_document(error)},
                    ) from error
                if args.all:
                    ids = [
                        p.stem
                        for p in corpus.paths
                        if find_lineage("claude", p.stem, env=environment) is None
                    ]
                documents = []
                failures = 0
                recorded_count = 0
                bulk_spool = None
                if args.all:
                    from agent_fork.bulk_output import BulkSpool

                    bulk_spool = BulkSpool()
                limit_breach_targets = 0
                for sid in ids:
                    freshness_failures_before = corpus.work.freshness_write_failures
                    try:
                        result = corpus.infer_one(sid)
                        recorded = False
                        if args.record or args.record_all:
                            if not result.recordable:
                                failures += 1
                            elif not corpus.evidence_stable(result):
                                failures += 1
                            else:
                                add_inference(to_record(result), env=environment)
                                recorded = True
                                recorded_count += 1
                        document = {**result.document(), "recorded": recorded}
                        this_target_freshness_failed = (
                            corpus.work.freshness_write_failures
                            > freshness_failures_before
                        )
                        if recorded and this_target_freshness_failed:
                            existing_notices = document["notices"]
                            assert isinstance(existing_notices, list)
                            document["notices"] = [
                                *existing_notices,
                                "the record was written but will report "
                                "freshness_unknown until the freshness index "
                                "becomes writable",
                            ]
                        if bulk_spool is None:
                            documents.append(document)
                        else:
                            bulk_spool.append(document)
                    except (CorpusLimitError, TimeoutError) as error:
                        failures += 1
                        limit_breach_targets += 1
                        limit_error = (
                            error
                            if isinstance(error, CorpusLimitError)
                            else map_timeout_to_limit_error(error, corpus.limits)
                        )
                        document = _incomplete_analysis_document(
                            limit_error, session_id=sid
                        )
                        if bulk_spool is None:
                            documents.append(document)
                        else:
                            bulk_spool.append(document)
                    except Exception as error:
                        failures += 1
                        document = {
                            "agent": "claude",
                            "session_id": sid,
                            "relationship": {"status": "unavailable"},
                            "error": str(error),
                            "recorded": False,
                        }
                        if bulk_spool is None:
                            documents.append(document)
                        else:
                            bulk_spool.append(document)
                if bulk_spool is not None:
                    summary = {
                        "total": bulk_spool.count,
                        "recorded": recorded_count,
                        "failed": failures,
                    }
                    if failures:
                        if machine:
                            bulk_spool.render_json(
                                sys.stderr,
                                summary,
                                error_code=(
                                    "claude_parent_partial_record"
                                    if args.record_all
                                    else "claude_parent_unavailable"
                                ),
                                error_message=(
                                    "one or more Claude parent results were not "
                                    "recordable"
                                    if args.record_all
                                    else "one or more Claude parent analyses were "
                                    "unavailable"
                                ),
                            )
                        else:
                            bulk_spool.render_human(sys.stderr, summary)
                        bulk_spool.close()
                        return 3
                    if machine:
                        bulk_spool.render_json(sys.stdout, summary)
                    else:
                        bulk_spool.render_human(sys.stdout, summary)
                    bulk_spool.close()
                    return 0
                analysis = (
                    documents[0]
                    if len(documents) == 1
                    else {
                        "results": documents,
                        "summary": {"total": len(documents), "failed": failures},
                    }
                )
                if failures and limit_breach_targets:
                    # non-`--all` path: exactly one target, and its failure
                    # was specifically a corpus/candidate/time limit breach —
                    # surface the typed code rather than a generic one.
                    raise ClaudeParentIncompleteAnalysisError(
                        "Claude transcript corpus exceeded a bounded analysis limit",
                        details={"analysis": analysis},
                    )
                if failures and (args.record or args.record_all):
                    record_error = (
                        ClaudeParentNotRecordableError
                        if len(documents) == 1
                        else ClaudeParentPartialRecordError
                    )
                    raise record_error(
                        "one or more Claude parent results were not recordable",
                        details={"analysis": analysis},
                        human_message=(
                            "Claude parent analysis completed, but the result is not "
                            "recordable"
                        ),
                    )
                if failures:
                    raise ClaudeParentError(
                        "one or more Claude parent analyses were unavailable",
                        details={"analysis": analysis},
                    )
                emit(analysis)
                return 0
            inspection = inspect_session(environment, cwd=Path.cwd())
            if args.session_action == "validate":
                has_parent = (
                    True
                    if args.has_parent or args.parent_session_id is not None
                    else False
                    if args.no_parent
                    else None
                )
                document = validate_session(
                    inspection,
                    SessionAssertions(
                        agent=args.agent,
                        session_id=args.session_id,
                        parent_session_id=args.parent_session_id,
                        has_parent=has_parent,
                    ),
                )
                if machine:
                    print(json_line(document))
                else:
                    print("session valid")
                return 0
            if machine:
                print(json_line(inspection.document()))
                return 0
            if inspection.current_session is None:
                if inspection.agent_signal.status == "incomplete":
                    print("agent signal: incomplete")
                print(f"session: {inspection.lineage_status}")
            else:
                current = inspection.current_session
                print(f"agent: {terminal_text(inspection.agent)}")
                print(f"current session: {terminal_text(current.id)}")
                print(
                    "current name: "
                    + (terminal_text(current.name) if current.name is not None else "-")
                )
                if inspection.parent_session is None:
                    print("parent session: -")
                else:
                    print(
                        "parent session: " + terminal_text(inspection.parent_session.id)
                    )
                    print(
                        "parent name: "
                        + (
                            terminal_text(inspection.parent_session.name)
                            if inspection.parent_session.name is not None
                            else "-"
                        )
                    )
                print(f"lineage: {terminal_text(inspection.lineage_status)}")
                pi = inspection.parent_inference
                if pi.status not in {"not_consulted", "absent"}:
                    if pi.status == "superseded":
                        print(f"parent inference: {terminal_text(pi.status)}")
                    else:
                        detail_bits = []
                        if pi.analyzed_at is not None:
                            detail_bits.append(
                                f"analyzed {terminal_text(pi.analyzed_at)}"
                            )
                        if pi.changed_sources:
                            detail_bits.append(
                                f"{', '.join(pi.changed_sources)} transcript changed"
                            )
                        detail = f"  ({'; '.join(detail_bits)})" if detail_bits else ""
                        parent_id = (
                            terminal_text(pi.parent_session_id)
                            if pi.parent_session_id is not None
                            else "-"
                        )
                        print(
                            f"parent inference: {terminal_text(pi.status)} "
                            f"{parent_id}{detail}"
                        )
            for notice in inspection.notices:
                print(f"notice: {terminal_text(notice)}")
            print(f"directory: {terminal_text(inspection.directory)}")
            repository = inspection.repository
            if repository is None:
                print("repository: -")
            else:
                print(f"repository: {terminal_text(repository.root)}")
                print(
                    "branch: "
                    + (
                        terminal_text(repository.branch)
                        if repository.branch is not None
                        else "(detached)"
                    )
                )
                print(
                    "worktree: "
                    f"linked={'yes' if repository.linked_worktree else 'no'} "
                    f"bare={'yes' if repository.bare else 'no'}"
                )
                status = repository.status
                if status is None:
                    print("status: unavailable")
                elif status.clean:
                    print("status: clean")
                else:
                    operation = (
                        terminal_text(status.operation)
                        if status.operation is not None
                        else "-"
                    )
                    print(
                        "status: "
                        f"staged={status.staged} unstaged={status.unstaged} "
                        f"untracked={status.untracked} unmerged={status.unmerged} "
                        f"operation={operation}"
                    )
            fork_command = inspection.fork_command
            if fork_command.status == "available":
                assert fork_command.command is not None
                print(f"fork command: {fork_command.command}")
            else:
                print(f"fork command: unavailable ({fork_command.status})")
            resume_command = inspection.resume_command
            if resume_command.status == "available":
                assert resume_command.command is not None
                print(f"resume command: {resume_command.command}")
            else:
                print(f"resume command: unavailable ({resume_command.status})")
            transcript = inspection.transcript
            if transcript.path is None:
                print("transcript: unavailable")
            else:
                state = "exists" if transcript.exists else "missing"
                print(f"transcript: {terminal_text(transcript.path)} ({state})")
            messaging = inspection.messaging
            if messaging.name is None:
                print(f"message as: unavailable ({messaging.status})")
            else:
                print(
                    f"message as: {terminal_text(messaging.name)} ({messaging.status})"
                )
            route = inspection.message_route
            if route.status == "available":
                assert route.command is not None
                via = "on stdin" if route.message_via == "stdin" else "as argument"
                print(f"message route: {route.command} ({route.agent}, message {via})")
            elif route.status == "address_only":
                assert route.address is not None
                print(
                    f"message route: {terminal_text(route.address)} "
                    f"({route.agent}, address only)"
                )
            else:
                print(f"message route: unavailable ({route.status})")
            if route.name is not None and route.name != route.address:
                print(f"message route name: {terminal_text(route.name)}")
            return 0
        if args.command == "prune":
            from agent_fork.prune import apply_prune, plan_prune, render

            machine = args.json or args.output == "json"
            plan = plan_prune(env=environment)
            if args.dry_run:
                if machine:
                    from agent_fork.output import json_line

                    print(json_line({"pruned": False, **plan.document()}))
                else:
                    for line in render(plan, dry_run=True):
                        print(line)
                return 0
            if plan.missing and not args.yes:
                names = ", ".join(entry.name for entry in plan.missing)
                print(
                    f"Remove {len(plan.missing)} registry record(s) ({names})? [y/N] ",
                    end="",
                    file=sys.stderr,
                    flush=True,
                )
                if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
                    print("prune cancelled", file=sys.stderr)
                    return 2
            applied = apply_prune(plan, env=environment)
            if machine:
                from agent_fork.output import json_line

                print(json_line({"pruned": True, **applied.document()}))
            else:
                for line in render(applied, dry_run=False):
                    print(line)
            return 0
        if args.command == "cleanup":
            from agent_fork.cleanup import cleanup, resolve_cleanup_target

            # Lock in the explicit flag (if any) before resolving, so it can
            # override an invalid lower-precedence AGENT_FORK_OUTPUT — and so
            # any error raised after this point still renders per this
            # decision, via the mutated args.output the exception handler
            # below reads.
            args.output = "json" if args.json else args.output
            resolved_cleanup_config = resolve_discovered_config(
                Path.cwd(),
                environment,
                explicit_path=args.config,
                flags={"output": args.output} if args.output else None,
                require_repo=False,
            )
            args.output = args.output or resolved_cleanup_config.output
            output_kind = args.output
            machine = output_kind == "json"
            plan = resolve_cleanup_target(
                args.target, cwd=Path.cwd(), env=environment, force=args.force
            )
            if not args.dry_run and not args.yes:
                if args.no_input:
                    print(
                        "cleanup requires --yes when --no-input is set", file=sys.stderr
                    )
                    return 2
                print(
                    f"Remove {plan.render(keep_branch=args.keep_branch)}? [y/N] ",
                    end="",
                    file=sys.stderr,
                    flush=True,
                )
                answer = sys.stdin.readline().strip().lower()
                if answer not in {"y", "yes"}:
                    print("cleanup cancelled", file=sys.stderr)
                    return 2
            result = cleanup(
                plan,
                cwd=Path.cwd(),
                env=environment,
                force=args.force,
                allow_dirty=args.allow_dirty,
                allow_unpushed=args.allow_unpushed,
                keep_branch=args.keep_branch,
                dry_run=args.dry_run,
            )
            if machine:
                from agent_fork.output import json_line

                document = {
                    "removed": result.removed,
                    "target": plan.entry.to_dict(),
                    "keep_branch": args.keep_branch,
                    "dry_run": args.dry_run,
                    "notices": list(result.notices),
                    "retained_metadata": result.retained_metadata,
                }
                if args.dry_run:
                    document["details"] = result.details.document()
                print(json_line(document))
            else:
                prefix = "would " if args.dry_run else ""
                print(prefix + plan.render(keep_branch=args.keep_branch))
                if args.dry_run and result.details.has_risk:
                    print(result.details.render_preview(plan.branch), file=sys.stderr)
                if args.dry_run:
                    print("nothing was removed")
                for notice in result.notices:
                    print(notice)
            return 0
        if args.command == "list":
            from agent_fork.output import json_line
            from agent_fork.registry import read_registry
            from agent_fork.text import escape_terminal_text

            # Lock in the explicit flag (if any) before resolving, so it can
            # override an invalid lower-precedence AGENT_FORK_OUTPUT — and so
            # any error raised after this point still renders per this
            # decision, via the mutated args.output the exception handler
            # below reads.
            args.output = "json" if args.json else args.output
            resolved_list_config = resolve_discovered_config(
                Path.cwd(),
                environment,
                explicit_path=args.config,
                flags={"output": args.output} if args.output else None,
                require_repo=False,
            )
            args.output = args.output or resolved_list_config.output
            output_kind = args.output
            entries = read_registry(env=environment)
            if output_kind == "json":
                print(
                    json_line(
                        {
                            "version": 1,
                            "forks": [
                                item.to_dict(include_exists=True) for item in entries
                            ],
                        }
                    )
                )
            else:
                for item in entries:
                    exists = "yes" if Path(item.worktree).exists() else "no"
                    print(
                        f"{escape_terminal_text(item.name)}\t"
                        f"{escape_terminal_text(item.branch)}\t"
                        f"{escape_terminal_text(item.worktree)}\t"
                        f"{escape_terminal_text(item.agent or item.mode)}\t{exists}"
                    )
            return 0
        if args.command == "config" and args.config_action == "set":
            path = args.config or _user_config_path(environment)
            set_user_value(path, args.key, args.value)
            return 0
        if args.command == "config":
            # Only `config view` carries an explicit -o/--json flag; lock it
            # in before resolving so it can override an invalid
            # lower-precedence AGENT_FORK_OUTPUT, and so any error raised
            # after this point still renders per this decision, via the
            # mutated args.output the exception handler below reads.
            # `validate`/`get` have no such flag and correctly get no rescue.
            view_output_flag = (
                (
                    "json"
                    if getattr(args, "json", False)
                    else getattr(args, "output", None)
                )
                if args.config_action == "view"
                else None
            )
            resolved = resolve_discovered_config(
                Path.cwd(),
                environment,
                explicit_path=args.config,
                flags={"output": view_output_flag} if view_output_flag else None,
            )
            if args.config_action == "validate":
                print("config valid")
                return 0
            if args.config_action == "view":
                args.output = view_output_flag or resolved.output
                document = {
                    "with_state": resolved.with_state,
                    "with_ignored": resolved.with_ignored,
                    "with_submodules": resolved.with_submodules,
                    "branch_prefix": resolved.branch_prefix,
                    "worktree_location": resolved.worktree_location,
                    "agent_mode": resolved.agent_mode,
                    "verify": resolved.verify,
                    "copy": resolved.copy,
                    "output": resolved.output,
                    "setup_hook_policy": resolved.setup_hook_policy,
                    "setup_hook_timeout": resolved.setup_hook_timeout,
                    "agents": {
                        "claude": {"extra_args": list(resolved.claude_extra_args)},
                        "codex": {
                            "extra_args": list(resolved.codex_extra_args),
                            "session_name_resolution": (
                                resolved.codex_session_name_resolution
                            ),
                        },
                        "muse": {"extra_args": list(resolved.muse_extra_args)},
                        "opencode": {"extra_args": list(resolved.opencode_extra_args)},
                        "borg1": {"extra_args": list(resolved.borg1_extra_args)},
                    },
                }
                output_kind = args.output
                if output_kind == "json":
                    from agent_fork.output import json_line

                    print(json_line(document))
                else:
                    for key, value in document.items():
                        print(f"{key} = {value}")
                return 0
            if args.config_action == "get":
                from agent_fork.config import config_get

                print(config_get(resolved, args.key))
                return 0
    except OperationInterrupted as error:
        # `OperationInterrupted` derives from BaseException so pipeline-internal
        # `except Exception` handlers cannot swallow it; that is also why it
        # escaped `main()` uncaught before A12, producing a traceback and exit 1
        # instead of the 130/143 REQ-22 and README already promise.
        from agent_fork.errors import INTERRUPT_ERRORS
        from agent_fork.output import render_error

        translated = INTERRUPT_ERRORS[error.signum](str(error))
        translated.details = {
            "exit_code": error.exit_code,
            "signal": error.signal_name,
        }
        print(render_error(translated, machine=_machine()), file=sys.stderr)
        return translated.exit_code
    except KeyboardInterrupt:
        # Outside the `run_with_rollback()` window — preflight, naming, dry-run —
        # nothing exists to roll back and Python's default handler applies.
        from agent_fork.errors import InterruptedBySigintError
        from agent_fork.output import render_error

        interrupted = InterruptedBySigintError("interrupted before any mutation")
        print(render_error(interrupted, machine=_machine()), file=sys.stderr)
        return interrupted.exit_code
    except ConfigError as error:
        machine = _machine()
        if machine:
            from agent_fork.output import render_error

            print(render_error(error, machine=True), file=sys.stderr)
        else:
            if args.debug:
                traceback.print_exc()
            print(error, file=sys.stderr)
        return 2
    except Exception as error:
        from agent_fork.errors import AgentForkError
        from agent_fork.output import render_error

        machine = _machine()
        if args.debug and not machine:
            traceback.print_exc()
        print(render_error(error, machine=machine), file=sys.stderr)
        return error.exit_code if isinstance(error, AgentForkError) else 1
    _parser().print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover - console script is the public path
    raise SystemExit(main())
