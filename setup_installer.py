from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

SCRIPT_DIR = Path(__file__).resolve().parent
ENV_FILE = SCRIPT_DIR / ".env"
ENV_EXAMPLE = SCRIPT_DIR / ".env.example"
REQ_FILE = SCRIPT_DIR / "requirements.txt"
RAW_CONDA_ENV_DIR = os.environ.get("CONDA_ENV_DIR", str(SCRIPT_DIR / ".conda"))
CONDA_ENV_DIR = Path(RAW_CONDA_ENV_DIR).expanduser()
if not CONDA_ENV_DIR.is_absolute():
    CONDA_ENV_DIR = (SCRIPT_DIR / CONDA_ENV_DIR).resolve()
REQ_HASH_FILE = CONDA_ENV_DIR / ".req_hash"
PYTHON_SPEC = "python=3.11"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Telegram Skill Bot installer")
    parser.add_argument(
        "--silent",
        action="store_true",
        help="Run non-interactively. Requires --token.",
    )
    parser.add_argument("--token", help="Telegram bot token.")
    parser.add_argument(
        "--allowed-users",
        default="",
        help="Comma-separated Telegram user IDs.",
    )
    parser.add_argument("--proxy", default="", help="Optional proxy URL.")
    return parser


def find_conda_command() -> str:
    conda_exe = os.environ.get("CONDA_EXE")
    if conda_exe and Path(conda_exe).exists():
        return conda_exe

    discovered = shutil.which("conda")
    if discovered:
        return discovered

    raise SystemExit(
        "Error: conda command not found. Install Miniconda or Anaconda and ensure `conda` is on PATH."
    )


def run_command(command: list[str], error_message: str) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(error_message)
    return result


def validate_token_format(token: str) -> bool:
    return bool(re.match(r"^[0-9]{8,10}:[A-Za-z0-9_-]{35}$", token))


def validate_user_ids(user_ids: str) -> bool:
    if not user_ids:
        return True
    return bool(re.match(r"^[0-9]+(,[0-9]+)*$", user_ids))


def validate_proxy_url(proxy_url: str) -> bool:
    if not proxy_url:
        return True
    return bool(re.match(r"^https?://\S+$", proxy_url))


def parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values

    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")

    return values


def backup_env_file() -> None:
    if not ENV_FILE.exists():
        return

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    backup_path = ENV_FILE.with_name(f"{ENV_FILE.name}.backup.{timestamp}")
    shutil.copyfile(ENV_FILE, backup_path)
    print(f"Backed up existing .env to {backup_path.name}")


