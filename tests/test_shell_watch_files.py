"""Watch mode: the outbox has no fixed name in /tmp, and the files it writes
are private (mode 0600) and never written through a symbolic link."""

import os
import stat
import sys
import time

import pytest

from ic_basilisk_toolkit import shell


def test_default_outbox_is_next_to_the_inbox(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(
        shell, "run_watch", lambda c, n, inbox, outbox: seen.update(o=outbox)
    )
    for name in ("_NO_LOCAL", "_IDENTITY", "_VERBOSE", "_RAW_OUTPUT"):
        monkeypatch.setattr(shell, name, getattr(shell, name))
    inbox = str(tmp_path / "inbox")
    monkeypatch.setattr(
        sys, "argv", ["basilisk-shell", "--canister", "c", "--watch", inbox]
    )
    shell.main()
    assert seen["o"] == inbox + ".out"


def test_no_fixed_file_in_tmp():
    import inspect

    from ic_basilisk_toolkit import sshd

    assert "/tmp/basilisk_shell_out" not in inspect.getsource(shell)
    assert "/tmp/basilisk_host_key" not in inspect.getsource(sshd)
    assert "StrictHostKeyChecking" not in inspect.getsource(sshd)


def _watch_until_quit(monkeypatch, inbox, outbox):
    """Run watch mode; the first poll finds ":q" in the inbox."""

    def sleep(seconds):
        with open(inbox, "w") as f:
            f.write(":q")
        later = time.time() + 10
        os.utime(inbox, (later, later))

    monkeypatch.setattr(time, "sleep", sleep)
    shell.run_watch("c", "local", inbox, outbox)


def test_watch_files_are_private(monkeypatch, tmp_path):
    inbox, outbox = str(tmp_path / "in"), str(tmp_path / "in.out")
    old = os.umask(0o022)
    try:
        _watch_until_quit(monkeypatch, inbox, outbox)
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(outbox).st_mode) == 0o600
    assert "Session ended." in open(outbox).read()


def test_watch_does_not_write_through_a_link(monkeypatch, tmp_path):
    target = tmp_path / "elsewhere"
    target.write_text("keep\n")
    outbox = tmp_path / "out"
    outbox.symlink_to(target)
    with pytest.raises(OSError):
        _watch_until_quit(monkeypatch, str(tmp_path / "in"), str(outbox))
    assert target.read_text() == "keep\n"


def test_a_watch_file_that_was_there_becomes_private(tmp_path):
    path = tmp_path / "in"
    path.write_text("x")
    os.chmod(path, 0o644)
    with shell._local_open(str(path), "w", private=True) as f:
        f.write("")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
