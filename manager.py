
import os
import sys
import json
import time
import logging
import subprocess

from pathlib import Path
from datetime import datetime

from prompt_toolkit import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, HSplit, Window, Dimension
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.widgets import TextArea
from prompt_toolkit.styles import Style


# ==========================================
# CONFIGURATION
# ==========================================

ROOT_DIR = Path(__file__).resolve().parent.parent
MANAGER_DIR = Path(__file__).resolve().parent
LOG_DIR = ROOT_DIR / "logs"
WORKSPACE_FILE = ROOT_DIR / "JHP-Bots.code-workspace"

LOG_DIR.mkdir(parents=True, exist_ok=True)

REFRESH_INTERVAL = 0.5
MAX_ACTIVITY_LINES = 10

BOTS = {}
RUNNING_BOTS = {}
BOT_STATES = {}
ACTIVITY = []

APP = None
SHUTTING_DOWN = False


# ==========================================
# LOGGING
# ==========================================

logging.basicConfig(
    filename=LOG_DIR / "manager.log",
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("JHPManager")


# ==========================================
# ACTIVITY
# ==========================================

def add_activity(message):

    timestamp = datetime.now().strftime("%H:%M:%S")

    ACTIVITY.append((timestamp, str(message)))

    while len(ACTIVITY) > MAX_ACTIVITY_LINES:
        ACTIVITY.pop(0)

    logger.info(message)

    if APP:
        APP.invalidate()


# ==========================================
# BOT DISCOVERY
# ==========================================

def scan_bots():

    discovered = {}

    for folder in ROOT_DIR.iterdir():

        if not folder.is_dir():
            continue

        if folder.name.lower() in ("manager", "logs"):
            continue

        main_file = folder / "main.py"

        if main_file.exists():

            bot_id = folder.name.lower()

            discovered[bot_id] = {
                "name": folder.name,
                "folder": folder,
                "main": main_file,
            }

    BOTS.clear()
    BOTS.update(discovered)

    for bot_id in BOTS:

        if bot_id not in BOT_STATES:

            BOT_STATES[bot_id] = {
                "status": "OFFLINE",
                "details": "Ready",
                "started_at": None,
            }

    for bot_id in list(BOT_STATES):

        if bot_id not in BOTS and bot_id not in RUNNING_BOTS:
            del BOT_STATES[bot_id]

    add_activity(
        f"Discovery completed. Found {len(BOTS)} bot(s)."
    )


# ==========================================
# VIRTUAL ENVIRONMENT PATHS
# ==========================================

def get_environment_paths(folder):

    env_folder = folder / f"{folder.name.lower()}-venv"

    if os.name == "nt":
        python_exe = env_folder / "Scripts" / "python.exe"
    else:
        python_exe = env_folder / "bin" / "python"

    return env_folder, python_exe


def get_bot_python(bot):

    """Return only the bot's explicitly named virtual environment Python."""

    folder = bot["folder"]
    _, python_exe = get_environment_paths(folder)

    if python_exe.exists():
        return python_exe

    return None


# ==========================================
# VS CODE CONFIGURATION
# ==========================================

def configure_vscode(folder, python_exe):

    vscode_folder = folder / ".vscode"
    vscode_folder.mkdir(parents=True, exist_ok=True)

    settings_file = vscode_folder / "settings.json"

    relative_python = os.path.relpath(
        python_exe,
        folder
    ).replace("\\", "/")

    settings = {
        "python.defaultInterpreterPath": (
            "${workspaceFolder}/" + relative_python
        )
    }

    with open(settings_file, "w", encoding="utf-8") as file:
        json.dump(settings, file, indent=4)

    add_activity(
        f"VS Code interpreter configured for {folder.name}."
    )

    return settings_file


# ==========================================
# WORKSPACE CONFIGURATION
# ==========================================

def update_workspace():

    folders = []

    # Always include Manager.

    folders.append({
        "path": "./manager"
    })

    # Include every discovered bot.

    for bot in BOTS.values():

        folder = bot["folder"]

        relative_path = os.path.relpath(
            folder,
            ROOT_DIR
        ).replace("\\", "/")

        folders.append({
            "path": "./" + relative_path
        })

    workspace = {
        "folders": folders,
        "settings": {}
    }

    with open(WORKSPACE_FILE, "w", encoding="utf-8") as file:
        json.dump(workspace, file, indent=4)

    add_activity(
        "VS Code workspace updated."
    )


# ==========================================
# ENVIRONMENT PROVISIONING
# ==========================================

def provision_environment(name, folder):

    add_activity(f"Provisioning {name}...")

    env_folder, python_exe = get_environment_paths(folder)

    try:

        # CREATE VIRTUAL ENVIRONMENT

        if not python_exe.exists():

            add_activity(
                f"Creating {name} virtual environment..."
            )

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "venv",
                    str(env_folder)
                ],
                capture_output=True,
                text=True,
                timeout=180
            )

            if result.returncode != 0:

                raise RuntimeError(
                    result.stderr[-1500:]
                    or "Virtual environment creation failed."
                )

        else:

            add_activity(
                f"{name} virtual environment already exists."
            )

        if not python_exe.exists():

            raise RuntimeError(
                "Python executable was not created."
            )

        # INSTALL REQUIREMENTS

        requirements_file = folder / "requirements.txt"

        if requirements_file.exists():

            add_activity(
                f"Installing {name} dependencies..."
            )

            result = subprocess.run(
                [
                    str(python_exe),
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "-r",
                    str(requirements_file)
                ],
                capture_output=True,
                text=True,
                timeout=600
            )

            if result.returncode != 0:

                raise RuntimeError(
                    result.stderr[-2000:]
                    or "Dependency installation failed."
                )

        else:

            add_activity(
                f"{name} has no requirements.txt. Skipping dependencies."
            )

        # CONFIGURE VS CODE

        configure_vscode(folder, python_exe)

        add_activity(
            f"{name} provisioning completed successfully."
        )

        return True

    except Exception as error:

        add_activity(
            f"PROVISIONING ERROR - {name}: {error}"
        )

        logger.exception(
            "Provisioning failed for %s",
            name
        )

        return False


