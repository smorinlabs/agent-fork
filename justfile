# agent-fork dev tasks — `make check` verifies environment deps first.

default:
    @just --list

# Format code
fmt:
    uv run ruff format

# Check formatting without modifying
fmt-check:
    uv run ruff format --check

# Lint
lint:
    uv run ruff check

# Lint with autofix
lint-fix:
    uv run ruff check --fix

# Typecheck
typecheck:
    uv run ty check

# Run hermetic tests; real-agent and unrestricted signal gates are explicit
test:
    uv run pytest -n auto -m "not requires_real_cli and not requires_process_group_signals"

# Run host-managed real-agent tests after identity, auth, state, and network preflights
test-live:
    uv run python scripts/check_live_tests.py
    uv run pytest -m requires_real_cli

# Run ITA compatibility coverage with system Git and Flox GNU Git
test-git-matrix:
    bash scripts/check_git_matrix.sh

# Benchmark fork wall-clock with a 50k-object submodule versus none (no gate)
measure-clone-cost:
    #!/usr/bin/env bash
    set -euo pipefail
    idx="${GIT_CONFIG_COUNT:-0}"
    export "GIT_CONFIG_KEY_${idx}=maintenance.auto"
    export "GIT_CONFIG_VALUE_${idx}=false"
    export GIT_CONFIG_COUNT="$((idx + 1))"
    bash scripts/measure_clone_cost.sh

# Run rollback signal tests in an unrestricted process environment
test-signals:
    uv run pytest -m requires_process_group_signals

# Validate TEST-MATRIX.md against the collected stub tree
check-matrix:
    uv run python scripts/check_matrix.py

# Fail on unknown markers, import errors, syntax errors, or other collection drift
strict-collect:
    uv run pytest --collect-only -q

# Run blocking CLI contract fixtures
test-cli:
    uv run pytest -n auto tests/cli -q

# Build a wheel, install it into a disposable venv, and smoke-test the entry point
clean-install:
    bash scripts/check_clean_install.sh

# Bump the version everywhere: part = major | minor | patch | an explicit X.Y.Z
bump part:
    #!/usr/bin/env bash
    set -euo pipefail
    case "{{part}}" in
      major|minor|patch) uv version --bump "{{part}}" ;;
      *)                 uv version "{{part}}" ;;
    esac
    uv run python scripts/sync_versions.py
    git diff --stat

# Verify every version site matches pyproject.toml
version-check:
    uv run python scripts/sync_versions.py --check

# Check format, lint, typecheck, version sync, and hermetic tests
all: fmt-check lint typecheck version-check test

# Run local CI parity checks for the current OS (override via LOCAL_CI_OS_OVERRIDE=Linux|Darwin; pass --dry-run to preview)
[group('workflow')]
[positional-arguments]
ci-local *args:
    #!/usr/bin/env bash
    set -euo pipefail
    export UV_LOCKED=1
    dry_run=0
    for arg in "$@"; do
        case "$arg" in
            --dry-run) dry_run=1 ;;
            *) echo "Unknown option for ci-local: $arg (supported: --dry-run)" >&2; exit 2 ;;
        esac
    done
    raw_os="${LOCAL_CI_OS_OVERRIDE:-$(uname -s)}"
    case "$raw_os" in
        Darwin|darwin|macOS|macos) target_os="macos" ;;
        Linux|linux)               target_os="linux" ;;
        *) echo "Unsupported OS for ci-local: ${raw_os}" >&2; exit 1 ;;
    esac
    echo "[ci-local] target_os=${target_os}"
    if [ "$dry_run" -eq 0 ]; then
        command -v uv >/dev/null 2>&1 || { echo "Missing prerequisite 'uv'. Install via: brew install uv" >&2; exit 1; }
    fi
    if [ "$target_os" = "linux" ]; then
        if [ "$dry_run" -eq 0 ]; then
            for sh in zsh fish; do
                if ! command -v "$sh" >/dev/null 2>&1; then
                    echo "[ci-local] WARN: '${sh}' not found — ${sh} completion syntax checks will be skipped (reduced coverage vs CI)" >&2
                fi
            done
        fi
        steps=(check-matrix strict-collect fmt-check lint typecheck version-check test test-signals clean-install test-cli)
    else
        if [ "$dry_run" -eq 0 ]; then
            command -v flox >/dev/null 2>&1 || { echo "Missing prerequisite 'flox' (required for test-git-matrix). Install via: brew install --cask flox" >&2; exit 1; }
        fi
        echo "[ci-local] SKIP (Linux-only CI jobs): check-matrix strict-collect test-signals clean-install test-cli"
        steps=(fmt-check lint typecheck version-check test test-git-matrix measure-clone-cost)
    fi
    for step in "${steps[@]}"; do
        echo "[ci-local] -> just ${step}"
        if [ "$dry_run" -eq 0 ]; then
            just "$step"
        fi
    done
