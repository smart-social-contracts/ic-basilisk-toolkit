"""
basilisk sshd: who gets in, and what a session reaches.

- sshd listens on 127.0.0.1 only and lets in only a key from the authorized
  keys file it was started with: no key, a password or another key is refused.
- A session reaches its canister and nothing else on the machine sshd runs on:
  `!`, and every command that reads or writes a local file or starts a local
  process, is refused (shell --no-local). SFTP acts on the canister's files or
  refuses; it never acts on local files. No forwarding.
- The icp calls a session makes keep the canister, network and identity sshd
  was started with.
- The host key lives in the user's config folder, mode 0600.

No canister and no real identity: a stand-in `icp` on PATH records its
arguments and fails.
"""

import ast
import asyncio
import builtins
import os
import stat
import subprocess
import sys

import pytest

from ic_basilisk_toolkit import shell

CANISTER = "aaaaa-aa"
NETWORK = "local"
IDENTITY = "sshd-test-identity"

# Every magic and REPL command with an effect on this machine, as typed in a
# session. {d} is a folder of the test's own.
LOCAL_EFFECT_COMMANDS = [
    "!touch {d}/marker",
    "%get /remote.txt {d}/got.txt",
    "%put {d}/local_secret.txt /remote.txt",
    "%db export User {d}/export.json",
    "%db import {d}/import.json",
    "%vetkey encrypt hello",
    "%vetkey decrypt 00ff",
]


# ---------------------------------------------------------------------------
# In-process: the shell with --no-local
# ---------------------------------------------------------------------------


class _Recorder:
    def __init__(self):
        self.opened = []
        self.processes = []
        self.folders = []

    def open(self, path, *a, **k):
        self.opened.append(path)
        raise AssertionError(f"local file opened: {path}")

    def system(self, command):
        self.processes.append(command)
        raise AssertionError(f"local command run: {command}")

    def run(self, argv, *a, **k):
        self.processes.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, "", "stand-in icp: no network")

    def popen(self, argv, *a, **k):
        self.processes.append(list(argv))
        raise AssertionError(f"local process started: {argv}")

    def makedirs(self, path, *a, **k):
        self.folders.append(path)
        raise AssertionError(f"local folder made: {path}")


def _snapshot(folder):
    return sorted(
        (p, os.stat(os.path.join(folder, p)).st_mtime_ns) for p in os.listdir(folder)
    )


@pytest.fixture(autouse=True)
def _restore_shell_globals(monkeypatch):
    """shell.main() and sshd.start_server() set these module globals."""
    for name in ("_NO_LOCAL", "_IDENTITY", "_VERBOSE", "_RAW_OUTPUT"):
        monkeypatch.setattr(shell, name, getattr(shell, name))


@pytest.fixture
def no_local(tmp_path, monkeypatch):
    """A shell set up as basilisk sshd starts it, with every local file,
    folder and process call recorded."""
    (tmp_path / "local_secret.txt").write_text("not for the canister\n")
    (tmp_path / "import.json").write_text('[{"_type": "User", "_id": "1"}]')
    rec = _Recorder()
    monkeypatch.setattr(shell, "_NO_LOCAL", True)
    monkeypatch.setattr(shell, "_IDENTITY", IDENTITY)
    monkeypatch.setattr(shell, "open", rec.open, raising=False)
    monkeypatch.setattr(os, "system", rec.system)
    monkeypatch.setattr(os, "popen", rec.popen)
    monkeypatch.setattr(os, "makedirs", rec.makedirs)
    monkeypatch.setattr(subprocess, "run", rec.run)
    monkeypatch.setattr(subprocess, "Popen", rec.popen)
    monkeypatch.chdir(tmp_path)
    rec.before = _snapshot(tmp_path)
    rec.folder = tmp_path
    return rec