# ==========================================
# MANAGER SETUP
# ==========================================

def setup_manager():

    add_activity("Checking Manager environment...")

    success = provision_environment(
        "Manager",
        MANAGER_DIR
    )

    if success:
        add_activity("Manager environment is ready.")

    return success


# ==========================================
# INDIVIDUAL BOT SETUP
# ==========================================

def setup_bot(bot_id):

    bot_id = bot_id.lower()

    if bot_id not in BOTS:

        add_activity(
            f"ERROR: Bot {bot_id} not found."
        )

        return False

    bot = BOTS[bot_id]

    if bot_id in RUNNING_BOTS:

        if RUNNING_BOTS[bot_id].poll() is None:

            add_activity(
                f"Cannot provision {bot_id} while it is running."
            )

            return False

    return provision_environment(
        bot["name"],
        bot["folder"]
    )


# ==========================================
# SETUP ALL PROJECTS
# ==========================================

def setup_all():

    add_activity(
        "Starting full infrastructure provisioning..."
    )

    results = []

    # MANAGER

    results.append((
        "Manager",
        setup_manager()
    ))

    # DISCOVER BOTS AGAIN

    scan_bots()

    # BOTS

    for bot_id, bot in BOTS.items():

        results.append((
            bot["name"],
            setup_bot(bot_id)
        ))

    # WORKSPACE

    try:

        update_workspace()

    except Exception as error:

        add_activity(
            f"Workspace update failed: {error}"
        )

        results.append((
            "VS Code workspace",
            False
        ))

    successful = sum(
        1 for _, result in results if result
    )

    failed = len(results) - successful

    add_activity(
        f"PROVISIONING FINISHED: "
        f"{successful} successful, {failed} failed."
    )

    for name, success in results:

        if success:
            add_activity(f"SETUP OK: {name}")
        else:
            add_activity(f"SETUP FAILED: {name}")


# ==========================================
# SETUP NEW BOTS
# ==========================================

def setup_new_bots():

    add_activity("Checking for new bots...")

    scan_bots()

    for bot_id, bot in BOTS.items():

        _, python_exe = get_environment_paths(
            bot["folder"]
        )

        if not python_exe.exists():

            add_activity(
                f"New bot detected: {bot['name']}"
            )

            setup_bot(bot_id)

    update_workspace()

    add_activity(
        "New bot provisioning check completed."
    )


# ==========================================
# PROCESS MONITORING
# ==========================================

def get_log_error(bot_id):

    log_file = LOG_DIR / f"{bot_id}.log"

    if not log_file.exists():
        return "No bot log available."

    try:

        lines = log_file.read_text(
            encoding="utf-8",
            errors="replace"
        ).splitlines()

        return " | ".join(lines[-3:])[-350:]

    except OSError:
        return "Unable to read bot log."


