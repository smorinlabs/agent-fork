"""Agent-neutral session inspection and assertion service."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from agent_fork.agents import (
    OPENCODE_SESSION_ID,
    AgentContext,
    AgentSignalAssessment,
    UnsafeCommandInputError,
    _terminal_safe,
    assess_agent_signals,
    borg1_session_log,
    build_session_fork_command,
    build_session_resume_command,
    codex_rollout_path,
    muse_forked_from,
    muse_session_log,
    read_borg1_log,
)
from agent_fork.errors import PreconditionError, SessionValidationError
from agent_fork.lineage import find_lineage
from agent_fork.repository import (
    WorkingTreeStatus,
    classify_default_branches,
    current_branch,
    inspect_repository,
    inspect_working_tree_status,
)

CLAUDE_TRANSCRIPT_LIMIT = 1_048_576
CLAUDE_RECORD_LIMIT = 10_000
# Claude Code's live-session registry holds one small file per running process.
SESSION_REGISTRY_ENTRY_LIMIT = 4_096
SESSION_REGISTRY_FILE_LIMIT = 65_536
SAFE_SESSION_ID = re.compile(r"[A-Za-z0-9-]+")
MUSE_SESSIONS_TIMEOUT = 3.0
MUSE_SESSIONS_OUTPUT_LIMIT = 1_048_576
SessionForkStatus = Literal["available", "not_detected", "ambiguous", "unsafe_input"]


@dataclass(frozen=True)
class SessionEvidence:
    id: str
    id_source: str
    name: str | None = None
    name_status: str = "not_found"
    name_source: str | None = None
    id_status: str = "observed"

    def document(self) -> dict[str, object]:
        return {
            "id": self.id,
            "id_source": self.id_source,
            "id_status": self.id_status,
            "name": self.name,
            "name_status": self.name_status,
            "name_source": self.name_source,
        }


@dataclass(frozen=True)
class SessionRepository:
    root: Path
    branch: str | None
    remote_default_branch: str | None
    default_branch_candidates: tuple[str, ...]
    linked_worktree: bool
    bare: bool
    status: WorkingTreeStatus | None

    @property
    def detached(self) -> bool:
        return self.branch is None

    @property
    def on_default_branch(self) -> bool | None:
        if not self.default_branch_candidates:
            return None
        return self.branch in self.default_branch_candidates

    def document(self) -> dict[str, object]:
        return {
            "root": str(self.root),
            "branch": self.branch,
            "detached": self.detached,
            "remote_default_branch": self.remote_default_branch,
            "default_branch_candidates": list(self.default_branch_candidates),
            "on_default_branch": self.on_default_branch,
            "linked_worktree": self.linked_worktree,
            "bare": self.bare,
            "status": self.status.document() if self.status is not None else None,
        }


@dataclass(frozen=True)
class SessionForkCommand:
    """Native fork command availability for one inspected session.

    Intentionally separate from ``SessionResumeCommand``: resume was added
    alongside fork so the two command shapes can evolve independently with
    distinct error messages.
    """

    status: SessionForkStatus
    command: str | None
    child_session_id: str | None = None

    def __post_init__(self) -> None:
        if self.status not in {
            "available",
            "not_detected",
            "ambiguous",
            "unsafe_input",
        }:
            raise ValueError(f"unknown session fork command status: {self.status}")
        if self.status == "available":
            if not self.command:
                raise ValueError("available session fork command must be non-empty")
        elif self.command is not None:
            raise ValueError("unavailable session fork command must be null")
        if self.child_session_id is not None and self.status != "available":
            raise ValueError("only an available command may retain a child session ID")

    def document(self) -> dict[str, object]:
        return {"status": self.status, "command": self.command}


@dataclass(frozen=True)
class SessionResumeCommand:
    """Native resume command availability for one inspected session.

    Intentionally separate from ``SessionForkCommand``: resume was added
    alongside fork so the two command shapes can evolve independently with
    distinct error messages.
    """

    status: SessionForkStatus
    command: str | None

    def __post_init__(self) -> None:
        if self.status not in {
            "available",
            "not_detected",
            "ambiguous",
            "unsafe_input",
        }:
            raise ValueError(f"unknown session resume command status: {self.status}")
        if self.status == "available":
            if not self.command:
                raise ValueError("available session resume command must be non-empty")
        elif self.command is not None:
            raise ValueError("unavailable session resume command must be null")

    def document(self) -> dict[str, object]:
        return {"status": self.status, "command": self.command}


@dataclass(frozen=True)
class SessionTranscript:
    path: Path | None
    exists: bool

    def __post_init__(self) -> None:
        if self.path is None and self.exists:
            raise ValueError("an unlocated transcript cannot exist")

    def document(self) -> dict[str, object]:
        return {
            "path": str(self.path) if self.path is not None else None,
            "exists": self.exists,
        }


@dataclass(frozen=True)
class SessionMessaging:
    """The name other Claude Code sessions can message this one by, right now.

    Read from the live-session registry, so it exists only while the session's
    process runs and can change; it is not the transcript's `/rename` title.
    """

    name: str | None
    status: Literal["live", "not_running", "unavailable", "not_applicable"]
    name_source: str | None

    def __post_init__(self) -> None:
        if (self.status == "live") != (self.name is not None):
            raise ValueError("a live messaging entry needs a name, and only it has one")

    def document(self) -> dict[str, object]:
        return {
            "name": self.name,
            "status": self.status,
            "name_source": self.name_source,
        }


_MESSAGING_NOT_APPLICABLE = SessionMessaging(None, "not_applicable", None)


@dataclass(frozen=True)
class SessionMessageRoute:
    """How another session can send this one a message, for any supported tool.

    `command` is an exact shell command; the message goes as its final argument
    (`message_via == "argument"`) or on stdin (`"stdin"`). Statuses other than
    `available` carry no command.
    """

    agent: str | None
    status: Literal[
        "available",
        "address_only",
        "not_running",
        "not_detected",
        "ambiguous",
        "unsafe_input",
    ]
    address: str | None = None
    name: str | None = None
    channel: str | None = None
    command: str | None = None
    message_via: Literal["argument", "stdin"] | None = None

    def __post_init__(self) -> None:
        if (self.status == "available") != (self.command is not None):
            raise ValueError("only an available route carries a command")
        if self.status in {"available", "address_only"} and self.address is None:
            raise ValueError("an addressable route needs an address")

    def document(self) -> dict[str, object]:
        return {
            "agent": self.agent,
            "status": self.status,
            "address": self.address,
            "name": self.name,
            "channel": self.channel,
            "command": self.command,
            "message_via": self.message_via,
        }


def _route_tools(env: Mapping[str, str]) -> list[str]:
    """Every tool whose session signal is present, in a fixed order."""
    tools = []
    if env.get("CLAUDECODE") == "1":
        tools.append("claude")
    if env.get("CODEX_THREAD_ID"):
        tools.append("codex")
    if env.get("MUSE_SESSION_ID"):
        tools.append("muse")
    if env.get("OPENCODE") == "1" or env.get("OPENCODE_SESSION_ID"):
        tools.append("opencode")
    if env.get("BORG1_SESSION_ID"):
        tools.append("borg1")
    return tools


def _foreign_session_signals(env: Mapping[str, str]) -> bool:
    """Muse, OpenCode, or borg1 signals: the session may be nested in another tool's."""
    return any(tool in {"muse", "opencode", "borg1"} for tool in _route_tools(env))