def _assert_nothing_local(rec):
    assert rec.opened == []
    assert rec.folders == []
    # The only processes are icp calls with sshd's canister, network and
    # identity (none at all for most commands).
    for argv in rec.processes:
        assert isinstance(argv, list) and argv[0] == "icp", argv
        assert argv[argv.index("--identity") + 1] == IDENTITY, argv
    assert _snapshot(rec.folder) == rec.before


@pytest.mark.parametrize("command", LOCAL_EFFECT_COMMANDS)
def test_one_command_session_refuses_local_effects(no_local, command, capsys):
    line = command.format(d=no_local.folder)
    with pytest.raises(SystemExit) as e:
        shell.run_oneshot(line, CANISTER, NETWORK)
    assert e.value.code == 1
    assert "[refused]" in capsys.readouterr().err
    _assert_nothing_local(no_local)
    assert no_local.processes == []


def test_interactive_session_refuses_local_effects(no_local, monkeypatch, capsys):
    lines = [c.format(d=no_local.folder) for c in LOCAL_EFFECT_COMMANDS]
    lines += ["clear", ":help", "%raw on", "%raw off", ":q"]
    feed = iter(lines)

    def fake_input(prompt=""):
        try:
            return next(feed)
        except StopIteration:
            raise EOFError

    monkeypatch.setattr(builtins, "input", fake_input)
    shell.run_interactive(CANISTER, NETWORK)
    out = capsys.readouterr().out
    assert out.count("[refused]") == len(LOCAL_EFFECT_COMMANDS)
    _assert_nothing_local(no_local)
    # The banner's icp calls carry sshd's identity, and the canister's id.
    assert all(
        CANISTER in argv or argv[1:3] == ["identity", "principal"]
        for argv in no_local.processes
    )


def test_watch_mode_refuses_with_no_local(no_local):
    inbox = str(no_local.folder / "inbox")
    with pytest.raises(shell.LocalAccessRefused):
        shell.run_watch(CANISTER, NETWORK, inbox, inbox + ".out")
    _assert_nothing_local(no_local)


@pytest.mark.parametrize(
    "argv",
    [
        ["--no-local", "--canister", CANISTER, "--watch", "inbox"],
        ["--no-local", "--canister", CANISTER, "script.py"],
    ],
)
def test_no_local_refuses_watch_mode_and_script_files(no_local, monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["basilisk-shell"] + argv)
    with pytest.raises(SystemExit) as e:
        shell.main()
    assert e.value.code == 2
    _assert_nothing_local(no_local)


def test_without_no_local_the_commands_still_work(tmp_path, monkeypatch, capsys):
    """Outside sshd the shell keeps its local commands."""
    monkeypatch.setattr(shell, "_NO_LOCAL", False)
    marker = tmp_path / "marker"
    shell.run_oneshot(f"!touch {marker}", CANISTER, NETWORK)
    assert marker.exists()


def test_code_option_takes_text_that_looks_like_an_option(monkeypatch):
    seen = []
    monkeypatch.setattr(shell, "run_oneshot", lambda code, c, n: seen.append(code))
    monkeypatch.setattr(
        sys,
        "argv",
        ["basilisk-shell", "--no-local", "--canister", CANISTER, "--code=--watch=x"],
    )
    shell.main()
    assert seen == ["--watch=x"]
    assert shell._NO_LOCAL is True


# ---------------------------------------------------------------------------
# Source check: local files and processes go through _local()
# ---------------------------------------------------------------------------

# Calls that act on this machine, by name.
_EFFECTS = {
    "open",
    "os.open",
    "os.fdopen",
    "os.system",
    "os.popen",
    "os.makedirs",
    "os.mkdir",
    "os.remove",
    "os.unlink",
    "os.rename",
    "os.replace",
    "os.rmdir",
    "os.chmod",
    "os.fchmod",
    "os.symlink",
    "os.link",
    "os.path.exists",
    "os.path.getmtime",
    "os.listdir",
    "os.scandir",
}
_EFFECT_PREFIXES = ("subprocess.", "shutil.", "os.exec", "os.spawn")

