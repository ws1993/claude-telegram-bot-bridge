#!/usr/bin/env bash

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALLER_PATH="$SCRIPT_DIR/setup_installer.py"

find_conda() {
    if [[ -n "${CONDA_EXE:-}" && -e "${CONDA_EXE}" ]]; then
        printf '%s\n' "${CONDA_EXE}"
        return
    fi

    if command -v conda >/dev/null 2>&1; then
        printf '%s\n' "conda"
        return
    fi

    echo "Error: conda command not found. Install Miniconda or Anaconda and ensure \`conda\` is on PATH." >&2
    exit 1
}

if [[ ! -f "$INSTALLER_PATH" ]]; then
    echo "Error: installer not found: $INSTALLER_PATH" >&2
    exit 1
fi

CONDA_CMD="$(find_conda)"
exec "$CONDA_CMD" run --no-capture-output -n base python "$INSTALLER_PATH" "$@"