def _muse_session_name(env: Mapping[str, str], session_id: str) -> str | None:
    """Look the session's name up with `muse sessions --json`; None on any failure."""
    executable = shutil.which("muse", path=env.get("PATH"))
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "sessions", "--json"],
            env=dict(env),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=MUSE_SESSIONS_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    output = completed.stdout[: MUSE_SESSIONS_OUTPUT_LIMIT + 1]
    if len(output) > MUSE_SESSIONS_OUTPUT_LIMIT:
        return None
    try:
        listing = json.loads(output)
    except (ValueError, RecursionError):
        return None
    sessions = listing.get("sessions") if isinstance(listing, dict) else None
    if not isinstance(sessions, list):
        return None
    for entry in sessions:
        if isinstance(entry, dict) and entry.get("sessionId") == session_id:
            name = entry.get("name")
            return name if isinstance(name, str) and name else None
    return None


# Distinguishes "the caller did not look the Muse name up" from "it looked and
# found none", so an inspection runs `muse sessions --json` only once.
_NOT_LOOKED_UP = object()


def _message_route(
    env: Mapping[str, str],
    messaging: SessionMessaging,
    codex_name: str | None = None,
    muse_name: str | None | object = _NOT_LOOKED_UP,
    borg1_name: str | None = None,
) -> SessionMessageRoute:
    tools = _route_tools(env)
    if not tools:
        return SessionMessageRoute(None, "not_detected")
    if len(tools) > 1:
        return SessionMessageRoute(None, "ambiguous")
    tool = tools[0]
    if tool == "claude":
        if messaging.status != "live":
            return SessionMessageRoute("claude", "not_running")
        return SessionMessageRoute(
            "claude",
            "address_only",
            messaging.name,
            messaging.name,
            "claude-sendmessage",
        )
    if tool == "opencode":
        session_id = env.get("OPENCODE_SESSION_ID")
        if not session_id:
            return SessionMessageRoute("opencode", "not_detected")
        if OPENCODE_SESSION_ID.fullmatch(session_id) is None:
            return SessionMessageRoute("opencode", "unsafe_input")
        return SessionMessageRoute(
            "opencode", "address_only", session_id, None, "opencode-session"
        )
    if tool == "borg1":
        session_id = env["BORG1_SESSION_ID"]
        if SAFE_SESSION_ID.fullmatch(session_id) is None or not _terminal_safe(
            session_id
        ):
            return SessionMessageRoute("borg1", "unsafe_input")
        return SessionMessageRoute(
            "borg1", "address_only", session_id, borg1_name, "borg1-session"
        )
    session_id = env["CODEX_THREAD_ID"] if tool == "codex" else env["MUSE_SESSION_ID"]
    if SAFE_SESSION_ID.fullmatch(session_id) is None or not _terminal_safe(session_id):
        return SessionMessageRoute(tool, "unsafe_input")
    if tool == "codex":
        return SessionMessageRoute(
            "codex",
            "available",
            session_id,
            codex_name,
            "codex-queue",
            f"codex queue --thread {shlex.quote(session_id)} --message",
            "argument",
        )
    # `muse session-message send` refuses senders it cannot verify
    # (`sender_unverified` from a shell and from `muse exec`), so Muse reports
    # an address for its in-session messaging, not a shell command.
    return SessionMessageRoute(
        "muse",
        "address_only",
        session_id,
        _muse_session_name(env, session_id)
        if muse_name is _NOT_LOOKED_UP
        else muse_name
        if isinstance(muse_name, str)
        else None,
        "muse-session-message",
    )