# Where shell.py may make such a call. The _local_* helpers check _local()
# first. The others start icp (or git) with fixed arguments and the
# canister, network and identity from the command line, or run after a
# _local() check of their own.
_ALLOWED = {
    "_local_open": {"open", "os.open", "os.fdopen", "os.fchmod"},
    "_local_makedirs": {"os.makedirs"},
    "_local_system": {"os.system"},
    "_local_run": {"subprocess.run"},
    "_run_icp_with_retries": {"subprocess.run"},
    "_canister_info": {"subprocess.run"},
    "_whoami": {"subprocess.run"},
    "_welcome_banner": {"subprocess.run"},
    "_get_git_info": {"subprocess.run"},
    "_vetkey_node_call": {"os.path.exists"},
    "run_watch": {"os.path.getmtime"},
}


def _dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def _local_calls(path):
    tree = ast.parse(open(path).read())
    found = []

    def visit(node, func):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            func = node.name
        if isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name and (name in _EFFECTS or name.startswith(_EFFECT_PREFIXES)):
                found.append((func, name, node.lineno))
        for child in ast.iter_child_nodes(node):
            visit(child, func)

    visit(tree, None)
    return found


def test_shell_reaches_local_files_and_processes_only_through_the_check():
    stray = [
        (func, name, line)
        for func, name, line in _local_calls(shell.__file__)
        if name not in _ALLOWED.get(func, set())
    ]
    assert stray == []


def test_helpers_check_before_they_act():
    for func in (
        shell._local_open,
        shell._local_makedirs,
        shell._local_system,
        shell._local_run,
    ):
        body = ast.parse(__import__("inspect").getsource(func).lstrip()).body[0].body
        first = [
            n
            for n in body
            if not isinstance(n, ast.Expr) or not isinstance(n.value, ast.Constant)
        ][0]
        assert _dotted(first.value.func) == "_local", func.__name__


def test_sftp_module_makes_no_local_calls():
    from ic_basilisk_toolkit import sftp

    assert _local_calls(sftp.__file__) == []


# ---------------------------------------------------------------------------
# SFTP: every request acts on the canister or is refused
# ---------------------------------------------------------------------------

# asyncssh.SFTPServer methods with no local effect of their own.
_SFTP_BASE_OK = {
    "exit",
    "format_user",
    "format_group",
    "format_longname",
    "convert_attrs",
    "map_path",
    "reverse_map_path",
    "lock",
    "unlock",
    "scandir",  # calls listdir, which is the canister's
}


def test_sftp_server_defines_every_request_itself():
    import inspect

    asyncssh = pytest.importorskip("asyncssh")
    from ic_basilisk_toolkit.sftp import CanisterSFTPServer

    inherited = [
        name
        for name, base in inspect.getmembers(asyncssh.SFTPServer, inspect.isfunction)
        if not name.startswith("_")
        and name not in _SFTP_BASE_OK
        and getattr(CanisterSFTPServer, name) is base
    ]
    assert inherited == []


# ---------------------------------------------------------------------------
# A real sshd and a real asyncssh client
# ---------------------------------------------------------------------------


@pytest.fixture
def sshd_env(tmp_path, monkeypatch):
    """HOME, the config folder and PATH point into the test's folder: the
    client reads no ~/.ssh, sshd keeps its host key here, and `icp` is a
    stand-in that records its arguments and fails."""
    asyncssh = pytest.importorskip("asyncssh")
    home = tmp_path / "home"
    home.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    icp_log = tmp_path / "icp.log"
    fake_icp = bin_dir / "icp"
    fake_icp.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{icp_log}"\n'
        'echo "stand-in icp: no network" >&2\n'
        "exit 1\n"
    )
    fake_icp.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("SSH_AUTH_SOCK", raising=False)

    user_key = asyncssh.generate_private_key("ssh-ed25519")
    authorized = tmp_path / "authorized_keys"
    authorized.write_bytes(user_key.export_public_key())
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.txt").write_text("a\n")
    return {
        "asyncssh": asyncssh,
        "home": home,
        "icp_log": icp_log,
        "user_key": user_key,
        "authorized": str(authorized),
        "work": work,
    }


