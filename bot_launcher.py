from __future__ import annotations

import argparse
import atexit
import hashlib
import importlib.machinery
import os
import re
import runpy
import shutil
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ENV_TEMPLATE_FILE = SCRIPT_DIR / ".env.example"
GLOBAL_ENV_FILE = SCRIPT_DIR / ".env"
LOG_RETENTION_DAYS = 14
CLEANUP_INTERVAL_SECONDS = 24 * 60 * 60
MAX_RAPID_CRASHES = 5
RAPID_CRASH_WINDOW = 60
RESTART_DELAY = 3

ACTIVE_BOT_PROCESS: subprocess.Popen[str] | None = None
ACTIVE_PID_FILE: Path | None = None
ACTIVE_TOKEN_LOCK_FILE: Path | None = None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Telegram Skill Bot launcher",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python bot_launcher.py --path /path/to/project\n"
            "  python bot_launcher.py --path /path/to/project --debug\n"
            "  python bot_launcher.py --path /path/to/project -d\n"
            "  python bot_launcher.py --path /path/to/project --status\n"
        ),
    )
    parser.add_argument("path", nargs="?", help="Project path")
    parser.add_argument("--path", dest="path_opt", help="Project path")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    parser.add_argument(
        "-d", "--daemon", action="store_true", help="Run in background mode"
    )
    parser.add_argument(
        "--status", action="store_true", help="Show whether the bot is running"
    )
    parser.add_argument("--stop", action="store_true", help="Stop the running bot")
    parser.add_argument(
        "--install",
        action="store_true",
        help="Install as a macOS launchd startup service",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove the macOS launchd startup service",
    )
    parser.add_argument(
        "--_daemon_child",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--_run_bot",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    return parser


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(argv)

    action_flags = [args.status, args.stop, args.install, args.uninstall]
    if sum(1 for flag in action_flags if flag) > 1:
        parser.error("Only one of --status, --stop, --install, --uninstall may be used.")

    return args


def resolve_project_root(path_value: str | None) -> Path:
    raw_path = path_value or os.environ.get("PROJECT_ROOT")
    if not raw_path:
        raise SystemExit(
            "Error: Please specify project path via argument or PROJECT_ROOT environment variable."
        )

    project_root = Path(raw_path).expanduser()
    if not project_root.exists():
        raise SystemExit(f"Error: Project path does not exist: {raw_path}")

    return project_root.resolve()


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "project"


def project_paths(project_root: Path) -> dict[str, Path]:
    bot_data_dir = project_root / ".telegram_bot"
    logs_dir = bot_data_dir / "logs"
    return {
        "bot_data_dir": bot_data_dir,
        "logs_dir": logs_dir,
        "pid_file": bot_data_dir / "bot.pid",
        "env_file": bot_data_dir / ".env",
        "cleanup_marker": bot_data_dir / ".last_cleanup",
    }


def read_env_value(key: str, env_file: Path) -> str:
    if not env_file.exists():
        return ""

    prefix = f"{key}="
    value = ""
    for line in env_file.read_text(encoding="utf-8").splitlines():
        if line.startswith(prefix):
            value = line[len(prefix) :].strip()

    return value.strip().strip('"').strip("'")


def write_env_value(env_file: Path, key: str, value: str) -> None:
    lines: list[str] = []
    if env_file.exists():
        lines = env_file.read_text(encoding="utf-8").splitlines()

    prefix = f"{key}="
    replaced = False
    for index, line in enumerate(lines):
        if line.startswith(prefix):
            lines[index] = f"{prefix}{value}"
            replaced = True

    if not replaced:
        if lines and lines[-1] != "":
            lines.append("")
        lines.append(f"{prefix}{value}")

    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")


def is_valid_token(token: str) -> bool:
    return bool(token and token != "your_bot_token_here")


def read_env_with_fallback(key: str, env_file: Path) -> str:
    value = read_env_value(key, env_file)
    if value:
        return value
    return read_env_value(key, GLOBAL_ENV_FILE)


def ensure_project_env(env_file: Path) -> None:
    if not env_file.exists():
        if not ENV_TEMPLATE_FILE.exists():
            raise SystemExit(f"Error: config template not found: {ENV_TEMPLATE_FILE}")

        env_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ENV_TEMPLATE_FILE, env_file)
        print(f"Created config file: {env_file}")

    bot_token = read_env_with_fallback("TELEGRAM_BOT_TOKEN", env_file)
    if is_valid_token(bot_token):
        return

    print("")
    print("TELEGRAM_BOT_TOKEN is not configured.")
    print("Create a bot with @BotFather and set TELEGRAM_BOT_TOKEN in the project .env.")
    print("")

    if sys.stdin.isatty():
        input_token = input("Enter Bot Token: ").strip()
        if not input_token:
            raise SystemExit("Error: Token cannot be empty.")
        write_env_value(env_file, "TELEGRAM_BOT_TOKEN", input_token)
        print(f"Saved token to {env_file}")
        return

    raise SystemExit(f"Please edit {env_file} and set TELEGRAM_BOT_TOKEN.")