@dataclass(frozen=True)
class SessionParentInference:
    """Retained Claude parent-inference evidence, always present and never strict.

    Only `status == "current"` is strict parent evidence; `parent_session`
    stays null for every other status, so `--has-parent` cannot be satisfied
    by anything reported here.
    """

    status: str
    freshness: str | None
    parent_session_id: str | None
    analyzed_at: str | None
    changed_sources: tuple[str, ...] = ()

    def document(self) -> dict[str, object]:
        return {
            "status": self.status,
            "freshness": self.freshness,
            "parent_session_id": self.parent_session_id,
            "analyzed_at": self.analyzed_at,
            "changed_sources": list(self.changed_sources),
        }


_NOT_CONSULTED = SessionParentInference("not_consulted", None, None, None, ())
_ABSENT_INFERENCE = SessionParentInference("absent", None, None, None, ())
_UNREADABLE_INFERENCE = SessionParentInference("unreadable", None, None, None, ())


@dataclass(frozen=True)
class SessionInspection:
    agent: str | None
    current_session: SessionEvidence | None
    parent_session: SessionEvidence | None
    lineage_status: str
    directory: Path
    repository: SessionRepository | None
    fork_command: SessionForkCommand
    resume_command: SessionResumeCommand
    transcript: SessionTranscript
    notices: tuple[str, ...] = ()
    messaging: SessionMessaging = _MESSAGING_NOT_APPLICABLE
    message_route: SessionMessageRoute = field(
        default_factory=lambda: SessionMessageRoute(None, "not_detected")
    )
    agent_signal: AgentSignalAssessment = field(
        default_factory=lambda: assess_agent_signals({})
    )
    parent_inference: SessionParentInference = _NOT_CONSULTED

    def document(self) -> dict[str, object]:
        return {
            "agent": self.agent,
            "agent_signal": self.agent_signal.document(),
            "current_session": (
                self.current_session.document() if self.current_session else None
            ),
            "parent_session": (
                self.parent_session.document() if self.parent_session else None
            ),
            "lineage": {
                "has_parent_evidence": self.parent_session is not None,
                "status": self.lineage_status,
            },
            "parent_inference": self.parent_inference.document(),
            "notices": list(self.notices),
            "directory": str(self.directory),
            "repository": (
                self.repository.document() if self.repository is not None else None
            ),
            "fork_command": self.fork_command.document(),
            "resume_command": self.resume_command.document(),
            "transcript": self.transcript.document(),
            "messaging": self.messaging.document(),
            "message_route": self.message_route.document(),
        }