def check_processes():

    for bot_id, process in list(RUNNING_BOTS.items()):

        return_code = process.poll()

        if return_code is None:
            continue

        del RUNNING_BOTS[bot_id]

        state = BOT_STATES.get(bot_id, {})
        previous_status = state.get("status")

        if previous_status == "STOPPING" or SHUTTING_DOWN:

            BOT_STATES[bot_id] = {
                "status": "OFFLINE",
                "details": "Stopped",
                "started_at": None,
            }

            add_activity(f"{bot_id} stopped.")

        elif return_code == 0:

            BOT_STATES[bot_id] = {
                "status": "OFFLINE",
                "details": "Process exited normally",
                "started_at": None,
            }

            add_activity(
                f"{bot_id} exited normally."
            )

        else:

            BOT_STATES[bot_id] = {
                "status": "ERROR",
                "details": (
                    f"Exit {return_code}: "
                    f"{get_log_error(bot_id)}"
                ),
                "started_at": None,
            }

            add_activity(
                f"{bot_id} crashed. Exit code {return_code}."
            )


# ==========================================
# START BOT
# ==========================================

def start_bot(bot_id):

    bot_id = bot_id.lower()

    if bot_id not in BOTS:

        add_activity(f"ERROR: {bot_id} not found.")
        return

    if bot_id in RUNNING_BOTS:

        if RUNNING_BOTS[bot_id].poll() is None:

            add_activity(
                f"{bot_id} is already running."
            )

            return

        RUNNING_BOTS.pop(bot_id, None)

    bot = BOTS[bot_id]
    python_exe = get_bot_python(bot)

    if python_exe is None:

        BOT_STATES[bot_id] = {
            "status": "ERROR",
            "details": "Virtual environment not found. Run setup.",
            "started_at": None,
        }

        add_activity(
            f"ERROR: {bot_id} virtual environment missing."
        )

        return

    add_activity(
        f"{bot['name']} interpreter: {python_exe}"
    )

    BOT_STATES[bot_id] = {
        "status": "STARTING",
        "details": "Launching...",
        "started_at": None,
    }

    add_activity(f"Starting {bot_id}...")

    log_file = LOG_DIR / f"{bot_id}.log"

    try:

        with open(log_file, "a", encoding="utf-8") as log:

            log.write(
                f"\n--- Starting {bot['name']} "
                f"{datetime.now()} ---\n"
            )

            process = subprocess.Popen(
                [
                    str(python_exe),
                    "-u",
                    str(bot["main"]),
                ],
                cwd=str(bot["folder"]),
                stdout=log,
                stderr=subprocess.STDOUT,
                creationflags=(
                    subprocess.CREATE_NEW_PROCESS_GROUP
                    if os.name == "nt" else 0
                ),
            )

        RUNNING_BOTS[bot_id] = process

        time.sleep(0.5)

        if process.poll() is not None:

            RUNNING_BOTS.pop(bot_id, None)

            BOT_STATES[bot_id] = {
                "status": "ERROR",
                "details": get_log_error(bot_id),
                "started_at": None,
            }

            add_activity(
                f"ERROR: {bot_id} failed to start."
            )

            return

        BOT_STATES[bot_id] = {
            "status": "ONLINE",
            "details": f"PID {process.pid}",
            "started_at": time.time(),
        }

        add_activity(
            f"{bot_id} started successfully. PID {process.pid}"
        )

    except Exception as error:

        BOT_STATES[bot_id] = {
            "status": "ERROR",
            "details": str(error),
            "started_at": None,
        }

        add_activity(
            f"ERROR starting {bot_id}: {error}"
        )


# ==========================================
# STOP BOT
# ==========================================

def stop_bot(bot_id):

    bot_id = bot_id.lower()

    if bot_id not in RUNNING_BOTS:

        if bot_id in BOT_STATES:

            BOT_STATES[bot_id] = {
                "status": "OFFLINE",
                "details": "Not running",
                "started_at": None,
            }

        add_activity(
            f"{bot_id} is already offline."
        )

        return

    process = RUNNING_BOTS[bot_id]

    BOT_STATES[bot_id]["status"] = "STOPPING"
    BOT_STATES[bot_id]["details"] = "Shutting down..."

    add_activity(f"Stopping {bot_id}...")

    try:

        if process.poll() is None:

            process.terminate()

            try:

                process.wait(timeout=8)

            except subprocess.TimeoutExpired:

                add_activity(
                    f"{bot_id} required forced shutdown."
                )

                process.kill()
                process.wait(timeout=5)

        RUNNING_BOTS.pop(bot_id, None)

        BOT_STATES[bot_id] = {
            "status": "OFFLINE",
            "details": "Stopped successfully",
            "started_at": None,
        }

        add_activity(
            f"{bot_id} is now offline."
        )

    except Exception as error:

        BOT_STATES[bot_id]["status"] = "ERROR"
        BOT_STATES[bot_id]["details"] = str(error)

        add_activity(
            f"ERROR stopping {bot_id}: {error}"
        )


