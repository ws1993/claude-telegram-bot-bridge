#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LAUNCHER_PATH="$SCRIPT_DIR/bot_launcher.py"
CONDA_ENV_DIR="${CONDA_ENV_DIR:-$SCRIPT_DIR/.conda}"

find_conda() {
    if [[ -n "${CONDA_EXE:-}" && -e "${CONDA_EXE}" ]]; then
        printf '%s\n' "${CONDA_EXE}"
        return
    fi

    if command -v conda >/dev/null 2>&1; then
        printf '%s\n' "conda"
        return
    fi

    echo "Error: conda command not found. Open a shell where conda is available or set CONDA_EXE." >&2
    exit 1
}

if [[ ! -f "$LAUNCHER_PATH" ]]; then
    echo "Error: launcher not found: $LAUNCHER_PATH" >&2
    exit 1
fi

if [[ ! -d "$CONDA_ENV_DIR/conda-meta" ]]; then
    echo "Error: Conda environment not found: $CONDA_ENV_DIR" >&2
    echo "Create it with:" >&2
    echo "  conda create -y -p \"$CONDA_ENV_DIR\" python=3.11" >&2
    echo "Install dependencies with:" >&2
    echo "  conda run -p \"$CONDA_ENV_DIR\" python -m pip install -r \"$SCRIPT_DIR/requirements.txt\"" >&2
    exit 1
fi

CONDA_CMD="$(find_conda)"
exec "$CONDA_CMD" run --no-capture-output -p "$CONDA_ENV_DIR" python "$LAUNCHER_PATH" "$@"