@dataclass(frozen=True)
class SessionAssertions:
    agent: str | None = None
    session_id: str | None = None
    parent_session_id: str | None = None
    has_parent: bool | None = None


def _claude_transcript(env: Mapping[str, str], cwd: Path, session_id: str) -> Path:
    # Absolute is part of the reported contract: a relative CLAUDE_CONFIG_DIR,
    # or an absent HOME leaving the literal "~" fallback, would otherwise emit
    # a relative transcript path.
    root = (
        Path(env.get("CLAUDE_CONFIG_DIR", Path(env.get("HOME", "~")) / ".claude"))
        .expanduser()
        .resolve()
    )
    encoded = re.sub(r"[^a-zA-Z0-9]", "-", str(cwd.resolve()))
    return root / "projects" / encoded / f"{session_id}.jsonl"


def _session_transcript(
    agent: str, session_id: str, env: Mapping[str, str], directory: Path
) -> SessionTranscript:
    """Locate the session's on-disk transcript without reading its contents."""
    if agent == "opencode":
        # OpenCode keeps history in one shared database, not a per-session file.
        return SessionTranscript(None, False)
    if SAFE_SESSION_ID.fullmatch(session_id) is None:
        return SessionTranscript(None, False)
    if agent == "claude":
        path = _claude_transcript(env, directory, session_id)
        return SessionTranscript(path, path.is_file())
    if agent == "muse":
        log = muse_session_log(session_id, env)
        return SessionTranscript(log, log is not None)
    if agent == "borg1":
        log = borg1_session_log(session_id, env)
        return SessionTranscript(log, log is not None and log.is_file())
    if agent != "codex":
        raise ValueError(f"unsupported agent: {agent}")
    rollout = codex_rollout_path(AgentContext("codex", session_id), env)
    return SessionTranscript(rollout, rollout is not None)


def _process_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, owned by another user
    except (OSError, OverflowError):  # OverflowError: pid beyond the platform's range
        return False
    return True


def _session_messaging(env: Mapping[str, str], session_id: str) -> SessionMessaging:
    """Find the live registry entry naming this Claude Code session."""
    root = (
        Path(env.get("CLAUDE_CONFIG_DIR", Path(env.get("HOME", "~")) / ".claude"))
        .expanduser()
        .resolve()
    )
    registry = root / "sessions"
    files: list[Path] = []
    try:
        # Enumerate incrementally so an oversized registry stops at the limit
        # instead of being listed and sorted in full.
        with os.scandir(registry) as entries:
            for item in entries:
                if item.name.endswith(".json") and not item.name.startswith("."):
                    files.append(Path(item.path))
                    if len(files) > SESSION_REGISTRY_ENTRY_LIMIT:
                        return SessionMessaging(None, "unavailable", None)
    except OSError:
        files = []
    for path in sorted(files):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                data = stream.read(SESSION_REGISTRY_FILE_LIMIT + 1)
            if len(data) > SESSION_REGISTRY_FILE_LIMIT:
                continue
            entry = json.loads(data)
        # ValueError covers JSONDecodeError, UnicodeDecodeError, and the integer
        # digit limit; RecursionError covers deep nesting within the byte bound.
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(entry, dict) or entry.get("sessionId") != session_id:
            continue
        name, pid = entry.get("name"), entry.get("pid")
        if not isinstance(name, str) or not name or type(pid) is not int or pid <= 0:
            continue
        if _process_running(pid):
            return SessionMessaging(name, "live", "claude-session-registry")
    return SessionMessaging(None, "not_running", None)


def _claude_name(
    env: Mapping[str, str], cwd: Path, session_id: str
) -> tuple[str | None, str]:
    if SAFE_SESSION_ID.fullmatch(session_id) is None:
        return None, "not_found"
    path = _claude_transcript(env, cwd, session_id)
    root = Path(
        env.get("CLAUDE_CONFIG_DIR", Path(env.get("HOME", "~")) / ".claude")
    ).resolve()
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
    except (OSError, ValueError):
        return None, "not_found"
    if not resolved.is_file() or path.is_symlink():
        return None, "not_found"
    with resolved.open("rb") as stream:
        data = stream.read(CLAUDE_TRANSCRIPT_LIMIT + 1)
    if len(data) > CLAUDE_TRANSCRIPT_LIMIT:
        return None, "unavailable"
    name: str | None = None
    for index, raw in enumerate(data.splitlines()):
        if index >= CLAUDE_RECORD_LIMIT:
            return None, "unavailable"
        try:
            record = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict) or record.get("sessionId") != session_id:
            continue
        value = record.get("customTitle") or record.get("agentName")
        if isinstance(value, str):
            name = value
            if record.get("customTitle") is not None:
                break
    return name, "resolved" if name is not None else "not_found"


