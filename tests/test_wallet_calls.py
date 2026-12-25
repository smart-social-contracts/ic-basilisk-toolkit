"""
Wallet: what a ledger or indexer answer becomes, under CPython, with a
stand-in ledger (no canister).

- transfer: only the ledger's Ok is a transfer and only then is one recorded.
  An Err, a rejected call or an answer that cannot be read is an error; the
  error says whether the call was rejected and that the transfer may have
  been made. Every transfer is sent with created_at_time and a memo.
- balance_of, fee and refresh: a failed call keeps the last known value and
  says so; it never reads as 0.
- An indexer record that cannot be read is not recorded.
"""

import json

import pytest
from ic_python_db import Database, MemoryStorage

from ic_basilisk_toolkit import wallet as wallet_module
from ic_basilisk_toolkit.entities import (
    Token,
    WalletBalance,
    WalletSubaccount,
    WalletTransfer,
)
from ic_basilisk_toolkit.wallet import LastKnown, Wallet

CANISTER = "aaaaa-aa"
OTHER = "2vxsx-fae"
NOW = 1_700_000_000_000_000_000


class CallResult:
    def __init__(self, Ok=None, Err=None):
        self.Ok = Ok
        self.Err = Err


class FakeIc:
    def id(self):
        return wallet_module.Principal.from_str(CANISTER)

    def time(self):
        return NOW


class FakeLedger:
    sent = []

    def __init__(self, principal):
        pass

    def icrc1_transfer(self, args):
        FakeLedger.sent.append(args)
        return ("icrc1_transfer", args)

    def icrc1_balance_of(self, account):
        return ("icrc1_balance_of", account)

    def icrc1_fee(self):
        return ("icrc1_fee",)


class FakeIndexer:
    def __init__(self, principal):
        pass

    def get_account_transactions(self, request):
        return ("get_account_transactions", request)


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    try:
        db = Database.get_instance()
    except Exception:
        db = Database.init(db_storage=MemoryStorage())
    db.clear()
    monkeypatch.setattr(wallet_module, "ic", FakeIc())
    monkeypatch.setattr(wallet_module, "ICRCLedger", FakeLedger)
    monkeypatch.setattr(wallet_module, "ICRCIndexer", FakeIndexer)
    monkeypatch.setattr(Wallet, "_pre_transfer_hook", None)
    FakeLedger.sent = []
    yield
    db.clear()


@pytest.fixture
def wallet():
    w = Wallet()
    w.register_token(
        "ckBTC",
        ledger="mxzaz-hqaaa-aaaar-qaada-cai",
        indexer="n5wcd-faaaa-aaaar-qaaea-cai",
        decimals=8,
        fee=10,
    )
    return w


def drive(gen, *answers):
    """Run an async wallet call, giving each yielded call the next answer."""
    try:
        next(gen)
        for answer in answers:
            gen.send(answer)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("the call asked for more answers than given")


def transfers():
    return [(t.tx_id, t.amount) for t in WalletTransfer.instances()]


def cached(principal=CANISTER):
    return [b.amount for b in WalletBalance.instances() if b.principal == principal]


# ---------------------------------------------------------------------------
# transfer
# ---------------------------------------------------------------------------


def test_transfer_ok_is_recorded(wallet):
    result = drive(wallet.transfer("ckBTC", OTHER, 1000), CallResult(Ok={"Ok": 7}))
    assert result["ok"] == 7
    assert transfers() == [("7", 1000)]


def test_rejected_transfer_is_an_error_and_not_recorded(wallet):
    result = drive(
        wallet.transfer("ckBTC", OTHER, 1000),
        CallResult(Err="SysUnknown: deadline expired"),
    )
    assert "ok" not in result
    assert result["rejected"] is True
    assert result["outcome_unknown"] is True
    # A string, which the vault shows as it is.
    assert isinstance(result["err"], str)
    assert "rejected" in result["err"]
    assert "may have been made" in result["err"]
    assert str(NOW) in result["err"] and result["memo"] in result["err"]
    assert transfers() == []


def test_call_with_no_answer_is_an_error(wallet):
    result = drive(wallet.transfer("ckBTC", OTHER, 1000), CallResult())
    assert result["rejected"] is True and "ok" not in result
    assert transfers() == []


@pytest.mark.parametrize("answer", ["5", 5, {"Neither": 1}, ["Ok", 5]])
def test_unreadable_transfer_answer_is_an_error(wallet, answer):
    result = drive(wallet.transfer("ckBTC", OTHER, 1000), CallResult(Ok=answer))
    assert "ok" not in result
    assert result["rejected"] is False and result["outcome_unknown"] is True
    assert "may have been made" in result["err"]
    assert transfers() == []


