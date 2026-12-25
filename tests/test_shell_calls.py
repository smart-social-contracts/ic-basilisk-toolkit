"""
Shell: which icp calls are sent again, and what %wallet transfer reports.

- A query is tried again after a timeout or a transient error; an update
  call (canister_exec, %wget) is sent once, and a timeout or a transient
  error says it may have run.
- %wallet transfer is a transfer only when the ledger answered Ok. It sends
  created_at_time and a memo of its own, and a transfer whose outcome is not
  known says it may have been made, with both values.

No canister: a stand-in records each icp call.
"""

import json
import subprocess

import pytest

from ic_basilisk_toolkit import shell


class _Icp:
    """subprocess.run stand-in: answers each call with the next behaviour."""

    def __init__(self, *behaviours):
        self.behaviours = list(behaviours)
        self.calls = []

    def __call__(self, argv, *args, **kwargs):
        self.calls.append(list(argv))
        b = self.behaviours.pop(0) if len(self.behaviours) > 1 else self.behaviours[0]
        if b == "timeout":
            raise subprocess.TimeoutExpired(argv, kwargs.get("timeout", 0))
        code, out, err = b
        return subprocess.CompletedProcess(argv, code, out, err)


TRANSIENT = (1, "", "error sending request for url: connection refused")
REPLY = (0, '("done")', "")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(shell._time, "sleep", lambda s: None)
    monkeypatch.setattr(shell, "_IDENTITY", None)


# ---------------------------------------------------------------------------
# Retries: queries only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("behaviour", ["timeout", TRANSIENT])
def test_update_call_is_sent_once(monkeypatch, behaviour):
    icp = _Icp(behaviour, REPLY)
    monkeypatch.setattr(subprocess, "run", icp)
    out = shell.canister_exec("x = 1", "aaaaa-aa", "local")
    assert len(icp.calls) == 1
    assert "may have run" in out


def test_update_error_from_the_canister_has_no_warning(monkeypatch):
    icp = _Icp((1, "", "Error from Canister aaaaa-aa: trapped"))
    monkeypatch.setattr(subprocess, "run", icp)
    out = shell.canister_exec("x = 1", "aaaaa-aa", "local")
    assert len(icp.calls) == 1
    assert "may have run" not in out


@pytest.mark.parametrize("behaviour", ["timeout", TRANSIENT])
def test_query_is_tried_again(monkeypatch, behaviour):
    icp = _Icp(behaviour, REPLY)
    monkeypatch.setattr(subprocess, "run", icp)
    assert shell.canister_query("status", "()", "aaaaa-aa", "local") == "done"
    assert len(icp.calls) == 2
    assert all("--query" in call for call in icp.calls)


def test_wget_is_sent_once(monkeypatch):
    icp = _Icp("timeout", REPLY)
    monkeypatch.setattr(subprocess, "run", icp)
    out = shell._wget("https://example.com/x", "/x", "aaaaa-aa", "local")
    assert len(icp.calls) == 1
    assert "may have run" in out


def test_retry_helper_sends_an_update_once_whatever_it_is_asked(monkeypatch):
    icp = _Icp(TRANSIENT)
    monkeypatch.setattr(subprocess, "run", icp)
    shell._run_icp_with_retries(["icp", "canister", "call", "x", "m"], timeout_s=1)
    assert len(icp.calls) == 1


# ---------------------------------------------------------------------------
# %wallet transfer: reading the ledger's answer
# ---------------------------------------------------------------------------


def test_label_hash():
    assert shell._candid_label_hash("Ok") == 17724
    assert shell._candid_label_hash("Err") == 3456837


@pytest.mark.parametrize(
    "response, outcome",
    [
        ("(variant { 17_724 = 42 : nat })", ("ok", 42)),
        ("(variant { Ok = 1_000 : nat })", ("ok", 1000)),
        (
            "(variant { 3_456_837 = variant { 213_843_325 = record "
            "{ 349_671_467 = 5 : nat } } })",
            "err",
        ),
        ("(variant { Err = variant { TooOld } })", "err"),
        ("(42 : nat)", "unknown"),
        ("", "unknown"),
        ("error: candid_decode error", "unknown"),
    ],
)
def test_transfer_outcome(response, outcome):
    got = shell._transfer_outcome(response)
    if isinstance(outcome, tuple):
        assert got == outcome
    else:
        assert got[0] == outcome


def test_transfer_error_labels_are_named():
    insufficient = shell._candid_label_hash("InsufficientFunds")
    balance = shell._candid_label_hash("balance")
    text = f"(variant {{ 3_456_837 = variant {{ {insufficient} = record {{ {balance} = 5 : nat }} }} }})"
    kind, detail = shell._transfer_outcome(text)
    assert kind == "err"
    assert "InsufficientFunds" in detail and "balance = 5" in detail