def _repository_notice(error: Exception) -> str:
    detail = str(error).strip() or type(error).__name__
    limit = 500
    if len(detail) > limit:
        detail = detail[: limit - 3] + "..."
    return f"repository context unavailable: {detail}"


def _session_repository(
    directory: Path, env: Mapping[str, str]
) -> tuple[SessionRepository | None, tuple[str, ...]]:
    try:
        info = inspect_repository(directory, env=env)
        branch = current_branch(info.parent_path, env=env)
        defaults = classify_default_branches(info.parent_path, env=env)
        status = inspect_working_tree_status(info, env=env)
    except PreconditionError as error:
        if error.code == "not_git_repository":
            return None, ()
        return None, (_repository_notice(error),)
    except Exception as error:
        return None, (_repository_notice(error),)
    return (
        SessionRepository(
            root=info.worktree_root or info.parent_path,
            branch=branch,
            remote_default_branch=defaults.remote_default_branch,
            default_branch_candidates=defaults.candidates,
            linked_worktree=info.linked_worktree,
            bare=info.bare,
            status=status,
        ),
        (),
    )


def _parent_inference_notice(
    parent_inference: SessionParentInference, claude_id: str
) -> str:
    rerun = f"agent-fork session claude-parent infer --session-id {claude_id} --record"
    if parent_inference.status == "last_known_good":
        if parent_inference.changed_sources == ("target",):
            cause = (
                "the session's own transcript grew and newer messages were not analyzed"
            )
        else:
            cause = "analyzed evidence transcripts changed since the last analysis"
        return (
            f"recorded Claude parent inference is shown as last known good: {cause}; "
            f"rerun `{rerun}` to re-establish currency; does not satisfy "
            "`session validate --has-parent`"
        )
    if parent_inference.status == "freshness_unknown":
        return (
            "recorded Claude parent inference freshness is unknown: the corroborating "
            f"freshness record is missing or unreadable; rerun `{rerun}` to confirm; "
            "does not satisfy `session validate --has-parent`"
        )
    return (
        "recorded Claude parent inference is superseded by a newer algorithm version "
        f"and is not shown; rerun `{rerun}` to produce a current inference"
    )