# ==========================================
# BULK OPERATIONS
# ==========================================

def start_all():

    scan_bots()

    add_activity("Starting all bots...")

    for bot_id in list(BOTS):
        start_bot(bot_id)

    add_activity("Start-all completed.")


def stop_all():

    add_activity("Stopping all bots...")

    for bot_id in list(RUNNING_BOTS):
        stop_bot(bot_id)

    add_activity("Stop-all completed.")


def restart_bot(bot_id):

    add_activity(f"Restarting {bot_id}...")

    stop_bot(bot_id)

    time.sleep(0.5)

    start_bot(bot_id)


# ==========================================
# COMMANDS
# ==========================================

def handle_command(command):

    command = command.strip().lower()

    if not command:
        return

    add_activity(f"Command: {command}")

    if command == "scan":

        scan_bots()

    elif command == "status":

        check_processes()
        add_activity("System status refreshed.")

    elif command == "start.all":

        start_all()

    elif command == "stop.all":

        stop_all()

    elif command == "setup.all":

        setup_all()

    elif command == "setup.manager":

        setup_manager()
        update_workspace()

    elif command == "setup.newbot":

        setup_new_bots()

    elif command.startswith("setup."):

        setup_bot(command.split(".", 1)[1])
        update_workspace()

    elif command.startswith("start."):

        start_bot(command.split(".", 1)[1])

    elif command.startswith("stop."):

        stop_bot(command.split(".", 1)[1])

    elif command.startswith("restart."):

        restart_bot(command.split(".", 1)[1])

    elif command == "help":

        add_activity(
            "Commands: scan, status, start.bot, stop.bot, "
            "restart.bot, start.all, stop.all, setup.manager, "
            "setup.bot, setup.all, setup.newbot, help, exit"
        )

    elif command == "exit":

        shutdown_manager()

    else:

        add_activity(
            f"Unknown command: {command}"
        )


# ==========================================
# FORMATTING HELPERS
# ==========================================

def uptime_text(started_at):

    if not started_at:
        return "Not running"

    seconds = max(
        0,
        int(time.time() - started_at)
    )

    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)

    if hours:
        return f"{hours:02}:{minutes:02}:{seconds:02}"

    return f"{minutes:02}:{seconds:02}"


# ==========================================
# DASHBOARD
# ==========================================