def _connect(env, port, **kwargs):
    asyncssh = env["asyncssh"]
    options = dict(
        username="anyone",
        known_hosts=None,
        agent_path=None,
        client_keys=None,
        password=None,
        config=None,
    )
    options.update(kwargs)
    return asyncssh.connect("127.0.0.1", port, **options)


def _run_with_sshd(env, body):
    from ic_basilisk_toolkit import sshd

    async def main():
        server = await sshd.start_server(
            CANISTER,
            NETWORK,
            0,
            sshd.default_host_key_path(),
            IDENTITY,
            env["authorized"],
        )
        try:
            await asyncio.wait_for(body(server, server.get_port()), 90)
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(main())


def _icp_calls(env):
    if not env["icp_log"].exists():
        return []
    return env["icp_log"].read_text().splitlines()


def test_sshd_listens_on_loopback_only(sshd_env):
    async def body(server, port):
        assert {addr[0] for addr in server.get_addresses()} == {"127.0.0.1"}

    _run_with_sshd(sshd_env, body)


def test_sshd_refuses_no_key_a_password_and_another_key(sshd_env):
    asyncssh = sshd_env["asyncssh"]
    other = asyncssh.generate_private_key("ssh-ed25519")

    async def body(server, port):
        for kwargs in (
            {},
            {"password": "any password"},
            {"password": ""},
            {"client_keys": [other]},
        ):
            with pytest.raises(asyncssh.PermissionDenied):
                async with _connect(sshd_env, port, **kwargs):
                    pass

    _run_with_sshd(sshd_env, body)


def test_sshd_offers_no_gssapi(sshd_env, monkeypatch):
    """Without gss_host=None asyncssh offers GSSAPI key exchange and login
    whenever the machine has a Kerberos keytab."""
    from ic_basilisk_toolkit import sshd

    asyncssh = sshd_env["asyncssh"]
    seen = {}
    real_create = asyncssh.create_server

    async def spy(*args, **kwargs):
        seen.update(kwargs)
        return await real_create(*args, **kwargs)

    monkeypatch.setattr(asyncssh, "create_server", spy)
    conns = []
    real_made = sshd.BasiliskSSHServer.connection_made

    def made(self, conn):
        conns.append(conn)
        real_made(self, conn)

    monkeypatch.setattr(sshd.BasiliskSSHServer, "connection_made", made)

    async def body(server, port):
        async with _connect(sshd_env, port, client_keys=[sshd_env["user_key"]]):
            pass

    _run_with_sshd(sshd_env, body)
    assert seen["gss_host"] is None
    assert seen["gss_kex"] is False and seen["gss_auth"] is False
    assert conns and all(conn._gss is None for conn in conns)


def test_sshd_session_refuses_local_effects(sshd_env):
    asyncssh = sshd_env["asyncssh"]
    work = sshd_env["work"]
    before = _snapshot(work)

    async def body(server, port):
        async with _connect(sshd_env, port, client_keys=[sshd_env["user_key"]]) as conn:
            # One command per session.
            for command in LOCAL_EFFECT_COMMANDS:
                result = await conn.run(command.format(d=work))
                assert result.exit_status == 1, (command, result.stderr)
                assert "[refused]" in result.stderr
            # An interactive session.
            lines = [c.format(d=work) for c in LOCAL_EFFECT_COMMANDS]
            result = await conn.run(input="\n".join(lines + ["clear", ":q"]) + "\n")
            assert result.stdout.count("[refused]") == len(LOCAL_EFFECT_COMMANDS)
            # No forwarding.
            with pytest.raises(asyncssh.ChannelOpenError):
                await conn.open_connection("127.0.0.1", port)
            with pytest.raises(asyncssh.ChannelListenError):
                await conn.forward_remote_port("127.0.0.1", 0, "127.0.0.1", port)

    _run_with_sshd(sshd_env, body)
    assert _snapshot(work) == before
    # Only the interactive banner reached icp, with sshd's identity.
    for call in _icp_calls(sshd_env):
        assert f"--identity {IDENTITY}" in call, call