def inspect_session(
    env: Mapping[str, str],
    *,
    cwd: Path | None = None,
    child_session_id: str | None = None,
) -> SessionInspection:
    """Inspect ambient identity and bounded local evidence without mutation."""
    directory = (Path.cwd() if cwd is None else cwd).resolve()
    assessment = assess_agent_signals(env)
    repository, repository_notices = _session_repository(directory, env)
    notices = list(repository_notices)
    if assessment.status == "ambiguous":
        notices.append(assessment.diagnosis())
        return SessionInspection(
            agent=None,
            current_session=None,
            parent_session=None,
            lineage_status="ambiguous",
            directory=directory,
            repository=repository,
            fork_command=SessionForkCommand("ambiguous", None),
            resume_command=SessionResumeCommand("ambiguous", None),
            transcript=SessionTranscript(None, False),
            notices=tuple(notices),
            agent_signal=assessment,
            message_route=_message_route(env, _MESSAGING_NOT_APPLICABLE),
        )
    if assessment.status in {"absent", "incomplete"}:
        if assessment.status == "incomplete":
            notices.append(assessment.diagnosis())
        return SessionInspection(
            agent=None,
            current_session=None,
            parent_session=None,
            lineage_status="not_detected",
            directory=directory,
            repository=repository,
            fork_command=SessionForkCommand("not_detected", None),
            resume_command=SessionResumeCommand("not_detected", None),
            transcript=SessionTranscript(None, False),
            notices=tuple(notices),
            agent_signal=assessment,
            message_route=_message_route(env, _MESSAGING_NOT_APPLICABLE),
        )

    context = assessment.context
    assert context is not None
    agent = context.agent
    current_id = context.parent_session_id
    transcript = _session_transcript(agent, current_id, env, directory)
    borg1_meta = (
        read_borg1_log(transcript.path)
        if agent == "borg1" and transcript.path is not None and transcript.exists
        else None
    )
    if borg1_meta is not None and borg1_meta.truncated:
        notices.append(
            f"borg1 session log {transcript.path} exceeded the bounded scan cap; "
            "open-turn status could not be verified, so fork_command does not "
            "pin --cut-seq (pasting after an in-progress turn finishes may "
            "include it)"
        )
    elif (
        agent == "borg1"
        and borg1_meta is None
        and transcript.path is not None
        and transcript.exists
    ):
        notices.append(
            f"borg1 session log {transcript.path} could not be parsed; "
            "open-turn status could not be verified, so fork_command does not "
            "pin --cut-seq"
        )
    session_cut_seq = (
        borg1_meta.safe_tip_seq
        if borg1_meta is not None and not borg1_meta.truncated and borg1_meta.turn_open
        else None
    )
    try:
        built = build_session_fork_command(
            AgentContext(agent, current_id),
            directory=directory,
            child_session_id=child_session_id,
            cut_seq=session_cut_seq,
        )
        fork_command = SessionForkCommand(
            "available", built.command, built.child_session_id
        )
    except UnsafeCommandInputError:
        fork_command = SessionForkCommand("unsafe_input", None)

    try:
        resume_built = build_session_resume_command(
            AgentContext(agent, current_id), directory=directory
        )
        resume_command = SessionResumeCommand("available", resume_built.command)
    except UnsafeCommandInputError:
        resume_command = SessionResumeCommand("unsafe_input", None)

    messaging = (
        _session_messaging(env, current_id)
        if agent == "claude" and not _foreign_session_signals(env)
        else _MESSAGING_NOT_APPLICABLE
    )

    def _inspection(
        agent: str,
        current_session: SessionEvidence,
        parent_session: SessionEvidence | None,
        lineage_status: str,
        parent_inference: SessionParentInference = _NOT_CONSULTED,
    ) -> SessionInspection:
        return SessionInspection(
            agent=agent,
            current_session=current_session,
            parent_session=parent_session,
            lineage_status=lineage_status,
            directory=directory,
            repository=repository,
            fork_command=fork_command,
            resume_command=resume_command,
            transcript=transcript,
            notices=tuple(notices),
            messaging=messaging,
            message_route=_message_route(
                env,
                messaging,
                current_session.name if agent == "codex" else None,
                current_session.name if agent == "muse" else _NOT_LOOKED_UP,
                current_session.name if agent == "borg1" else None,
            ),
            agent_signal=assessment,
            parent_inference=parent_inference,
        )

    if agent == "claude":
        claude_id = current_id
        name, name_status = _claude_name(env, directory, claude_id)
        try:
            claim = find_lineage("claude", claude_id, env=env)
        except ValueError as error:
            claim = None
            notices.append(str(error))
        inference = None
        parent_inference = _NOT_CONSULTED
        if claim is None:
            try:
                from agent_fork.lineage_inference_store import (
                    assess_inference,
                    find_inference,
                )

                found = find_inference(claude_id, env=env)
                if found is None:
                    parent_inference = _ABSENT_INFERENCE
                else:
                    result = assess_inference(found, env=env)
                    if result.satisfies_strict_parent:
                        inference = found
                        parent_inference = SessionParentInference(
                            "current",
                            result.status,
                            found.parent_session_id,
                            found.analyzed_at,
                            result.changed_sources,
                        )
                    else:
                        status = {
                            "last_known_good": "last_known_good",
                            "unknown": "freshness_unknown",
                            "superseded": "superseded",
                        }[result.evidence]
                        parent_inference = SessionParentInference(
                            status,
                            result.status,
                            found.parent_session_id if result.displayable else None,
                            found.analyzed_at if result.displayable else None,
                            result.changed_sources if result.displayable else (),
                        )
                        notices.append(
                            _parent_inference_notice(parent_inference, claude_id)
                        )
            except ValueError as error:
                parent_inference = _UNREADABLE_INFERENCE
                notices.append(str(error))
        if claim is not None and name is None and claim.name is not None:
            name = claim.name
            name_status = "claimed"
        current = SessionEvidence(
            claude_id,
            "CLAUDE_CODE_SESSION_ID",
            name,
            name_status,
            "claude-transcript"
            if name_status == "resolved"
            else "agent-fork-lineage"
            if name_status == "claimed"
            else None,
        )
        parent = (
            SessionEvidence(
                claim.parent_session_id,
                "agent-fork-lineage",
                id_status="claimed",
            )
            if claim is not None
            else SessionEvidence(
                inference.parent_session_id,
                "agent-fork-lineage-inference",
                id_status="inferred",
            )
            if inference is not None
            else None
        )
        return _inspection(
            "claude",
            current,
            parent,
            "claimed"
            if claim is not None
            else inference.status
            if inference
            else "not_found",
            parent_inference,
        )

    if agent == "opencode":
        return _opencode_inspection(current_id, env, notices, _inspection)

    if agent == "borg1":
        if borg1_meta is None:
            current = SessionEvidence(
                current_id, "BORG1_SESSION_ID", name_status="unavailable"
            )
            return _inspection("borg1", current, None, "unavailable")
        name = borg1_meta.name
        name_status = (
            "resolved"
            if name is not None
            else "unavailable"
            if borg1_meta.truncated
            else "not_found"
        )
        current = SessionEvidence(
            current_id,
            "BORG1_SESSION_ID",
            name,
            name_status,
            "borg1-session-log" if name is not None else None,
        )
        if borg1_meta.parent_session_id is None:
            return _inspection("borg1", current, None, "not_found")
        parent_id = borg1_meta.parent_session_id
        parent_name: str | None = None
        parent_name_status = "not_found"
        if transcript.path is not None:
            sibling = transcript.path.parent / f"{parent_id}.jsonl"
            if sibling.is_file():
                parent_meta = read_borg1_log(sibling)
                if parent_meta is None:
                    parent_name_status = "unavailable"
                elif parent_meta.name is not None:
                    parent_name = parent_meta.name
                    parent_name_status = "resolved"
                elif parent_meta.truncated:
                    parent_name_status = "unavailable"
        parent = SessionEvidence(
            parent_id,
            "borg1-session-log",
            parent_name,
            parent_name_status,
            "borg1-session-log" if parent_name is not None else None,
            id_status="resolved",
        )
        return _inspection("borg1", current, parent, "resolved")

    if agent == "muse":
        name = _muse_session_name(env, current_id)
        current = SessionEvidence(
            current_id,
            "MUSE_SESSION_ID",
            name,
            "resolved" if name is not None else "not_found",
            "muse-sessions" if name is not None else None,
        )
        if transcript.path is None:
            return _inspection("muse", current, None, "unavailable")
        source = muse_forked_from(transcript.path)
        if source is None:
            return _inspection("muse", current, None, "not_found")
        parent = SessionEvidence(
            source, "muse-session-log", name_status="not_found", id_status="resolved"
        )
        return _inspection("muse", current, parent, "resolved")

    if agent != "codex":
        raise ValueError(f"unsupported agent: {agent}")
    codex_id = current_id
    binary = shutil.which("codex", path=env.get("PATH"))
    if binary is None:
        notices.append("Codex CLI is unavailable; name and lineage were not looked up")
        current = SessionEvidence(
            codex_id, "CODEX_THREAD_ID", name_status="unavailable"
        )
        return _inspection("codex", current, None, "unavailable")
    try:
        from agent_fork.codex_app_server import read_thread

        thread = read_thread(binary, codex_id, env)
    except Exception as error:
        notices.append(str(error))
        current = SessionEvidence(
            codex_id, "CODEX_THREAD_ID", name_status="unavailable"
        )
        return _inspection("codex", current, None, "unavailable")
    if thread is None:
        current = SessionEvidence(codex_id, "CODEX_THREAD_ID", name_status="not_found")
        return _inspection("codex", current, None, "not_found")
    current = SessionEvidence(
        codex_id,
        "CODEX_THREAD_ID",
        thread.name,
        "resolved" if thread.name is not None else "not_found",
        "codex-app-server",
    )
    parent: SessionEvidence | None = None
    if thread.forked_from_id is not None:
        parent_name: str | None = None
        parent_status = "not_found"
        try:
            parent_thread = read_thread(binary, thread.forked_from_id, env)
            if parent_thread is not None:
                parent_name = parent_thread.name
                parent_status = "resolved" if parent_name is not None else "not_found"
        except Exception as error:
            notices.append(str(error))
            parent_status = "unavailable"
        parent = SessionEvidence(
            thread.forked_from_id,
            "codex-app-server",
            parent_name,
            parent_status,
            "codex-app-server",
            "resolved",
        )
    return _inspection("codex", current, parent, "resolved" if parent else "not_found")


