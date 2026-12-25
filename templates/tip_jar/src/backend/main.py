"""Tip Jar — A basilisk canister template demonstrating all major features.

This is the **entry point** for the basilisk build system.  It sets up
persistent storage, imports entity models and service singletons, pulls
the ``@query`` / ``@update`` endpoints of ``endpoints.py`` into the global
namespace so the Rust dispatcher can find them at runtime, and declares
the controller-only methods (``withdraw``, ``read_secret_notes``, the file
methods, ``download_page``, the timer methods and ``__shell__``) with their
guard.

Features demonstrated:
  - Persistent database (ic-python-db entities via StableBTreeMap)
  - ICRC-1 wallet (token balance, transfer, indexer sync)
  - FX rates (IC Exchange Rate Canister)
  - On-chain encryption (vetKeys + CryptoService)
  - HTTP outcalls (management canister)
  - Persistent filesystem (memfs, survives upgrades)
  - Timers (one-shot and periodic)
  - Guards (controller-only access)
  - Interactive shell (basilisk shell / SFTP)
  - Lifecycle hooks (init, post_upgrade)
"""

from basilisk import (
    query, update, text, nat64, ic, Async,
    StableBTreeMap, GuardResult, init, post_upgrade,
)
from ic_python_db import Database

# The interactive shell (its __shell__ is declared below, for controllers only). Not "browse": basilisk's __browse__
# answers every caller with the canister's stable memory, which holds the secret notes.
__basilisk_features__ = ["shell"]
from ic_python_logging import get_logger

_log = get_logger("tip_jar")

# ---------------------------------------------------------------------------
# Step 1: Persistent database storage (survives canister upgrades)
# ---------------------------------------------------------------------------

storage = StableBTreeMap[str, str](
    memory_id=1, max_key_size=100, max_value_size=10000,
)
Database.init(db_storage=storage, audit_enabled=True)

# ---------------------------------------------------------------------------
# Step 2: Import entity models (defines DB "tables")
# ---------------------------------------------------------------------------

import models  # noqa: F401 — registers Donor, TipMessage entities

# ---------------------------------------------------------------------------
# Step 3: Initialize services (wallet, FX, encryption)
# ---------------------------------------------------------------------------

from services import setup_services  # noqa: E402
setup_services()

# ---------------------------------------------------------------------------
# Step 4: Import all endpoints into global namespace
#
#   The Rust dispatcher looks up Python functions by name via
#   ``interpreter.get_global(name)``, so every @query / @update
#   function must be in this module's globals.
# ---------------------------------------------------------------------------

from endpoints import *  # noqa: F401,F403 — exposes the methods declared there

# The bodies of the controller-only methods declared below. ``import *`` skips names that begin with an underscore,
# so they are imported by name; endpoints.py declares no method of these names (the build would keep that one).
from endpoints import (  # noqa: E402
    _download_page, _list_files, _read_file_endpoint, _read_secret_notes, _schedule_once, _start_fx_timer, _withdraw,
    _write_file_endpoint,
)

# ---------------------------------------------------------------------------
# Step 5: Controller guard + interactive shell
# ---------------------------------------------------------------------------

_shell_ns_by_principal = {}


def guard_against_non_controllers() -> GuardResult:
    if ic.is_controller(ic.caller()):
        return {"Ok": None}
    return {"Err": "Not Authorized: only controllers of this canister may call this method"}


# Guard the secret notes endpoint — only controllers can read them
@query(guard=guard_against_non_controllers)
def read_secret_notes() -> text:
    """Read all decrypted secret notes (controller-only)."""
    return _read_secret_notes()


# Guard the withdraw endpoint — only controllers can withdraw tokens
@update(guard=guard_against_non_controllers)
def withdraw(token_name: text, to_principal: text, amount: nat64) -> Async[text]:
    """Withdraw donated tokens to a specified address (controller-only)."""
    result = yield from _withdraw(token_name, to_principal, amount)
    return result


# The canister's filesystem, HTTP outcalls (each attaches 30 billion cycles) and timers: controllers only
@query(guard=guard_against_non_controllers)
def read_file_endpoint(path: text) -> text:
    """Read a file from the canister's persistent filesystem (controller-only)."""
    return _read_file_endpoint(path)


