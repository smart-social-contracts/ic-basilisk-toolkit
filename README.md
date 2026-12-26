# ic-basilisk-toolkit

**Basilisk Toolkit** — A set of ready-made tools on top of [Basilisk](https://github.com/smart-social-contracts/basilisk) CDK for IC Python canisters.

**Live demo:** [https://ic-basilisk.tech/](https://ic-basilisk.tech/).

## Overview

<table>
<tr>
  <td><strong>Task Management</strong></td>
  <td>Create, schedule, and run background tasks</td>
</tr>
<tr><td colspan="2">

```shell
%task create heartbeat every 60s --code "print('alive')"
%task start 1
%task info 1
%task list
```
```python
t = Task(name="sync")
TaskStep(task=t, code="print('syncing...')")
TaskSchedule(task=t, interval=60)
TaskManager().run()
```
</td></tr>
<tr>
  <td><strong>Wallet</strong></td>
  <td>ICRC-1 token registry, transfers, balance tracking</td>
</tr>
<tr><td colspan="2">

```shell
%wallet balance
%wallet transfer ckBTC <principal> 1000
```
```python
w = Wallet()
w.register_token("ckBTC", ledger="mxzaz-...", indexer="n5wcd-...")
yield from w.balance_of("ckBTC")
yield from w.transfer("ckBTC", to_principal, amount=1000)
yield from w.refresh("ckBTC", max_results=50)
w.list_transfers("ckBTC", limit=20)
```
</td></tr>
<tr>
  <td><strong>Encryption</strong></td>
  <td>vetKeys + per-principal envelopes + groups</td>
</tr>
<tr><td colspan="2">

```shell
%vetkey encrypt "secret"
%group create team1
%group add team1 <principal>
```
```python
cs = CryptoService(vetkey_service)
cs.grant_access("my-scope", target_principal, wrapped_dek_hex)  # wrapped client-side
cs.create_group("team")
cs.add_member("team", principal)
cs.grant_group_access("my-scope", "team", wrapped_deks)  # {principal: wrapped hex}
cs.revoke_access("my-scope", principal)
```
</td></tr>
<tr>
  <td><strong>FX</strong></td>
  <td>Exchange rate queries via the IC XRC canister</td>
</tr>
<tr><td colspan="2">

```shell
%fx ICP/USD
```
```python
fx = FXService()
fx.register_pair("ICP", "USD")
yield from fx.refresh()         # fetch latest rates from XRC canister
fx.get_rate("ICP", "USD")       # cached float
fx.get_rate_info("ICP", "USD")  # full info with staleness metadata
```
</td></tr>
<tr>
  <td><strong>Entities</strong></td>
  <td>Persistent ORM via <a href="https://github.com/smart-social-contracts/ic-python-db">ic-python-db</a></td>
</tr>
<tr><td colspan="2">

```shell
%db types
%db list User 10
%db show User 1
%db search User name=alice
%db export User backup.json
%db import backup.json
```
```python
u = User(name="alice")   # auto-persisted on creation
u.name = "bob"           # changes save automatically
bob = User['bob']
bob.friends
```
</td></tr>
<tr>
  <td><strong>Secure ORM</strong></td>
  <td>Sandboxed, Cedar-authorized entity access — plug-and-play</td>
</tr>
<tr><td colspan="2">

```python
class TodoList(SecureEntity):
    title = String(max_length=200)
    owner = String(max_length=64)

orm = setup_secure_orm([TodoList], namespace="TodoApp")

@update
def __shell__(code: str) -> text:
    return orm.shell(code)   # sandboxed REPL; Cedar checks every mutation
```

Users REPL with the native `ic-python-db` API (`TodoList.create(...)`, `TodoList.instances()`,
`TodoList.count()`, `TodoList.find({...})`, `lst.title = "x"` auto-saves) — always
Cedar-filtered to rows the caller may see. Every change crosses a host RPC gated by
Cedar owner policies. See the [todo_list template](templates/todo_list) and
[how the sandbox/Cedar/RPC pipeline works](docs/SECURE_ORM.md).

</td></tr>
<tr>
  <td><strong>Cedar Authorization</strong></td>
  <td>Policy engine wrapper, schema generation, fail-closed decision point</td>
</tr>
<tr><td colspan="2">

```python
from ic_basilisk_toolkit.cedar_engine import CedarEngine

engine = CedarEngine("TodoApp", "User", schema, policies)
engine.load()                      # fail-closed; parses + validates at startup
engine.check(caller, "entity.update", "TodoList", row_id, row)

@query
def __cedar__(query: str) -> text:
    return orm.cedar(query)   # read-only: schema, policies, status
```

Requires the Cedar canister template artifact (`_basilisk_cedar`). Policy text is tracked
in Python (the native module does not export loaded policies). Use ``reload_policies()``
to hot-swap extra permits at runtime; ``__cedar__`` shows what is currently loaded.

</td></tr>
<tr>
  <td><strong>Schema Upgrades</strong></td>
  <td>Pre-deploy schema diff, migration safety, read-only data browsing</td>
</tr>
<tr><td colspan="2">

```shell
basilisk check-upgrade --canister my_app --network ic
```

See <a href="docs/SCHEMA_UPGRADE_CHECKING.md">documentation</a>.

</td></tr>
<tr>
  <td><strong>Logging</strong></td>
  <td>Structured logging via <a href="https://github.com/smart-social-contracts/ic-python-logging">ic-python-logging</a></td>
</tr>
<tr><td colspan="2">

```python
from ic_python_logging import get_logger
logger = get_logger("my_module")
logger.info("processing")
logger.error("failed", exc_info=True)
```
</td></tr>
<tr>
  <td><strong>HTTP Fetch</strong></td>
  <td>Download a URL into the canister filesystem</td>
</tr>
<tr><td colspan="2">

```shell
%wget https://example.com/data.json /data.json
```
```python
yield from wget("https://example.com/data.json", "/data.json")
run("/data.json")  # execute a downloaded Python script
```
</td></tr>
<tr>
  <td><strong>File Transfer</strong></td>
  <td>Move files between local machine and canister</td>
</tr>
<tr><td colspan="2">

```shell
%put local_script.py /app/script.py
%get /app/output.json result.json
```
</td></tr>
<tr>
  <td><strong>Interactive Shell</strong></td>
  <td>REPL for live canister interaction</td>
</tr>
<tr><td colspan="2">

```shell
basilisk-toolkit shell --canister my_app --network ic
basilisk-toolkit exec --canister my_app 'print(ic.time())'
```
</td></tr>
<tr>
  <td><strong>SFTP</strong></td>
  <td>Browse and edit canister filesystem over SSH</td>
</tr>
<tr><td colspan="2">

```shell
basilisk-toolkit sshd --canister my_app --network ic --authorized-keys ~/.ssh/authorized_keys
sftp -P 2222 localhost
ssh -p 2222 localhost
```
</td></tr>
</table>

Type `:help` inside the shell for full command reference, or see the [todo_list template](templates/todo_list) for a working example project.

## Templates

Example canisters to start your own project from. They show how the toolkit fits together;
read a template's README, and its code, before you deploy it with your own identity.

- [**Tip Jar**](templates/tip_jar) — being rewritten for the current toolkit; it comes back in a later release.
- [**Todo List**](templates/todo_list) — multi-user todo lists with sandboxed REPL and Cedar owner-only authorization, built on `SecureEntity`. Backend-only; the smallest secure-ORM example.

The file registry, which used to be a template here, has its own repository:
[smart-social-contracts/file-registry](https://github.com/smart-social-contracts/file-registry).

## Website

[`website/`](website/) is the static landing page at [ic-basilisk.tech](https://ic-basilisk.tech/) — it introduces basilisk and this toolkit and links out to the live template demos. Pure assets canister, no backend.

## Installation

```bash
pip install ic-basilisk-toolkit
```

For shell/SFTP support (requires `asyncssh`):
```bash
pip install ic-basilisk-toolkit[shell]
```

## CLI Usage

```
basilisk-toolkit exec 'print("hello")'                    # Execute code on canister
basilisk-toolkit shell --canister my_app --network ic      # Interactive shell
basilisk-toolkit sshd --canister my_app --network ic \
    --authorized-keys ~/.ssh/authorized_keys               # SSH/SFTP server
```

## Schema Upgrade Checking & Data Browsing

See [docs/SCHEMA_UPGRADE_CHECKING.md](docs/SCHEMA_UPGRADE_CHECKING.md) for the full guide on pre-deploy schema diffing, step-by-step migration examples, verbose mode, on-chain enforcement, and the read-only `__browse__` query API.

> **sshd:** listens on 127.0.0.1 only and lets in only the keys of the file given with `--authorized-keys` (no passwords). Anyone with such a key acts on the canister with the identity sshd was started with. A session reaches the canister and nothing else on your machine: `!`, `%get`, `%put`, `%db export <Type> <file>`, `%db import` and `%vetkey encrypt`/`decrypt` are refused, and SFTP acts on the canister's files only. The host key is kept in `~/.config/ic-basilisk-toolkit/sshd_host_key` (mode 0600); check its fingerprint, which sshd prints, the first time you connect.

## Dependencies

- [ic-basilisk](https://github.com/smart-social-contracts/basilisk) — CDK (types, decorators, `ic.*` API)
- [ic-python-db](https://github.com/smart-social-contracts/ic-python-db) — Persistent entity ORM
- [ic-python-logging](https://github.com/smart-social-contracts/ic-python-logging) — Structured logging

## IC tests

The IC Tests workflow (`.github/workflows/test-ic.yml`) builds the test canister
in `tests/test_canister`, installs it on a local network in each job and runs the
canister tests against it. The same, by hand, from the repository root:

```bash
pip install ic-basilisk ic-python-db ic-python-logging pytest asyncssh && pip install -e .
(cd tests/test_canister && CANISTER_CANDID_PATH=./shell_test.did python -m basilisk shell_test src/main.py)
export ICP_PROJECT_ROOT=$PWD/tests/test_canister   # icp finds the test canister's network here
icp network start -d
icp deploy shell_test
export BASILISK_TEST_CANISTER=$(icp canister status shell_test --id-only) BASILISK_TEST_NETWORK=local
PYTHONPATH=. python -m pytest tests/test_tasks.py -v -m "not mainnet" -o addopts=
icp network stop
```

Without those variables the canister tests use `shell_test` on the local network, and skip
when they cannot reach it: a bare `pytest` never calls a live canister. The tests never change
the default icp identity.

Tests marked `mainnet` call canisters that only IC mainnet has: the exchange rate
canister (`tests/test_fx.py`) and the ckBTC, ckUSDC and ckETH ledgers and indexes
(`tests/test_wallet_shell.py`). The workflow leaves them out. To run them by hand,
install the test canister on a mainnet canister you control, then:

```bash
BASILISK_TEST_CANISTER=<canister-id> BASILISK_TEST_NETWORK=ic \
  PYTHONPATH=. python -m pytest -m mainnet -v -o addopts=
```

## Disclaimer

**This software is not production-ready.** Do not deploy to mainnet or use with real assets or canister state you cannot afford to lose.

This software is in early development (alpha). It may contain bugs, breaking changes, and unknown security vulnerabilities. It has not undergone an independent security audit. **Use at your own risk** — see the Basilisk [disclaimer](https://github.com/smart-social-contracts/basilisk#disclaimer) for additional context.

- Not recommended for production deployments on the Internet Computer
- No guarantee of correctness, availability, or security
- APIs and behavior may change without notice

## License

MIT — see [LICENSE](LICENSE).