def _opencode_inspection(
    session_id: str,
    env: Mapping[str, str],
    notices: list[str],
    inspection: Callable[..., SessionInspection],
) -> SessionInspection:
    """Name and lineage from `opencode api session.get`, as Codex's app server.

    The background service is checked first and never started: `opencode api`
    would start a stopped service, and inspection promises no mutation.
    """
    from agent_fork import opencode_api

    def unavailable(notice: str | None) -> SessionInspection:
        if notice is not None:
            notices.append(notice)
        current = SessionEvidence(
            session_id, "OPENCODE_SESSION_ID", name_status="unavailable"
        )
        return inspection("opencode", current, None, "unavailable")

    if OPENCODE_SESSION_ID.fullmatch(session_id) is None:
        return unavailable(None)
    binary = shutil.which("opencode", path=env.get("PATH"))
    if binary is None:
        return unavailable(
            "OpenCode CLI is unavailable; name and lineage were not looked up"
        )
    if not opencode_api.service_running(binary, env):
        return unavailable(
            "OpenCode background service is not running; name and lineage were "
            "not looked up"
        )

    def read(target: str) -> dict[str, object] | None:
        try:
            return opencode_api.call(
                binary,
                "session.get",
                target,
                env,
                timeout=opencode_api.OPENCODE_LOOKUP_TIMEOUT,
            )
        except opencode_api.OpencodeApiError as error:
            if error.not_found:
                return None
            raise

    try:
        data = read(session_id)
    except opencode_api.OpencodeApiError as error:
        return unavailable(str(error))
    if data is None:
        notices.append(
            f"OpenCode session {session_id} was not found; its resume command "
            "would create a new session with that ID"
        )
        current = SessionEvidence(session_id, "OPENCODE_SESSION_ID")
        return inspection("opencode", current, None, "not_found")
    title = data.get("title")
    name = title if isinstance(title, str) and title else None
    current = SessionEvidence(
        session_id,
        "OPENCODE_SESSION_ID",
        name,
        "resolved" if name is not None else "not_found",
        "opencode-api",
    )
    fork = data.get("fork")
    parent_id = fork.get("sessionID") if isinstance(fork, dict) else None
    if (
        not isinstance(parent_id, str)
        or OPENCODE_SESSION_ID.fullmatch(parent_id) is None
    ):
        return inspection("opencode", current, None, "not_found")
    parent_name: str | None = None
    parent_status = "not_found"
    try:
        parent_data = read(parent_id)
        if parent_data is not None:
            parent_title = parent_data.get("title")
            if isinstance(parent_title, str) and parent_title:
                parent_name = parent_title
                parent_status = "resolved"
    except opencode_api.OpencodeApiError as error:
        notices.append(str(error))
        parent_status = "unavailable"
    parent = SessionEvidence(
        parent_id,
        "opencode-api",
        parent_name,
        parent_status,
        "opencode-api",
        "resolved",
    )
    return inspection("opencode", current, parent, "resolved")


