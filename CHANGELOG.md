# Changelog

## 0.6.4

0.6.3 was not published. 0.6.4 has its code; what changed is in the repository's templates, tests and docs (below).

**`basilisk sshd` needs `--authorized-keys FILE` (for example `~/.ssh/authorized_keys`): the public keys that may log in. It does not start without one.**

A scope key made with CryptoService.init_scope or %crypto init in 0.6.2 or earlier was not wrapped. Treat it as known to others: give the data under that scope a new key, wrapped by a client.

### sshd

- Listens on 127.0.0.1 only, with no option for another address. Logs in only a key from `--authorized-keys`: no password, keyboard-interactive, host-based or GSSAPI login, and no port, agent or X11 forwarding.
- The host key is `~/.config/ic-basilisk-toolkit/sshd_host_key` (ed25519, mode 0600, made on the first start; `--host-key` names another). sshd prints its fingerprint: check it the first time you connect. It is a new key, so ssh reports a changed host key once; remove the old entry with `ssh-keygen -R '[localhost]:2222'`.
- A session reaches its canister and nothing else on the machine sshd runs on: `!`, `%get`, `%put`, `%db export <Type> <file>`, `%db import` and `%vetkey encrypt`/`decrypt` are refused, and SFTP acts on the canister's files only. Its canister calls use the canister, network and identity sshd was started with.
- `ssh host 'command'` ends when the command does.

### wallet

- `transfer` records a transfer and returns `{"ok": tx_id}` only when the ledger answered Ok. Anything else returns `{"err": ...}` and records nothing. With `"outcome_unknown": True` (a rejected call, or an answer that could not be read) the transfer may have been made: look in the ledger's history for the `created_at_time` and `memo` the result gives, or send it again with both, which the ledger refuses as a Duplicate if it was made.
- Every transfer is sent with `created_at_time` and a memo of its own; `transfer()` takes `created_at_time`.
- When the ledger does not answer, `balance_of` returns the last known balance as a `LastKnown` (an int with `stale` and `error`), or None if none is known, and `fee` the registered fee as a `LastKnown`; the cached balance stays as it was. `balance_of` for a subaccount no longer writes the default account's cached balance.
- `refresh` keeps cached balances the ledger did not give and lists why in `errors`; an indexer record that cannot be read is left for the next refresh instead of being recorded as 0.
- FX: `human_rate` is None for a pair with no rate yet.

### crypto

- `CryptoService.init_scope` raises `NotImplementedError` and `%crypto init` refuses; both store nothing. Store envelopes with keys a client wrapped, with `grant_access` or `grant_many`.

### shell

- Only queries are sent again after a timeout or a transient error. An update call is sent once; after a timeout it says it may have run.
- `%wallet transfer` reports a transfer only when the ledger answered Ok, sends `created_at_time` and a memo, and gives both when the outcome is not known. `--sub` and `--from-sub` work.
- Watch mode writes its outbox next to the inbox (`<inbox>.out`) unless `--outbox` names one; both files have mode 0600 and are never written through a symbolic link.
- New flags: `--no-local` (what sshd starts) and `--code=TEXT`, the long form of `-c`.
- `clear` clears the screen without starting a process.

### Secure ORM

- `SecureORM.shell` keeps at most 7 sandboxes, closing the one used longest ago; the anonymous principal gets none; a sandbox whose budget ran out starts again on the next call.
- Creating a row checks `entity.update` on every parent it names; deleting a row checks `entity.delete` on each child first.

### templates

- `templates/file_registry` and `templates/tip_jar` hold only a README. The file registry has its own repository, [smart-social-contracts/file-registry](https://github.com/smart-social-contracts/file-registry); the Tip Jar example is being rewritten and comes back in a later release.
- todo_list: `browse` is off, it needs ic-basilisk 0.15.2 or later, and its smoke test calls the second identity with `--identity` instead of switching the default one.

### Other

- TaskManager arms each task once.
- Cedar uids escape the ids they hold.
- The vendored sandbox host refuses a non-finite number in a field with declared limits.
- CI: the release, test and lint workflows use actions pinned by commit and check out with a read-only token; the release tools are pinned by version.
- The tests default to the local test canister and never change the default icp identity. The sdist no longer includes them: run them from a checkout.
