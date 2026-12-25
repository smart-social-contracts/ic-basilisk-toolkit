#!/usr/bin/env python3
"""
Basilisk SSHD — SSH proxy to Basilisk canisters.

Runs a local SSH server that spawns Basilisk Shell sessions.
Connect with any SSH client to get an interactive shell inside an IC canister.

It listens on 127.0.0.1 only and lets in only the keys of an authorized keys
file, named with --authorized-keys. A session runs canister code under the
identity sshd was started with, and nothing on this machine: the shell it
starts refuses `!`, and every command that would read or write a local file
(see shell.py, --no-local). The host key is kept in the user's config folder.

Usage:
    python -m ic_basilisk_toolkit.sshd --canister <id> --authorized-keys ~/.ssh/authorized_keys

Then connect:
    ssh -p 2222 localhost
"""

import argparse
import asyncio
import os
import stat
import sys

import asyncssh

LISTEN_ADDRESS = "127.0.0.1"


class BasiliskSSHServer(asyncssh.SSHServer):
    """Public-key authentication only, against the authorized keys file sshd
    was started with (asyncssh checks the key); no password, keyboard-
    interactive, host-based or GSSAPI login."""

    def connection_made(self, conn):
        self._conn = conn

    def connection_lost(self, exc):
        pass

    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return False

    def kbdint_auth_supported(self):
        return False

    def public_key_auth_supported(self):
        return True

    def host_based_auth_supported(self):
        return False

    # No forwarding of any kind: a session reaches the shell and SFTP only.
    def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
        return False

    def server_requested(self, listen_host, listen_port):
        return False

    def unix_connection_requested(self, dest_path):
        return False

    def unix_server_requested(self, listen_path):
        return False