SENT = {"created_at_time": 7, "memo": "ab" * 12}


@pytest.mark.parametrize(
    "data, starts, may_have",
    [
        (
            {"replied": True, "response": "(variant { 17_724 = 3 : nat })", **SENT},
            "Transfer successful: block 3",
            False,
        ),
        (
            {"replied": True, "response": "(variant { Err = variant { TooOld } })"},
            "Transfer failed:",
            False,
        ),
        (
            {"replied": False, "error": "Rejection code 2, x", **SENT},
            "Transfer failed",
            True,
        ),
        (
            {"replied": True, "response": "(5 : nat)", **SENT},
            "Transfer outcome unknown",
            True,
        ),
        # What an older shell wrote: ok was True for any answer.
        (
            {"ok": True, "response": "(variant { 3_456_837 = variant { TooOld } })"},
            "Transfer failed:",
            False,
        ),
    ],
)
def test_wallet_transfer_message(data, starts, may_have):
    message = shell._wallet_transfer_message(data)
    assert message.startswith(starts), message
    assert ("may have been made" in message) is may_have
    if may_have and "memo" in data:
        assert data["memo"] in message and "7" in message


# ---------------------------------------------------------------------------
# %wallet transfer: what it sends
# ---------------------------------------------------------------------------


class _FakeIc:
    def __init__(self):
        self.encoded = []

    def time(self):
        return 1_700_000_000_000_000_000

    def candid_encode(self, text):
        self.encoded.append(text)
        return b"DIDL"

    def call_raw(self, *args):
        return ("call_raw", args)

    def candid_decode(self, raw):
        return "(variant { 17_724 = 9 : nat })"


class _CallResult:
    def __init__(self, Ok=None, Err=None):
        self.Ok, self.Err = Ok, Err


def _transfer_code(monkeypatch, **kwargs):
    codes = []

    def fake_exec(code, canister, network):
        codes.append(code)
        return "WALLET_TRANSFER_INITIATED" if len(codes) == 1 else "WALLET_PENDING"

    monkeypatch.setattr(shell, "canister_exec", fake_exec)
    shell._wallet_transfer("ckbtc", "1000 aaaaa-aa", "can", "ic", **kwargs)
    return codes[0]


def _run_callback(code, answer):
    """Run the transfer callback of the generated code, with no canister."""
    written = {}

    class _File:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def write(self, text):
            written[self.path] = written.get(self.path, "") + text

    ic = _FakeIc()
    namespace = {"ic": ic, "open": lambda path, mode="r": _File(path)}
    exec(code.split("# Clear previous result")[0], namespace)
    gen = namespace["_wallet_transfer_cb"]()
    next(gen)
    with pytest.raises(StopIteration):
        gen.send(answer)
    return ic, json.loads(written["/tmp/_wallet_result.txt"])


def test_transfer_sends_created_at_time_and_a_memo(monkeypatch):
    code = _transfer_code(monkeypatch, to_subaccount="01", from_subaccount="02")
    # canister_exec does not escape backslashes: the code must have none.
    assert "\\" not in code
    compile(code, "<transfer>", "exec")
    ic, result = _run_callback(code, _CallResult(Ok=b"reply"))
    text = ic.encoded[0]
    assert f"created_at_time = opt ({ic.time()} : nat64)" in text
    assert "memo = opt vec {" in text
    assert "subaccount = opt vec {" in text and "from_subaccount = opt vec {" in text
    assert result["replied"] is True
    assert result["created_at_time"] == ic.time()
    assert len(bytes.fromhex(result["memo"])) == 12
    assert shell._wallet_transfer_message(result).startswith(
        "Transfer successful: block 9"
    )


def test_two_transfers_have_different_memos(monkeypatch):
    first = _transfer_code(monkeypatch)
    second = _transfer_code(monkeypatch)
    memo = [c.split("'memo': '")[1][:24] for c in (first, second)]
    assert memo[0] != memo[1]


def test_rejected_transfer_says_it_may_have_been_made(monkeypatch):
    code = _transfer_code(monkeypatch)
    _, result = _run_callback(code, _CallResult(Err="Rejection code 6, deadline"))
    assert result["replied"] is False
    message = shell._wallet_transfer_message(result)
    assert "may have been made" in message and result["memo"] in message


def test_invalid_subaccount_is_refused(monkeypatch):
    monkeypatch.setattr(
        shell, "canister_exec", lambda *a: pytest.fail("no canister call")
    )
    out = shell._wallet_transfer(
        "ckbtc", "1000 aaaaa-aa", "c", "ic", to_subaccount="zz"
    )
    assert out.startswith("Invalid target subaccount")
