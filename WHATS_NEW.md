# What's New in Runner 2.0

Runner 2.0 is a ground-up rewrite that modernises every layer of the original tool — from the SSH transport layer all the way up to the command-line interface. Here is a complete breakdown of every improvement.

---

## 1. Async Architecture — asyncssh vs paramiko threading

**Before:** The original runner used `paramiko` with a `ThreadPoolExecutor`. Each SSH connection consumed an OS thread, and Python's GIL made true parallelism difficult. Under heavy load (50+ hosts), thread overhead and context-switching caused significant latency, and stack traces from worker threads were hard to attribute to a specific host.

**Now:** Runner 2.0 uses `asyncssh`, a pure-Python async SSH library built on `asyncio`. A single event loop manages hundreds of concurrent connections without spawning OS threads. An `asyncio.Semaphore` controls the concurrency ceiling (`max_connections`). The result is lower memory usage, lower CPU overhead, and dramatically faster wall-clock time across large fleets.

```
# Runner 1.x: one thread per host
with ThreadPoolExecutor(max_workers=N) as pool:
    futures = [pool.submit(ssh_run, host, cmd) for host in hosts]

# Runner 2.0: single event loop, bounded concurrency
semaphore = asyncio.Semaphore(max_connections)
results = await asyncio.gather(*[run_under_sem(host) for host in hosts])
```

---

## 2. Modern CLI — Typer vs argparse, subcommands, shell completion

**Before:** The original runner used Python's `argparse` with a flat flag namespace. All operations (exec, copy, history) were mixed together under one command. There was no shell completion, and `--help` output was plain text.