@query(guard=guard_against_non_controllers)
def list_files(path: text) -> text:
    """List a directory of the canister's filesystem (controller-only)."""
    return _list_files(path)


@update(guard=guard_against_non_controllers)
def write_file_endpoint(path: text, content: text) -> text:
    """Write a file to the canister's persistent filesystem (controller-only)."""
    return _write_file_endpoint(path, content)


@update(guard=guard_against_non_controllers)
def download_page(url: text, dest: text) -> Async[text]:
    """Download a web page via HTTP outcall and save it to the filesystem (controller-only)."""
    result = yield from _download_page(url, dest)
    return result


@update(guard=guard_against_non_controllers)
def start_fx_timer(interval_secs: nat64) -> text:
    """Start a periodic timer every N seconds (controller-only)."""
    return _start_fx_timer(interval_secs)


@update(guard=guard_against_non_controllers)
def schedule_once(delay_secs: nat64) -> text:
    """Schedule a one-shot timer after N seconds (controller-only)."""
    return _schedule_once(delay_secs)


@update(guard=guard_against_non_controllers)
def __shell__(code: str) -> str:
    """Execute Python code in a persistent namespace (basilisk shell).

    Each caller principal gets its own isolated namespace that persists
    across calls.  This is the core endpoint that ``basilisk shell`` and
    ``basilisk exec`` use.
    """
    import io
    import sys
    import traceback

    global _shell_ns_by_principal
    caller = str(ic.caller())
    if caller not in _shell_ns_by_principal:
        _shell_ns_by_principal[caller] = {"__builtins__": __builtins__}
        _shell_ns_by_principal[caller].update({"ic": ic})
        _shell_ns_by_principal[caller]["basilisk"] = __import__("basilisk")
    ns = _shell_ns_by_principal[caller]

    stdout = io.StringIO()
    stderr = io.StringIO()
    sys.stdout = stdout
    sys.stderr = stderr

    try:
        exec(code, ns, ns)
    except Exception:
        traceback.print_exc()

    sys.stdout = sys.__stdout__
    sys.stderr = sys.__stderr__
    return stdout.getvalue() + stderr.getvalue()


# ---------------------------------------------------------------------------
# Step 6: Scheduled tasks (basilisk OS Task framework)
# ---------------------------------------------------------------------------

_FX_REFRESH_INTERVAL = 3600  # in seconds
_FX_TASK_NAME = "fx_refresh"

_FX_REFRESH_CODE = """\
from ic_python_logging import get_logger
from services import fx

logger = get_logger("tip_jar.fx_refresh")

def async_task():
    result = yield from fx.refresh()
    logger.info(f"done: {result}")
"""


def _ensure_fx_task():
    """Create the recurring FX refresh task if it doesn't exist yet."""
    from ic_basilisk_toolkit.entities import Task, Call, TaskStep, TaskSchedule, Codex
    from ic_basilisk_toolkit.task_manager import TaskManager

    task = Task[_FX_TASK_NAME]
    if task is None:
        codex = Codex(name=_FX_TASK_NAME)
        codex.code = _FX_REFRESH_CODE
        call = Call(codex=codex, is_async=True)
        task = Task(name=_FX_TASK_NAME, status="pending")
        TaskStep(task=task, call=call)
        TaskSchedule(
            name=_FX_TASK_NAME,
            task=task,
            repeat_every=_FX_REFRESH_INTERVAL,
        )
        _log.info(f"Created '{_FX_TASK_NAME}' task (every {_FX_REFRESH_INTERVAL}s)")
    TaskManager().run()


# ---------------------------------------------------------------------------
# Step 7: Lifecycle hooks
# ---------------------------------------------------------------------------

@init
def on_init():
    """Called once when the canister is first installed."""
    import endpoints
    endpoints._deploy_timestamp_ns = ic.time()
    _log.info("Tip Jar canister initialized!")
    _ensure_fx_task()


@post_upgrade
def on_post_upgrade():
    """Called after every canister upgrade (code redeploy)."""
    import endpoints
    endpoints._deploy_timestamp_ns = ic.time()
    _log.info("Tip Jar canister upgraded!")
    _ensure_fx_task()