def validate_session(
    inspection: SessionInspection, assertions: SessionAssertions
) -> dict[str, object]:
    """Assert requested facts, returning a stable success document."""
    checks: list[dict[str, object]] = []

    def check(name: str, expected: object, actual: object, passed: bool) -> None:
        checks.append(
            {"name": name, "expected": expected, "actual": actual, "passed": passed}
        )
        if not passed:
            raise SessionValidationError(
                f"session assertion {name} failed: expected {expected!r}, "
                f"got {actual!r}"
            )

    detected = inspection.current_session is not None and inspection.agent is not None
    check("session_detected", True, detected, detected)
    if assertions.agent is not None:
        check(
            "agent",
            assertions.agent,
            inspection.agent,
            inspection.agent == assertions.agent,
        )
    if assertions.session_id is not None:
        actual = inspection.current_session.id if inspection.current_session else None
        check(
            "session_id", assertions.session_id, actual, actual == assertions.session_id
        )
    if assertions.parent_session_id is not None:
        actual = inspection.parent_session.id if inspection.parent_session else None
        check(
            "parent_session_id",
            assertions.parent_session_id,
            actual,
            actual == assertions.parent_session_id,
        )
    if assertions.has_parent is not None:
        if inspection.lineage_status == "unavailable":
            raise SessionValidationError(
                "session assertion has_parent failed: parent evidence is unavailable"
            )
        actual = inspection.parent_session is not None
        check(
            "has_parent", assertions.has_parent, actual, actual == assertions.has_parent
        )
    return {"valid": True, "assertions": checks, "session": inspection.document()}
