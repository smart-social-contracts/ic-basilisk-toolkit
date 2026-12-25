# Tip Jar — Basilisk Template

A full-stack canister template demonstrating all major [basilisk](https://github.com/smart-social-contracts/basilisk) features on the Internet Computer.

## Features

| Feature | Files |
|---|---|
| **Database ORM** — persistent entities via `ic-python-db` | `models.py` |
| **ICRC-1 Wallet** — token balance, transfer, indexer sync | `services.py`, `endpoints.py` |
| **FX Rates** — IC Exchange Rate Canister queries | `services.py`, `endpoints.py` |
| **On-chain Encryption** — vetKeys + CryptoService (the secret notes only show the API: see below) | `services.py`, `endpoints.py` |
| **HTTP Outcalls** — fetch web pages from a canister | `endpoints.py` |
| **Persistent Filesystem** — read/write files that survive upgrades | `endpoints.py` |
| **Timers** — one-shot and periodic scheduling | `endpoints.py` |
| **Guards** — controller-only methods (see below) | `main.py` |
| **Interactive Shell** — `basilisk shell` / `basilisk exec` | `main.py` |
| **Lifecycle Hooks** — `@init`, `@post_upgrade` | `main.py` |
| **Frontend** — vanilla HTML/JS/CSS with `@dfinity/agent` | `src/frontend/` |

## Project Structure

```
src/
  backend/
    main.py        — entry point: DB setup, the controller-only methods, shell, lifecycle hooks
    models.py      — entity definitions (Donor, TipMessage)
    services.py    — wallet, FX, encryption service setup
    endpoints.py   — the methods anyone may call, and the bodies of the controller-only ones
  frontend/
    assets/
      index.html   — single-page UI
      app.js       — IC agent calls to backend
      style.css    — dark-theme styling
icp.yaml           — IC project config (backend + frontend canisters)
```

## Quick Start

Requires [icp-cli](https://github.com/dfinity/icp-cli).

```bash
# 1. Start a local IC replica
icp network start -d

# 2. Deploy both canisters
icp deploy

# 3. Try it out
icp canister call tip_jar_backend status
# A tip: register it (name, amount in the token's smallest unit, message, "public" or "secret", token), send the
# tokens to the canister, then verify it with the pending_id the first call returned. A tip counts once its transfer
# is on the token's ledger (on a network that has that ledger and its indexer).
icp canister call tip_jar_backend register_tip '("Alice", 100_000 : nat64, "Hello world!", "public", "ICP")'
icp canister call tip_jar_backend verify_tip '(1 : nat64)'
icp canister call tip_jar_backend get_leaderboard
icp canister call tip_jar_backend get_messages '(10 : nat64)'
icp canister call tip_jar_backend submit_secret_note '("Alice", "for the owner")'   # read back by a controller only

# 4. Open the frontend
echo "http://$(icp canister id tip_jar_frontend).localhost:4943"

# 5. Interactive shell
basilisk shell --canister tip_jar_backend

# 6. One-shot exec
basilisk exec --canister tip_jar_backend 'print([d.name for d in Donor.instances()])'
```

## Who may call what

- **Controllers of the canister only** (declared in `main.py` with `guard_against_non_controllers`): `withdraw`,
  `read_secret_notes`, `read_file_endpoint`, `list_files`, `write_file_endpoint`, `download_page` (each call attaches
  30 billion cycles to an HTTP outcall), `start_fx_timer`, `schedule_once` and `__shell__`. A method is declared once:
  the build keeps the first declaration of a name it reads, so `endpoints.py` holds their bodies under names of their
  own (`_withdraw`, …), not a second, unguarded declaration.
- **Anyone, at the canister's cost**: `refresh_fx` (the Exchange Rate Canister charges every call), `refresh_wallet`,
  `check_balance` and `get_public_key`. Each call costs the canister cycles, whoever makes it; keep cycles on it, or
  guard them too in your own canister.
- **Anyone**: the tip, message and read methods (`register_tip`, `verify_tip`, `submit_secret_note`, `get_*`,
  `status`, `whoami`).
- `__browse__` is off (`__basilisk_features__ = ["shell"]`): basilisk's `__browse__` answers every caller with the
  canister's stable memory, the secret notes included.

### The secret notes are not secret

`submit_secret_note` stores a note XOR-ed with a key that is a constant in the source (the sha256 of a fixed text).
That protects nothing: anyone with the source and the stored bytes reads the note. It only shows the API. Real secret
notes need a key from vetKeys, and, end to end, encryption on the client side.

## Async Endpoints (inter-canister calls)

Endpoints that call other canisters use Python generators with `yield`:

```python
@update
def check_balance(token_name: text) -> Async[text]:
    balance = yield wallet.balance_of(token_name)
    return json.dumps({"token": token_name, "balance": balance})
```

The `yield` suspends the Python function while the IC processes the
inter-canister call, then resumes with the result.

## Deploy to Mainnet

```bash
icp deploy -e ic
```

## Learn More

- [basilisk documentation](https://github.com/smart-social-contracts/basilisk)
- [Internet Computer docs](https://internetcomputer.org/docs)
- [ic-python-db](https://github.com/smart-social-contracts/ic-python-db)