@pytest.mark.parametrize(
    "err",
    [
        {"InsufficientFunds": {"balance": 3}},
        {"Duplicate": {"duplicate_of": 7}},
        {"TemporarilyUnavailable": None},
    ],
)
def test_ledger_err_is_an_error_and_not_recorded(wallet, err):
    result = drive(wallet.transfer("ckBTC", OTHER, 1000), CallResult(Ok={"Err": err}))
    assert result["err"] == err
    assert result["rejected"] is False
    assert "outcome_unknown" not in result
    assert transfers() == []


def test_transfer_sends_created_at_time_and_a_memo(wallet):
    result = drive(wallet.transfer("ckBTC", OTHER, 1000), CallResult(Ok={"Ok": 1}))
    sent = FakeLedger.sent[-1]
    assert sent["created_at_time"] == NOW
    assert sent["memo"][:8] == NOW.to_bytes(8, "big") and len(sent["memo"]) == 12
    assert result["created_at_time"] == NOW
    assert result["memo"] == sent["memo"].hex()


def test_two_transfers_at_the_same_time_get_different_memos(wallet):
    """Two payments meant twice, in one round (one ic.time()), are not one."""
    first = drive(wallet.transfer("ckBTC", OTHER, 1000), CallResult(Ok={"Ok": 1}))
    second = drive(wallet.transfer("ckBTC", OTHER, 1000), CallResult(Ok={"Ok": 2}))
    assert first["created_at_time"] == second["created_at_time"] == NOW
    assert first["memo"] != second["memo"]
    a, b = FakeLedger.sent
    assert a["memo"] != b["memo"]
    assert transfers() == [("1", 1000), ("2", 1000)]


def test_transfer_sent_again_with_the_same_time_and_memo(wallet):
    first = drive(
        wallet.transfer("ckBTC", OTHER, 1000), CallResult(Err="SysTransient: x")
    )
    drive(
        wallet.transfer(
            "ckBTC",
            OTHER,
            1000,
            memo=bytes.fromhex(first["memo"]),
            created_at_time=first["created_at_time"],
        ),
        CallResult(Ok={"Err": {"Duplicate": {"duplicate_of": 9}}}),
    )
    a, b = FakeLedger.sent
    assert (a["created_at_time"], a["memo"]) == (b["created_at_time"], b["memo"])
    assert transfers() == []


def test_callers_memo_is_sent_as_given(wallet):
    drive(
        wallet.transfer("ckBTC", OTHER, 1000, memo=b"inv-17"),
        CallResult(Ok={"Ok": 1}),
    )
    assert FakeLedger.sent[-1]["memo"] == b"inv-17"


# ---------------------------------------------------------------------------
# balance_of, fee
# ---------------------------------------------------------------------------


def test_balance_ok_updates_the_cache(wallet):
    assert drive(wallet.balance_of("ckBTC"), CallResult(Ok=700)) == 700
    assert cached() == [700]


@pytest.mark.parametrize(
    "answer", [CallResult(Err="CanisterError: trapped"), CallResult(Ok="n/a")]
)
def test_failed_balance_keeps_the_last_known(wallet, answer):
    drive(wallet.balance_of("ckBTC"), CallResult(Ok=700))
    balance = drive(wallet.balance_of("ckBTC"), answer)
    assert balance == 700
    assert isinstance(balance, LastKnown) and balance.stale
    assert "ckBTC balance not read" in balance.error
    assert cached() == [700]
    assert json.dumps({"amount": balance}) == '{"amount": 700}'
    # The canister's json stub writes str() of an int.
    assert str(balance) == repr(balance) == "700"


def test_failed_balance_with_none_known_is_none(wallet):
    assert drive(wallet.balance_of("ckBTC"), CallResult(Err="x")) is None
    assert cached() == []


def test_subaccount_balance_leaves_the_default_cache(wallet):
    drive(wallet.balance_of("ckBTC"), CallResult(Ok=700))
    sub = bytes(32)
    assert drive(wallet.balance_of("ckBTC", subaccount=sub), CallResult(Ok=5)) == 5
    assert cached() == [700]


def test_failed_fee_is_the_registered_fee(wallet):
    fee = drive(wallet.fee("ckBTC"), CallResult(Err="x"))
    assert fee == 10 and isinstance(fee, LastKnown)
    assert drive(wallet.fee("ckBTC"), CallResult(Ok=12)) == 12