**Now:** Runner 2.0 uses [Typer](https://typer.tiangolo.com/), built on Click, with a rich subcommand hierarchy:

```
runner exec        # run commands
runner copy        # upload files
runner download    # download files
runner inventory   # inspect hosts
runner config      # manage config
runner credentials # manage passwords
runner history     # view run history
```

Every subcommand has its own `--help` with Rich-formatted output. Shell completion for bash, zsh, and fish is available via `runner --install-completion`.

---

## 3. Rich Terminal Output — live progress bar, coloured tables, structured display

**Before:** The original runner printed plain text lines with no visual structure. On large fleets, output from different hosts interleaved in an unreadable stream.

**Now:** Runner 2.0 uses the [Rich](https://rich.readthedocs.io/) library throughout:

- **Live progress bar** — shows how many hosts have finished while the run is in progress.
- **Per-host colour coding** — hostnames in cyan, success in green, failures in red.
- **Structured summary table** — a sortable Rich table at the end of every run, showing host, status, duration, and command count.
- **Inventory tables** — `runner inventory list` renders the inventory as a formatted table with columns for groups, tags, user, port, and jump host.
- **Syntax-highlighted config** — `runner config show` renders `config.toml` with TOML syntax highlighting.

---

## 4. Structured Inventory — YAML groups/tags vs flat hosts file

**Before:** The original runner read hosts from a plain text file, one hostname per line. There was no concept of groups, tags, or per-host SSH configuration. Targeting a subset of hosts required editing the file or passing a separate list.

**Now:** Runner 2.0 reads a YAML inventory with full group and tag support:

```yaml
groups:
  web:
    hosts: [web01.example.com, web02.example.com]
    tags: [production, nginx]
    vars:
      ssh_user: deploy

  db:
    hosts: [db01.example.com]
    tags: [production, postgres]
    vars:
      ssh_user: postgres
      jump_host: bastion.example.com
```

Target hosts using:
- `--group web` — all hosts in a group
- `--tag production` — all hosts with a tag (across groups)
- `--regex 'web0[123]'` — hostname pattern matching
- `--targets host1,host2` — explicit list (supports ad-hoc hosts not in inventory)

---

## 5. Secure Credential Management — system keychain vs env vars / custom encryption

**Before:** The original runner required either passing `--password` on the command line (visible in `ps` output and shell history) or setting `RUNNER_PASSWORD` in the environment (visible to any process running as the same user). Some deployments used a custom symmetric encryption scheme stored in a file.

**Now:** Runner 2.0 integrates with the [keyring](https://pypi.org/project/keyring/) library, which uses:
- **macOS:** Keychain
- **Linux (GNOME):** libsecret / GNOME Keyring
- **Linux (KDE):** KWallet
- **Windows:** Windows Credential Manager

```bash
# Store once — never type it again
runner credentials set --user deploy

# Runner retrieves it automatically at run time
runner exec -c 'whoami' -g web -u deploy
```

Environment variables (`RUNNER_USERNAME`, `RUNNER_PASSWORD`) are still supported as a fallback for CI/CD pipelines where a GUI keychain is unavailable.

---

## 6. Native SFTP — asyncssh SFTP vs paramiko-scp

**Before:** The original runner used `paramiko-scp`, a third-party wrapper that implemented SCP (an obsolete protocol) over paramiko's transport layer. It did not support directory uploads and had known issues with large files.

**Now:** Runner 2.0 uses `asyncssh`'s native async SFTP client, which supports:
- Recursive directory upload and download
- Large files (no buffering issues)
- Proper error reporting per file
- Full async operation (no blocking I/O)

```bash
runner copy ./dist/ /opt/app -g web       # upload directory
runner download /var/log/app.log ./logs -g web  # download from all hosts
```

Downloads are saved to `<local_path>/<hostname>/` so results from different hosts never collide.

---

## 7. SSH Agent & Jump Host — native support vs external starttunnel script

**Before:** The original runner required a separate helper script (`starttunnel`) to establish SSH tunnels for hosts behind a bastion. SSH agent forwarding was implemented manually by passing the agent socket path through paramiko's transport.

**Now:** Runner 2.0 handles both transparently:

**SSH agent:** asyncssh auto-detects the running agent via `SSH_AUTH_SOCK`. Set `use_agent = true` in config (the default) and runner will use whatever keys your agent has loaded.

**Jump host:** Add `jump_host: bastion.example.com` to inventory `vars`. Runner opens the tunnel connection first, then passes `tunnel=` to the inner asyncssh connection — no external scripts needed.

```yaml
vars:
  jump_host: bastion.example.com
```

```bash
runner exec -c 'hostname' -g internal   # tunnels automatically
```

---

## 8. Clean Sudo — sudo -S vs fragile prompt-scraping

**Before:** The original runner's sudo support worked by capturing the sudo password prompt in the remote command's stdout and writing the password to stdin based on string matching. This broke whenever the prompt format changed or locale settings varied.

**Now:** Runner 2.0 uses `sudo -S -p ''`:

- `-S` tells sudo to read the password from stdin
- `-p ''` suppresses the prompt entirely (no string-matching required)
- The password is piped cleanly via asyncssh's `input=` parameter

```bash
runner exec -c 'systemctl restart nginx' -g web --sudo
```

---

## 9. Run History — JSON audit log

**Before:** The original runner produced no persistent record of past runs. If something went wrong, you had to re-run the command or search shell history.

**Now:** Runner 2.0 saves a JSON record of every run to `~/.runner/history/`. Each file is named `{YYYY-MM-DD}-{run_id}.json` for easy chronological sorting.

```bash
runner history list           # see recent runs in a table
runner history show 3f7a1b2c  # full detail for a specific run
```

Each record includes the commands run, every target host, per-host per-command stdout/stderr/exit code, and total duration.

---

## 10. Configuration File — TOML config vs no config

**Before:** The original runner had no persistent configuration. Every option (username, key path, inventory path, concurrency) had to be passed as a flag on every invocation.

**Now:** Runner 2.0 uses a TOML configuration file at `~/.runner/config.toml`:

```toml
[defaults]
username = "deploy"
key_file = "~/.ssh/id_rsa"
use_agent = true
timeout = 10
command_timeout = 60
max_connections = 50
inventory_path = "~/.runner/inventory.yaml"
history_enabled = true
```

Run `runner config init` to create it, `runner config show` to view it, and `runner config set key value` to update individual keys.

---

## 11. Python Version — Python 3.11+ vs Python 2.7

**Before:** The original runner targeted Python 2.7 with Python 3 compatibility shims. It could not use `asyncio`, f-strings, dataclasses, `pathlib`, or any modern standard library features without workarounds.

**Now:** Runner 2.0 requires Python 3.11+, enabling:
- `asyncio` and `asyncssh` for async SSH
- Dataclasses for structured configuration and result objects
- `pathlib.Path` for all file system operations
- `match` / `case` syntax where appropriate
- PEP 604 union types (`str | Path`, `dict | None`)
- Built-in `tomllib` (via the `toml` package for writing)
- Full type annotation support throughout

---

## Migration Guide

The following table maps common runner 1.x invocations to runner 2.0 equivalents.

| Runner 1.x | Runner 2.0 |
|-----------|-----------|
| `runner -c 'uptime' -H hosts.txt` | `runner exec -c 'uptime' -i inventory.yaml -g all` |
| `runner -c 'cmd' -h host1,host2` | `runner exec -c 'cmd' -t host1,host2` |
| `runner -c 'cmd' -H hosts.txt --sudo` | `runner exec -c 'cmd' -g <group> --sudo` |
| `runner -c 'cmd' --user deploy` | `runner exec -c 'cmd' -g <group> -u deploy` |
| `runner -c 'cmd' --key ~/.ssh/id` | `runner exec -c 'cmd' -g <group> -k ~/.ssh/id` |
| `RUNNER_PASSWORD=secret runner ...` | `runner credentials set --user deploy` (store once) |
| `starttunnel bastion; runner -c ...` | Declare `jump_host: bastion` in inventory `vars` |
| `runner --scp file host:/path` | `runner copy ./file /path -t host` |
| `runner --workers 20 -c cmd ...` | `runner exec -c cmd ... --threads 20` |
| (no equivalent) | `runner history list` |
| (no equivalent) | `runner config init` |
| (no equivalent) | `runner inventory groups` |