def load_optional_env(env_file: Path) -> None:
    env_cli = read_env_with_fallback("CLAUDE_CLI_PATH", env_file)
    if env_cli and not os.environ.get("CLAUDE_CLI_PATH"):
        os.environ["CLAUDE_CLI_PATH"] = env_cli

    proxy_url = read_env_with_fallback("PROXY_URL", env_file)
    if proxy_url:
        os.environ["http_proxy"] = proxy_url
        os.environ["https_proxy"] = proxy_url
        os.environ["all_proxy"] = proxy_url
        os.environ["HTTP_PROXY"] = proxy_url
        os.environ["HTTPS_PROXY"] = proxy_url
        os.environ["ALL_PROXY"] = proxy_url
        no_proxy_value = (
            "localhost,127.0.0.1,192.168.0.0/16,10.0.0.0/8,172.16.0.0/12"
        )
        os.environ["no_proxy"] = no_proxy_value
        os.environ["NO_PROXY"] = no_proxy_value
        print(f"Proxy configured: {proxy_url}")


def maybe_setup_claude_cli() -> None:
    cli_path = os.environ.get("CLAUDE_CLI_PATH")
    if cli_path:
        print(f"Using CLAUDE_CLI_PATH: {cli_path}")
        return

    discovered = shutil.which("claude")
    if discovered:
        print(f"Using Claude CLI from PATH: {discovered}")
        return

    raise SystemExit(
        "Error: claude command not found. Install Claude CLI or set CLAUDE_CLI_PATH."
    )


def read_pid(pid_file: Path) -> int | None:
    if not pid_file.exists():
        return None

    raw_value = pid_file.read_text(encoding="utf-8").strip()
    if not raw_value:
        return None

    try:
        return int(raw_value)
    except ValueError:
        return None