# ---------------------------------------------------------------------------
# refresh
# ---------------------------------------------------------------------------


def _indexer_answer(*records):
    return CallResult(Ok={"Ok": {"balance": 0, "transactions": list(records)}})


def _record(tx_id, amount, timestamp=NOW):
    return {
        "id": tx_id,
        "transaction": {
            "kind": "mint",
            "timestamp": timestamp,
            "mint": [{"to": {"owner": CANISTER}, "amount": amount}],
        },
    }


def test_refresh_with_a_failed_balance_keeps_the_cache(wallet):
    drive(wallet.balance_of("ckBTC"), CallResult(Ok=700))
    summary = drive(
        wallet.refresh("ckBTC"), CallResult(Err="SysTransient: x"), _indexer_answer()
    )
    assert summary["balance"] == 700
    assert summary["errors"] and "last known kept" in summary["errors"][0]
    assert cached() == [700]


def test_refresh_keeps_a_subaccounts_balance_when_its_call_fails(wallet):
    sub = WalletSubaccount(
        token=Token["ckBTC"], subaccount_hex="00" * 32, label="inv", balance=40
    )
    summary = drive(
        wallet.refresh("ckBTC"),
        CallResult(Ok=700),
        _indexer_answer(),
        CallResult(Err="SysTransient: x"),
        _indexer_answer(),
    )
    assert sub.balance == 40
    assert summary["subaccounts"][0]["balance"] == 40
    assert any(e.startswith("inv:") for e in summary["errors"])


def test_refresh_keeps_a_balance_read_when_only_the_indexer_fails(wallet):
    sub = WalletSubaccount(
        token=Token["ckBTC"], subaccount_hex="00" * 32, label="inv", balance=40
    )
    summary = drive(
        wallet.refresh("ckBTC"),
        CallResult(Ok=700),
        CallResult(Err="SysTransient: indexer"),
        CallResult(Ok=55),
        CallResult(Ok={"Err": "no such account"}),
    )
    assert cached() == [700] and summary["balance"] == 700
    assert sub.balance == 55
    assert summary["subaccounts"][0]["balance"] == 55
    assert len(summary["errors"]) == 2
    assert all("indexer sync failed" in e for e in summary["errors"])
    assert summary["errors"][1].startswith("inv:")


def test_refresh_ok(wallet):
    summary = drive(
        wallet.refresh("ckBTC"), CallResult(Ok=700), _indexer_answer(_record(1, 50))
    )
    assert summary["balance"] == 700 and summary["errors"] == []
    assert summary["new_txs"] == 1
    assert transfers() == [("1", 50)]


def test_unreadable_indexer_record_is_not_recorded(wallet):
    summary = drive(
        wallet.refresh("ckBTC"),
        CallResult(Ok=700),
        _indexer_answer(
            _record(1, 50),
            _record(2, None),
            _record(3, "lots"),
            _record(4, 60, timestamp=None),
        ),
    )
    assert summary["new_txs"] == 1
    assert transfers() == [("1", 50)]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, {}, "lots", "", "1.5", 1.5, True, []])
def test_to_int_refuses_what_is_not_an_amount(value):
    with pytest.raises(ValueError):
        Wallet._to_int(value)


def test_to_int_reads_amounts():
    assert Wallet._to_int(5) == 5
    assert Wallet._to_int("1_000") == 1000


def test_extract_ok_value_marks_a_call_with_no_answer():
    assert Wallet._extract_ok_value(CallResult()) == {"_call_error": "no answer"}
    assert Wallet._extract_ok_value(CallResult(Ok=0)) == 0


# ---------------------------------------------------------------------------
# fx: a pair with no rate never reads as a rate of 0
# ---------------------------------------------------------------------------


def test_fx_pair_with_no_rate_has_no_human_rate():
    from ic_basilisk_toolkit.fx import FXService

    fx = FXService()
    fx.register_pair("BTC", "USD")
    pair = fx.get_pair("BTC", "USD")
    pair.last_error = "XRC unavailable"
    assert fx.list_pairs()[0]["human_rate"] is None
    assert fx.get_rate_info("BTC", "USD")["rate"] is None
    assert fx.get_rate("BTC", "USD") is None
    pair.rate, pair.decimals = 5, 0
    assert fx.list_pairs()[0]["human_rate"] == 5
    pair.rate, pair.decimals = 6_500_000_000_000, 8
    assert fx.get_rate_info("BTC", "USD")["rate"] == 65000.0