def default_host_key_path() -> str:
    """The host key's place in the user's own config folder."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return os.path.join(config, "ic-basilisk-toolkit", "sshd_host_key")


def load_or_create_host_key(path: str):
    """The host key at ``path``, made (ed25519, mode 0600, in a folder of mode
    0700) when there is none. A key that others can read is refused."""
    if os.path.exists(path):
        mode = stat.S_IMODE(os.stat(path).st_mode)
        if mode & 0o077:
            raise SystemExit(
                f"basilisk sshd: the host key {path} can be read by others "
                f"(mode {mode:o}); run: chmod 600 {path}"
            )
        return asyncssh.read_private_key(path)
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, mode=0o700, exist_ok=True)
    key = asyncssh.generate_private_key("ssh-ed25519")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key.export_private_key())
    print(f"Generated SSH host key: {path}", file=sys.stderr)
    return key


def load_authorized_keys(path: str):
    """The keys that may log in, from ``path``; sshd does not start without one."""
    if not path:
        raise SystemExit(
            "basilisk sshd: name the keys that may log in with --authorized-keys "
            "(for example ~/.ssh/authorized_keys)"
        )
    path = os.path.expanduser(path)
    try:
        with open(path) as f:
            has_key = any(
                line.strip() and not line.lstrip().startswith("#") for line in f
            )
        if not has_key:
            raise SystemExit(
                f"basilisk sshd: no key in the authorized keys file {path}"
            )
        return asyncssh.read_authorized_keys(path)
    except (OSError, ValueError, asyncssh.KeyImportError) as e:
        raise SystemExit(f"basilisk sshd: cannot read the authorized keys {path}: {e}")


def _make_process_factory(
    canister: str, network: str, module_dir: str, identity: str = None
):
    """Create a factory that spawns basilisk shell as the SSH shell process."""

    async def process_factory(process):
        """Called when a client requests a shell or exec channel."""
        # --no-local: nothing on this machine from a session (no `!`, no
        # local files); canister, network and identity are sshd's own.
        cmd = [
            sys.executable,
            "-u",
            "-m",
            "ic_basilisk_toolkit.shell",
            "--no-local",
            "--canister",
            canister,
        ]
        if network:
            cmd.extend(["--network", network])
        if identity:
            cmd.extend(["--identity", identity])

        # If the client sent a specific command (ssh host 'command'), pass it
        # as one --code=... argument, so that it is never read as an option.
        # Otherwise, force interactive mode.
        command = process.command
        if command:
            cmd.append(f"--code={command}")
        else:
            cmd.append("--login")

        env = {**os.environ, "PYTHONPATH": module_dir, "PYTHONUNBUFFERED": "1"}

        # Spawn basilisk shell as a subprocess
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )

        # Bridge SSH channel <-> subprocess
        async def ssh_to_proc():
            """Forward SSH input to subprocess stdin."""
            try:
                async for data in process.stdin:
                    if isinstance(data, str):
                        data = data.encode()
                    proc.stdin.write(data)
                    await proc.stdin.drain()
            except Exception:
                pass
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        async def proc_stdout_to_ssh():
            """Forward subprocess stdout to SSH output."""
            try:
                while True:
                    data = await proc.stdout.read(4096)
                    if not data:
                        break
                    process.stdout.write(data.decode("utf-8", errors="replace"))
            except Exception:
                pass

        async def proc_stderr_to_ssh():
            """Forward subprocess stderr to SSH stderr."""
            try:
                while True:
                    data = await proc.stderr.read(4096)
                    if not data:
                        break
                    process.stderr.write(data.decode("utf-8", errors="replace"))
            except Exception:
                pass

        # The session ends when the shell does, whether or not the client
        # has closed its input (an ssh client on a terminal never does).
        stdin_task = asyncio.ensure_future(ssh_to_proc())
        try:
            await asyncio.gather(proc_stdout_to_ssh(), proc_stderr_to_ssh())
            await proc.wait()
            process.exit(proc.returncode or 0)
        except (asyncssh.BreakReceived, asyncssh.TerminalSizeChanged):
            pass
        except Exception:
            process.exit(1)
        finally:
            stdin_task.cancel()

    return process_factory


async def start_server(
    canister: str,
    network: str,
    port: int,
    host_key_path: str,
    identity: str = None,
    authorized_keys: str = None,
):
    """Start the SSH server, on 127.0.0.1, for the keys in ``authorized_keys``."""
    client_keys = load_authorized_keys(authorized_keys)
    host_key = load_or_create_host_key(host_key_path)

    # Resolve the directory containing the basilisk package
    module_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    process_factory = _make_process_factory(canister, network, module_dir, identity)

    # SFTP runs in this process: its canister calls use sshd's identity, and
    # nothing in it acts on local files.
    from . import shell
    from .sftp import CanisterSFTPServer

    shell._IDENTITY = identity
    shell._NO_LOCAL = True

    def sftp_factory(conn):
        return CanisterSFTPServer(conn, canister, network)

    server = await asyncssh.create_server(
        BasiliskSSHServer,
        LISTEN_ADDRESS,
        port,
        server_host_keys=[host_key],
        authorized_client_keys=client_keys,
        process_factory=process_factory,
        sftp_factory=sftp_factory,
        sftp_version=3,
        allow_scp=False,
        agent_forwarding=False,
        x11_forwarding=False,
        # No GSSAPI (Kerberos) key exchange or login: asyncssh offers both by
        # default when the machine has a keytab.
        gss_host=None,
        gss_kex=False,
        gss_auth=False,
    )
    port = server.get_port()

    net_label = network or "local"
    print("basilisk sshd starting", file=sys.stderr)
    print(f"  Canister: {canister}", file=sys.stderr)
    print(f"  Network:  {net_label}", file=sys.stderr)
    print(f"  Listens:  {LISTEN_ADDRESS}:{port}", file=sys.stderr)
    print(f"  Keys:     {os.path.expanduser(authorized_keys)}", file=sys.stderr)
    print(f"  Host key: {host_key_path}", file=sys.stderr)
    print(f"            {host_key.get_fingerprint()}", file=sys.stderr)
    print("", file=sys.stderr)
    print(
        "Connect with (check the host key's fingerprint the first time):",
        file=sys.stderr,
    )
    print(f"  ssh -p {port} localhost", file=sys.stderr)
    print("", file=sys.stderr)
    print("Or run a single command:", file=sys.stderr)
    print(f"  ssh -p {port} localhost 'print(1+1)'", file=sys.stderr)
    print("", file=sys.stderr)
    print("SFTP (canister filesystem):", file=sys.stderr)
    print(f"  sftp -P {port} localhost", file=sys.stderr)
    sys.stderr.flush()
    return server


async def async_main(
    canister: str,
    network: str,
    port: int,
    host_key_path: str,
    identity: str = None,
    authorized_keys: str = None,
):
    await start_server(
        canister, network, port, host_key_path, identity, authorized_keys
    )
    # Run forever
    await asyncio.Future()


def main():
    parser = argparse.ArgumentParser(
        prog="basilisk-sshd",
        description="SSH proxy to Basilisk canisters (listens on 127.0.0.1 only)",
        allow_abbrev=False,
    )
    parser.add_argument("--canister", required=True, help="Canister name or ID")
    parser.add_argument("--network", default=None, help="Network: local, ic, or URL")
    parser.add_argument("--identity", default=None, help="icp identity to use")
    parser.add_argument(
        "--port", type=int, default=2222, help="SSH port (default: 2222)"
    )
    parser.add_argument(
        "--authorized-keys",
        required=True,
        metavar="FILE",
        help="The public keys that may log in, one per line, as in "
        "~/.ssh/authorized_keys (required: there is no login without a key)",
    )
    parser.add_argument(
        "--host-key",
        default=None,
        help="Path to the SSH host key, made (mode 0600) if missing "
        "(default: ~/.config/ic-basilisk-toolkit/sshd_host_key)",
    )

    args = parser.parse_args()

    try:
        asyncio.run(
            async_main(
                args.canister,
                args.network,
                args.port,
                args.host_key or default_host_key_path(),
                args.identity,
                args.authorized_keys,
            )
        )
    except KeyboardInterrupt:
        print("\nbasilisk sshd stopped.", file=sys.stderr)
    except OSError as e:
        if "Address already in use" in str(e):
            print(
                f"Error: port {args.port} already in use. Try --port <other>",
                file=sys.stderr,
            )
            sys.exit(1)
        raise


if __name__ == "__main__":
    main()