def write_env_file(token: str, allowed_users: str, proxy: str) -> None:
    existing_values = parse_env_file(ENV_FILE)
    backup_env_file()

    lines = [
        "# Telegram Skill Bot Environment Configuration",
        "",
        "# Required: Get your bot token from @BotFather (https://t.me/BotFather)",
        "# Format: 123456789:ABCdefGHIjklMNOpqrsTUVwxyz",
        f"TELEGRAM_BOT_TOKEN={token}",
        "",
        "# Optional: Comma-separated list of allowed Telegram user IDs",
        "# Leave empty to allow all users",
        "# To get your user ID, send /start to @userinfobot",
        (
            f"ALLOWED_USER_IDS={allowed_users}"
            if allowed_users
            else "# ALLOWED_USER_IDS=123456789,987654321"
        ),
        "",
        "# Logging and timeout",
        (
            f"LOG_LEVEL={existing_values['LOG_LEVEL']}"
            if existing_values.get("LOG_LEVEL")
            else "# LOG_LEVEL=INFO"
        ),
        (
            f"CLAUDE_PROCESS_TIMEOUT={existing_values['CLAUDE_PROCESS_TIMEOUT']}"
            if existing_values.get("CLAUDE_PROCESS_TIMEOUT")
            else "# CLAUDE_PROCESS_TIMEOUT=600"
        ),
        "",
        "# Streaming configuration",
        f"DRAFT_UPDATE_MIN_CHARS={existing_values.get('DRAFT_UPDATE_MIN_CHARS', '30')}",
        f"DRAFT_UPDATE_INTERVAL={existing_values.get('DRAFT_UPDATE_INTERVAL', '1.0')}",
        "",
        "# Optional: absolute path to Claude CLI (auto-detected by default)",
        (
            f"CLAUDE_CLI_PATH={existing_values['CLAUDE_CLI_PATH']}"
            if existing_values.get("CLAUDE_CLI_PATH")
            else "# CLAUDE_CLI_PATH=/absolute/path/to/claude"
        ),
        "",
        "# Optional: path to Claude Code settings.json (defaults to ~/.claude/settings.json)",
        (
            f"CLAUDE_SETTINGS_PATH={existing_values['CLAUDE_SETTINGS_PATH']}"
            if existing_values.get("CLAUDE_SETTINGS_PATH")
            else "# CLAUDE_SETTINGS_PATH=/absolute/path/to/settings.json"
        ),
        "",
        "# Optional: OpenAI API key for voice message transcription (Whisper)",
        (
            f"OPENAI_API_KEY={existing_values['OPENAI_API_KEY']}"
            if existing_values.get("OPENAI_API_KEY")
            else "# OPENAI_API_KEY=sk-..."
        ),
        "",
        "# Optional: OpenAI-compatible Whisper endpoint (for non-official providers)",
        (
            f"OPENAI_BASE_URL={existing_values['OPENAI_BASE_URL']}"
            if existing_values.get("OPENAI_BASE_URL")
            else "# OPENAI_BASE_URL=https://your-whisper-endpoint/v1"
        ),
        "",
        "# Optional: Whisper model for transcription",
        (
            f"WHISPER_MODEL={existing_values['WHISPER_MODEL']}"
            if existing_values.get("WHISPER_MODEL")
            else "# WHISPER_MODEL=whisper-1"
        ),
        "",
        "# Optional: Maximum accepted voice message duration in seconds",
        (
            f"MAX_VOICE_DURATION={existing_values['MAX_VOICE_DURATION']}"
            if existing_values.get("MAX_VOICE_DURATION")
            else "# MAX_VOICE_DURATION=300"
        ),
        "",
        "# Optional: custom ffmpeg binary path (defaults to ffmpeg in PATH)",
        (
            f"FFMPEG_PATH={existing_values['FFMPEG_PATH']}"
            if existing_values.get("FFMPEG_PATH")
            else "# FFMPEG_PATH=/absolute/path/to/ffmpeg"
        ),
        "",
        "# Network proxy (optional): start scripts will auto-configure proxy env vars",
        f"PROXY_URL={proxy}" if proxy else "# PROXY_URL=http://127.0.0.1:7890",
        "",
    ]
    ENV_FILE.write_text("\n".join(lines), encoding="utf-8")
    print(f"Saved configuration to {ENV_FILE}")


def read_existing_values() -> tuple[str, str, str]:
    values = parse_env_file(ENV_FILE)
    return (
        values.get("TELEGRAM_BOT_TOKEN", ""),
        values.get("ALLOWED_USER_IDS", ""),
        values.get("PROXY_URL", ""),
    )


def prompt_text(prompt: str, default: str = "") -> str:
    if default:
        value = input(f"{prompt} [{default}]: ").strip()
        return value or default
    return input(f"{prompt}: ").strip()


def prompt_configuration() -> tuple[str, str, str]:
    existing_token, existing_users, existing_proxy = read_existing_values()
    if existing_token and existing_token != "your_bot_token_here":
        print("An existing .env configuration was found.")
        keep_existing = input("Keep the current configuration? [Y/n]: ").strip().lower()
        if keep_existing not in {"n", "no"}:
            return existing_token, existing_users, existing_proxy

    while True:
        token = prompt_text("Enter your bot token", existing_token)
        if validate_token_format(token):
            break
        print("Invalid token format. Expected: 123456789:ABCdefGHIjklMNOpqrsTUVwxyz")

    while True:
        allowed_users = prompt_text(
            "Enter allowed user IDs (comma-separated, leave empty to allow all)",
            existing_users,
        )
        if validate_user_ids(allowed_users):
            break
        print("Invalid user list. Expected: 123456789,987654321")

    while True:
        proxy = prompt_text(
            "Enter proxy URL (leave empty if not needed)",
            existing_proxy,
        )
        if validate_proxy_url(proxy):
            break
        print("Invalid proxy URL. Expected: http://127.0.0.1:7890")

    return token, allowed_users, proxy