def test_sftp_never_acts_on_local_files(sshd_env):
    asyncssh = sshd_env["asyncssh"]
    work = sshd_env["work"]
    a = work / "a.txt"
    os.chmod(a, 0o600)
    before = _snapshot(work)

    async def body(server, port):
        async with _connect(sshd_env, port, client_keys=[sshd_env["user_key"]]) as conn:
            async with conn.start_sftp_client() as sftp:
                for call in (
                    sftp.chmod(str(a), 0o666),
                    sftp.symlink(str(a), str(work / "link")),
                    sftp.link(str(a), str(work / "hard")),
                    sftp.readlink(str(a)),
                    sftp.statvfs(str(work)),
                ):
                    with pytest.raises(asyncssh.SFTPOpUnsupported):
                        await call
                # Goes to the canister (the stand-in icp fails), not to a.txt.
                with pytest.raises(asyncssh.SFTPError):
                    await sftp.posix_rename(str(a), str(work / "b.txt"))
                with pytest.raises(asyncssh.SFTPError):
                    await sftp.get(str(a), str(work / "copy.txt"))

    _run_with_sshd(sshd_env, body)
    assert _snapshot(work) == before
    assert stat.S_IMODE(os.stat(a).st_mode) == 0o600
    calls = _icp_calls(sshd_env)
    assert calls and all(
        f"--identity {IDENTITY}" in c and CANISTER in c for c in calls
    ), calls


# ---------------------------------------------------------------------------
# Host key and authorized keys
# ---------------------------------------------------------------------------


def test_host_key_is_made_in_the_config_folder_mode_0600(sshd_env):
    from ic_basilisk_toolkit import sshd

    path = sshd.default_host_key_path()
    assert path == str(sshd_env["home"] / ".config/ic-basilisk-toolkit/sshd_host_key")
    key = sshd.load_or_create_host_key(path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode) == 0o700
    again = sshd.load_or_create_host_key(path)
    assert again.get_fingerprint() == key.get_fingerprint()


def test_host_key_that_others_can_read_is_refused(sshd_env):
    from ic_basilisk_toolkit import sshd

    path = sshd.default_host_key_path()
    sshd.load_or_create_host_key(path)
    os.chmod(path, 0o644)
    with pytest.raises(SystemExit):
        sshd.load_or_create_host_key(path)


@pytest.mark.parametrize("content", [None, "", "\n# only a comment\n", "not a key\n"])
def test_sshd_does_not_start_without_a_key(sshd_env, tmp_path, content):
    from ic_basilisk_toolkit import sshd

    path = tmp_path / "keys"
    if content is not None:
        path.write_text(content)
    with pytest.raises(SystemExit):
        sshd.load_authorized_keys(str(path))
    with pytest.raises(SystemExit):
        sshd.load_authorized_keys("")


def test_sshd_command_line_requires_authorized_keys(sshd_env, monkeypatch):
    from ic_basilisk_toolkit import sshd

    monkeypatch.setattr(sys, "argv", ["basilisk-sshd", "--canister", CANISTER])
    with pytest.raises(SystemExit) as e:
        sshd.main()
    assert e.value.code == 2


def test_sshd_has_no_listen_address_option(sshd_env, monkeypatch):
    from ic_basilisk_toolkit import sshd

    for flag in ("--host", "--bind", "--listen", "--address"):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "basilisk-sshd",
                "--canister",
                CANISTER,
                "--authorized-keys",
                sshd_env["authorized"],
                flag,
                "0.0.0.0",
            ],
        )
        with pytest.raises(SystemExit) as e:
            sshd.main()
        assert e.value.code == 2