def get_dashboard():

    check_processes()

    online = sum(
        1 for state in BOT_STATES.values()
        if state["status"] == "ONLINE"
    )

    offline = sum(
        1 for state in BOT_STATES.values()
        if state["status"] == "OFFLINE"
    )

    errors = sum(
        1 for state in BOT_STATES.values()
        if state["status"] == "ERROR"
    )

    starting = sum(
        1 for state in BOT_STATES.values()
        if state["status"] in ("STARTING", "STOPPING")
    )

    lines = []

    # HEADER

    lines.append((
        "class:brand",
        "  JHP DIGITAL SOLUTIONS\n"
    ))

    lines.append((
        "class:title",
        "  BOT MANAGEMENT CONSOLE\n"
    ))

    lines.append((
        "class:muted",
        "  " + "=" * 72 + "\n\n"
    ))

    # SYSTEM OVERVIEW

    lines.append((
        "class:heading",
        "  SYSTEM OVERVIEW\n\n"
    ))

    lines.append(("class:muted", "  INSTANCES       "))
    lines.append(("class:number", f"{len(BOTS):<10}"))

    lines.append(("class:muted", "ONLINE       "))
    lines.append(("class:online", f"{online:<8}"))

    lines.append(("class:muted", "OFFLINE       "))
    lines.append(("class:offline", f"{offline:<8}"))

    lines.append(("class:muted", "ERRORS       "))
    lines.append(("class:error", f"{errors:<5}\n"))

    if starting:

        lines.append((
            "class:warning",
            f"\n  {starting} operation(s) in progress.\n"
        ))

    lines.append((
        "\nclass:muted",
        "  " + "-" * 72 + "\n\n"
    ))

    # BOT INSTANCES

    lines.append((
        "class:heading",
        "  BOT INSTANCES\n\n"
    ))

    if not BOTS:

        lines.append((
            "class:warning",
            "  No bots discovered. Use scan to search.\n"
        ))

    for bot_id, bot in BOTS.items():

        state = BOT_STATES.get(
            bot_id,
            {
                "status": "OFFLINE",
                "details": "Ready",
                "started_at": None,
            }
        )

        status = state["status"]

        if status == "ONLINE":
            status_style = "class:online"
            indicator = "[ ONLINE ]"

        elif status == "ERROR":
            status_style = "class:error"
            indicator = "[ ERROR  ]"

        elif status == "STARTING":
            status_style = "class:warning"
            indicator = "[ STARTING ]"

        elif status == "STOPPING":
            status_style = "class:warning"
            indicator = "[ STOPPING ]"

        else:
            status_style = "class:offline"
            indicator = "[ OFFLINE ]"

        uptime = uptime_text(
            state.get("started_at")
        )

        lines.append((
            "class:botname",
            f"  {bot['name']}\n"
        ))

        lines.append((
            "class:normal",
            "    STATUS: "
        ))

        lines.append((
            status_style,
            indicator
        ))

        lines.append((
            "class:normal",
            "    UPTIME: "
        ))

        lines.append((
            "class:uptime",
            uptime
        ))

        lines.append((
            "class:normal",
            "    DETAILS: "
        ))

        lines.append((
            "class:muted",
            str(state.get("details", ""))[:65] + "\n"
        ))

        lines.append((
            "class:muted",
            "  " + "-" * 72 + "\n"
        ))

    # ACTIVITY LOG

    lines.append((
        "\nclass:heading",
        "  ACTIVITY LOG\n\n"
    ))

    if not ACTIVITY:

        lines.append((
            "class:muted",
            "  No activity recorded yet.\n"
        ))

    for timestamp, message in ACTIVITY:

        lines.append((
            "class:timestamp",
            f"  {timestamp}  "
        ))

        lines.append((
            "class:normal",
            f"{message}\n"
        ))

    lines.append((
        "\nclass:muted",
        "  " + "=" * 72 + "\n"
    ))

    # COMMAND REFERENCE

    lines.append((
        "class:heading",
        "  COMMAND REFERENCE\n"
    ))

    lines.append((
        "class:muted",
        "  scan | status | start.bot | stop.bot | restart.bot\n"
        "  start.all | stop.all | help | exit\n"
        "  setup.manager | setup.bot | setup.all | setup.newbot\n"
    ))

    return lines


# ==========================================
# SHUTDOWN
# ==========================================

def shutdown_manager():

    global SHUTTING_DOWN

    if SHUTTING_DOWN:
        return

    SHUTTING_DOWN = True

    add_activity(
        "Manager shutting down..."
    )

    stop_all()

    add_activity(
        "Manager stopped."
    )

    if APP:
        APP.exit()


# ==========================================
# MAIN APPLICATION
# ==========================================

def main():

    global APP

    scan_bots()

    add_activity(
        "JHP Bot Manager initialised."
    )

    add_activity(
        f"Manager interpreter: {sys.executable}"
    )

    dashboard = Window(
        content=FormattedTextControl(
            text=get_dashboard
        ),
        height=Dimension(min=10, weight=1),
        wrap_lines=False,
    )

    def accept_command(buffer):

        command = buffer.text

        buffer.text = ""

        handle_command(command)

        return True

    command_input = TextArea(
        height=1,
        prompt="  JHP > ",
        multiline=False,
        wrap_lines=False,
        accept_handler=accept_command,
    )

    root = HSplit([
        dashboard,
        Window(height=1),
        command_input,
    ])

    layout = Layout(
        root,
        focused_element=command_input,
    )

    style = Style.from_dict({

        "brand": "bold #00afff",
        "title": "bold #ffffff",
        "heading": "bold #00afff",

        "normal": "#ffffff",
        "muted": "#888888",

        "number": "bold #ffffff",

        "online": "bold #00ff66",
        "offline": "#aaaaaa",
        "error": "bold #ff4444",
        "warning": "bold #ffcc00",

        "botname": "bold #ffffff",
        "uptime": "#00afff",
        "timestamp": "#888888",

    })

    kb = KeyBindings()

    @kb.add("c-c")
    def _(event):
        shutdown_manager()

    APP = Application(
        layout=layout,
        key_bindings=kb,
        style=style,
        full_screen=True,
        refresh_interval=REFRESH_INTERVAL,
        mouse_support=False,
    )

    APP.run()


# ==========================================
# ENTRY POINT
# ==========================================

if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        shutdown_manager()

    except Exception:

        logger.exception(
            "Fatal manager error"
        )

        raise