def process_exists(pid: int | None) -> bool:
    if not pid:
        return False

    if sys.platform == "win32":
        import ctypes

        access = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(access, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        return False

    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def cleanup_file(path: Path | None) -> None:
    if path and path.exists():
        path.unlink(missing_ok=True)


def stop_process(pid: int) -> None:
    if sys.platform == "win32":
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return

        deadline = time.time() + 10
        while time.time() < deadline:
            if not process_exists(pid):
                return
            time.sleep(0.5)

        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return

    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return

    deadline = time.time() + 10
    while time.time() < deadline:
        if not process_exists(pid):
            return
        time.sleep(0.5)

    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        return


def cleanup_active_state() -> None:
    global ACTIVE_BOT_PROCESS

    if ACTIVE_BOT_PROCESS and ACTIVE_BOT_PROCESS.poll() is None:
        try:
            ACTIVE_BOT_PROCESS.terminate()
            ACTIVE_BOT_PROCESS.wait(timeout=5)
        except Exception:
            try:
                ACTIVE_BOT_PROCESS.kill()
            except Exception:
                pass

    ACTIVE_BOT_PROCESS = None
    cleanup_file(ACTIVE_PID_FILE)
    cleanup_file(ACTIVE_TOKEN_LOCK_FILE)


def register_signal_handlers() -> None:
    def handle_signal(signum: int, _frame: object) -> None:
        raise SystemExit(143 if signum == getattr(signal, "SIGTERM", None) else 130)

    signal.signal(signal.SIGINT, handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_signal)


def cleanup_logs(paths: dict[str, Path]) -> None:
    logs_dir = paths["logs_dir"]
    marker = paths["cleanup_marker"]
    logs_dir.mkdir(parents=True, exist_ok=True)

    should_cleanup = True
    if marker.exists():
        should_cleanup = (time.time() - marker.stat().st_mtime) > CLEANUP_INTERVAL_SECONDS

    if not should_cleanup:
        return

    cutoff = time.time() - (LOG_RETENTION_DAYS * 24 * 60 * 60)
    for log_file in logs_dir.glob("*.log"):
        try:
            if log_file.stat().st_mtime < cutoff:
                log_file.unlink()
        except OSError:
            continue

    marker.touch()


def build_token_lock_file(env_file: Path) -> Path:
    raw_token = read_env_with_fallback("TELEGRAM_BOT_TOKEN", env_file)
    token_hash = hashlib.md5(raw_token.encode("utf-8")).hexdigest()
    token_lock_dir = Path.home() / ".telegram-bot-locks"
    token_lock_dir.mkdir(parents=True, exist_ok=True)
    return token_lock_dir / f"{token_hash}.pid"


def maybe_build_token_lock_file(env_file: Path) -> Path | None:
    raw_token = read_env_with_fallback("TELEGRAM_BOT_TOKEN", env_file)
    if not is_valid_token(raw_token):
        return None
    return build_token_lock_file(env_file)


def is_token_locked(token_lock_file: Path) -> bool:
    pid = read_pid(token_lock_file)
    return process_exists(pid)


def cleanup_stale_lock(token_lock_file: Path) -> None:
    pid = read_pid(token_lock_file)
    if pid and process_exists(pid):
        return
    cleanup_file(token_lock_file)


def make_child_env(project_root: Path, debug: bool) -> dict[str, str]:
    env = os.environ.copy()
    env["PROJECT_ROOT"] = str(project_root)
    env["PYTHONUNBUFFERED"] = "1"
    if debug:
        env["BOT_DEBUG"] = "1"
        env["LOG_LEVEL"] = "DEBUG"
    return env


def launcher_command(project_root: Path, debug: bool, daemon_child: bool) -> list[str]:
    command = [sys.executable, str(SCRIPT_DIR / "bot_launcher.py"), "--path", str(project_root)]
    if debug:
        command.append("--debug")
    if daemon_child:
        command.append("--_daemon_child")
    return command


def bot_command(project_root: Path, debug: bool) -> list[str]:
    command = [
        sys.executable,
        str(SCRIPT_DIR / "bot_launcher.py"),
        "--path",
        str(project_root),
        "--_run_bot",
    ]
    if debug:
        command.append("--debug")
    return command


def spawn_background_process(
    command: list[str], env: dict[str, str], log_file: Path
) -> subprocess.Popen[str]:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    stream = log_file.open("a", encoding="utf-8")
    try:
        kwargs: dict[str, object] = {
            "cwd": str(SCRIPT_DIR),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": stream,
            "stderr": stream,
        }

        if sys.platform == "win32":
            creation_flags = (
                subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
            )
            kwargs["creationflags"] = creation_flags
        else:
            kwargs["start_new_session"] = True

        process = subprocess.Popen(command, **kwargs)
    finally:
        stream.close()

    return process


def do_status(paths: dict[str, Path]) -> int:
    pid = read_pid(paths["pid_file"])
    if not pid:
        print("Bot is not running (no PID file).")
        return 0

    if process_exists(pid):
        print(f"Bot is running (PID: {pid}).")
        return 0

    print(f"Bot is not running (stale PID: {pid}).")
    cleanup_file(paths["pid_file"])
    return 0


def do_stop(paths: dict[str, Path], token_lock_file: Path | None) -> int:
    pid = read_pid(paths["pid_file"])
    if not pid:
        print("Bot is not running.")
        cleanup_file(token_lock_file)
        return 0

    if process_exists(pid):
        print(f"Stopping bot (PID: {pid})...")
        stop_process(pid)
        print("Bot stopped.")
    else:
        print(f"PID {pid} is stale. Cleaning up state.")

    cleanup_file(paths["pid_file"])
    cleanup_file(token_lock_file)
    return 0


def do_install(project_root: Path, paths: dict[str, Path], debug: bool) -> int:
    if sys.platform != "darwin":
        print("Error: --install is only supported on macOS.")
        return 1

    env_file = paths["env_file"]
    ensure_project_env(env_file)
    token_lock_file = build_token_lock_file(env_file)
    cleanup_stale_lock(token_lock_file)

    if process_exists(read_pid(paths["pid_file"])):
        print("Error: Bot is already running. Stop it before installing launchd.")
        return 1

    if is_token_locked(token_lock_file):
        print("Error: Another instance is already using the same bot token.")
        return 1

    logs_dir = paths["logs_dir"]
    logs_dir.mkdir(parents=True, exist_ok=True)

    project_slug = slugify(project_root.name)
    plist_label = f"com.telegram-skill-bot.{project_slug}"
    plist_file = Path.home() / "Library" / "LaunchAgents" / f"{plist_label}.plist"
    plist_file.parent.mkdir(parents=True, exist_ok=True)

    launch_args = [
        "/bin/bash",
        "-l",
        str(SCRIPT_DIR / "start.sh"),
        "--path",
        str(project_root),
        "--_daemon_child",
    ]
    if debug:
        launch_args.append("--debug")

    plist_contents = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>{plist_label}</string>
    <key>ProgramArguments</key>
    <array>
        {''.join(f'<string>{value}</string>' for value in launch_args)}
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <false/>
    <key>StandardOutPath</key>
    <string>{logs_dir / "launchd_stdout.log"}</string>
    <key>StandardErrorPath</key>
    <string>{logs_dir / "launchd_stderr.log"}</string>
    <key>WorkingDirectory</key>
    <string>{SCRIPT_DIR}</string>
</dict>
</plist>
"""
    plist_file.write_text(plist_contents, encoding="utf-8")

    uid = os.getuid()
    subprocess.run(
        ["launchctl", "bootout", f"gui/{uid}/{plist_label}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )

    bootstrap = subprocess.run(
        ["launchctl", "bootstrap", f"gui/{uid}", str(plist_file)],
        check=False,
    )
    if bootstrap.returncode == 0:
        print(f"Installed launchd service: {plist_file}")
        return 0

    legacy = subprocess.run(["launchctl", "load", "-w", str(plist_file)], check=False)
    if legacy.returncode == 0:
        print(f"Installed launchd service: {plist_file}")
        return 0

    print("Error: launchctl failed to install the startup service.")
    return 1


def do_uninstall(project_root: Path) -> int:
    if sys.platform != "darwin":
        print("Error: --uninstall is only supported on macOS.")
        return 1

    project_slug = slugify(project_root.name)
    plist_label = f"com.telegram-skill-bot.{project_slug}"
    plist_file = Path.home() / "Library" / "LaunchAgents" / f"{plist_label}.plist"

    if not plist_file.exists():
        print("Startup service is not installed.")
        return 0

    uid = os.getuid()
    subprocess.run(
        ["launchctl", "bootout", f"gui/{uid}/{plist_label}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    subprocess.run(
        ["launchctl", "unload", str(plist_file)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    plist_file.unlink(missing_ok=True)
    print(f"Removed launchd service: {plist_file}")
    return 0


def bootstrap_package_alias() -> None:
    if "telegram_bot" in sys.modules:
        return

    package = types.ModuleType("telegram_bot")
    package.__file__ = str(SCRIPT_DIR / "__init__.py")
    package.__package__ = "telegram_bot"
    package.__path__ = [str(SCRIPT_DIR)]
    package.__spec__ = importlib.machinery.ModuleSpec(
        "telegram_bot", loader=None, is_package=True
    )
    package.__spec__.submodule_search_locations = [str(SCRIPT_DIR)]
    sys.modules["telegram_bot"] = package


def run_bot_process(project_root: Path, debug: bool) -> int:
    os.chdir(SCRIPT_DIR)
    os.environ["PROJECT_ROOT"] = str(project_root)
    if debug:
        os.environ["BOT_DEBUG"] = "1"
        os.environ["LOG_LEVEL"] = "DEBUG"

    bootstrap_package_alias()

    original_argv = sys.argv[:]
    try:
        sys.argv = [str(SCRIPT_DIR / "__main__.py"), "--path", str(project_root)]
        if debug:
            sys.argv.append("--debug")
        runpy.run_path(str(SCRIPT_DIR / "__main__.py"), run_name="__main__")
    finally:
        sys.argv = original_argv

    return 0


def run_foreground(project_root: Path, paths: dict[str, Path], debug: bool) -> int:
    global ACTIVE_BOT_PROCESS
    global ACTIVE_PID_FILE
    global ACTIVE_TOKEN_LOCK_FILE

    env_file = paths["env_file"]
    ensure_project_env(env_file)
    load_optional_env(env_file)
    maybe_setup_claude_cli()

    token_lock_file = build_token_lock_file(env_file)
    cleanup_stale_lock(token_lock_file)

    if is_token_locked(token_lock_file):
        lock_pid = read_pid(token_lock_file)
        print(f"Error: Another instance is already using the same bot token (PID: {lock_pid}).")
        return 1

    paths["bot_data_dir"].mkdir(parents=True, exist_ok=True)
    paths["logs_dir"].mkdir(parents=True, exist_ok=True)
    paths["pid_file"].write_text(str(os.getpid()), encoding="utf-8")
    token_lock_file.write_text(str(os.getpid()), encoding="utf-8")

    ACTIVE_PID_FILE = paths["pid_file"]
    ACTIVE_TOKEN_LOCK_FILE = token_lock_file
    atexit.register(cleanup_active_state)
    register_signal_handlers()

    cleanup_logs(paths)

    rapid_crash_count = 0
    while True:
        start_time = time.time()
        ACTIVE_BOT_PROCESS = subprocess.Popen(
            bot_command(project_root, debug),
            cwd=str(SCRIPT_DIR),
            env=make_child_env(project_root, debug),
        )
        exit_code = ACTIVE_BOT_PROCESS.wait()
        ACTIVE_BOT_PROCESS = None
        uptime = time.time() - start_time

        if exit_code == 0:
            print("Bot exited normally.")
            return 0

        crash_log = paths["logs_dir"] / f"crash_{time.strftime('%Y%m%d_%H%M%S')}.log"
        crash_log.write_text(
            "\n".join(
                [
                    "=== Bot crashed ===",
                    f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
                    f"Exit code: {exit_code}",
                    f"Uptime: {int(uptime)} seconds",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        print(f"Bot crashed with exit code {exit_code}. Log: {crash_log}")

        if uptime < RAPID_CRASH_WINDOW:
            rapid_crash_count += 1
            print(f"Rapid crash detected ({rapid_crash_count}/{MAX_RAPID_CRASHES}).")
            if rapid_crash_count >= MAX_RAPID_CRASHES:
                print("Rapid crash limit reached. Stopping restart loop.")
                return 1
        else:
            rapid_crash_count = 0

        print(f"Restarting in {RESTART_DELAY} seconds...")
        time.sleep(RESTART_DELAY)


def run_daemon(project_root: Path, paths: dict[str, Path], debug: bool) -> int:
    env_file = paths["env_file"]
    ensure_project_env(env_file)
    load_optional_env(env_file)
    maybe_setup_claude_cli()

    token_lock_file = build_token_lock_file(env_file)
    cleanup_stale_lock(token_lock_file)

    paths["bot_data_dir"].mkdir(parents=True, exist_ok=True)
    paths["logs_dir"].mkdir(parents=True, exist_ok=True)

    if process_exists(read_pid(paths["pid_file"])):
        current_pid = read_pid(paths["pid_file"])
        print(f"Error: Bot is already running (PID: {current_pid}).")
        return 1

    if is_token_locked(token_lock_file):
        lock_pid = read_pid(token_lock_file)
        print(f"Error: Another instance is already using the same bot token (PID: {lock_pid}).")
        return 1

    daemon_log = paths["logs_dir"] / "bot_stdout.log"
    daemon_process = spawn_background_process(
        launcher_command(project_root, debug, daemon_child=True),
        make_child_env(project_root, debug),
        daemon_log,
    )
    paths["pid_file"].write_text(str(daemon_process.pid), encoding="utf-8")
    print(f"Bot started in background (PID: {daemon_process.pid}).")
    print(f"Log file: {daemon_log}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        build_parser().print_help()
        return 0

    args = parse_args(argv)

    project_root = resolve_project_root(args.path_opt or args.path)
    paths = project_paths(project_root)

    if args._run_bot:
        return run_bot_process(project_root, args.debug)

    if args.status:
        return do_status(paths)

    token_lock_file: Path | None = None
    if paths["env_file"].exists() or GLOBAL_ENV_FILE.exists():
        token_lock_file = maybe_build_token_lock_file(paths["env_file"])
        if token_lock_file is not None:
            cleanup_stale_lock(token_lock_file)

    if args.stop:
        return do_stop(paths, token_lock_file)

    if args.install:
        return do_install(project_root, paths, args.debug)

    if args.uninstall:
        return do_uninstall(project_root)

    if args.daemon and not args._daemon_child:
        return run_daemon(project_root, paths, args.debug)

    return run_foreground(project_root, paths, args.debug)


if __name__ == "__main__":
    raise SystemExit(main())