def resolve_configuration(args: argparse.Namespace) -> tuple[str, str, str]:
    if args.silent:
        if not args.token:
            raise SystemExit("Error: --token is required in silent mode.")
        if not validate_token_format(args.token):
            raise SystemExit("Error: invalid --token format.")
        if not validate_user_ids(args.allowed_users):
            raise SystemExit("Error: invalid --allowed-users format.")
        if not validate_proxy_url(args.proxy):
            raise SystemExit("Error: invalid --proxy format.")
        return args.token, args.allowed_users, args.proxy

    return prompt_configuration()


def check_conda(conda_cmd: str) -> None:
    print("Checking conda...")
    run_command([conda_cmd, "--version"], "Error: failed to execute conda.")


def check_claude_cli() -> None:
    print("Checking Claude CLI...")
    configured_cli = os.environ.get("CLAUDE_CLI_PATH")
    if not configured_cli:
        configured_cli = parse_env_file(ENV_FILE).get("CLAUDE_CLI_PATH", "")
    if configured_cli and Path(configured_cli).exists():
        return

    if shutil.which("claude"):
        return

    raise SystemExit(
        "Error: claude command not found. Install it first, or set CLAUDE_CLI_PATH."
    )


def check_optional_dependencies() -> None:
    if shutil.which("git"):
        print("Optional dependency check: git found.")
    else:
        print("Optional dependency check: git not found (recommended, but not required).")


def ensure_conda_env(conda_cmd: str) -> None:
    conda_meta = CONDA_ENV_DIR / "conda-meta"
    if conda_meta.exists():
        print(f"Using existing conda environment: {CONDA_ENV_DIR}")
        return

    print(f"Creating project conda environment: {CONDA_ENV_DIR}")
    run_command(
        [conda_cmd, "create", "-y", "-p", str(CONDA_ENV_DIR), PYTHON_SPEC, "pip"],
        "Error: failed to create the conda environment.",
    )


def requirements_hash() -> str:
    return hashlib.md5(REQ_FILE.read_bytes()).hexdigest()


def install_dependencies(conda_cmd: str) -> None:
    current_hash = requirements_hash()
    existing_hash = ""
    if REQ_HASH_FILE.exists():
        existing_hash = REQ_HASH_FILE.read_text(encoding="utf-8").strip()

    if existing_hash == current_hash:
        print("requirements.txt unchanged. Skipping dependency installation.")
        return

    print("Installing Python dependencies...")
    run_command(
        [
            conda_cmd,
            "run",
            "--no-capture-output",
            "-p",
            str(CONDA_ENV_DIR),
            "python",
            "-m",
            "pip",
            "install",
            "--upgrade",
            "pip",
        ],
        "Error: failed to upgrade pip in the conda environment.",
    )
    run_command(
        [
            conda_cmd,
            "run",
            "--no-capture-output",
            "-p",
            str(CONDA_ENV_DIR),
            "python",
            "-m",
            "pip",
            "install",
            "-r",
            str(REQ_FILE),
        ],
        "Error: failed to install Python dependencies.",
    )
    REQ_HASH_FILE.write_text(current_hash, encoding="utf-8")
    print("Dependencies installed.")


def print_completion() -> None:
    print("")
    print("Installation complete.")
    print("")
    print("Linux/macOS:")
    print("  ./start.sh --path /path/to/project")
    print("")
    print("Windows PowerShell:")
    print(r"  .\start.ps1 --path E:\path\to\project")
    print("")
    print("Windows CMD:")
    print(r"  start.bat --path E:\path\to\project")


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)

    conda_cmd = find_conda_command()
    check_conda(conda_cmd)
    check_claude_cli()
    check_optional_dependencies()

    token, allowed_users, proxy = resolve_configuration(args)
    write_env_file(token, allowed_users, proxy)

    ensure_conda_env(conda_cmd)
    install_dependencies(conda_cmd)
    print_completion()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
