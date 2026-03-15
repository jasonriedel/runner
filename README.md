# runner

**runner** is a modern, parallel SSH fleet execution tool. It lets you run commands, upload files, and download files across tens or hundreds of servers simultaneously — with a beautiful terminal UI, structured inventory, secure credential management, and a full run history.

---

## Table of Contents

1. [What runner does](#what-runner-does)
2. [Installation](#installation)
3. [Quick start](#quick-start)
4. [Commands](#commands)
   - [runner exec](#runner-exec)
   - [runner copy](#runner-copy)
   - [runner download](#runner-download)
   - [runner inventory](#runner-inventory)
   - [runner config](#runner-config)
   - [runner credentials](#runner-credentials)
   - [runner history](#runner-history)
5. [Inventory format](#inventory-format)
6. [Configuration reference](#configuration-reference)
7. [Authentication methods](#authentication-methods)
8. [Host selection methods](#host-selection-methods)
9. [Jump host / bastion configuration](#jump-host--bastion-configuration)

---

## What runner does

- Runs arbitrary shell commands on many remote hosts **in parallel** using async SSH (asyncssh)
- Uploads or downloads files to/from a fleet via SFTP
- Selects target hosts from a YAML inventory using groups, tags, regexes, or explicit host lists
- Displays live progress and colour-coded per-host output in the terminal
- Stores SSH passwords securely in the OS system keychain (macOS Keychain, GNOME Keyring, Windows Credential Store)
- Saves a JSON audit log of every run for later review

---

## Installation

### From PyPI (recommended)

```bash
pip install runner
```

### Development install

```bash
git clone https://github.com/yourorg/runner.git
cd runner
pip install -e .
```

---

## Quick start

```bash
# 1. Create the ~/.runner/ directory and default config
runner config init

# 2. Store your SSH password in the system keychain
runner credentials set --user deploy

# 3. Edit the inventory to match your environment
nano ~/.runner/inventory.yaml

# 4. Run a command across a group of hosts
runner exec -c 'uptime' -g web
```

---

## Commands

### runner exec

Run one or more commands across a fleet of hosts in parallel.

```
runner exec [OPTIONS]
```

**Required option:**

| Option | Description |
|--------|-------------|
| `-c, --command TEXT` | Command(s) to run. Separate multiple commands with commas. |

**Host selection (one required):**

| Option | Description |
|--------|-------------|
| `-g, --group TEXT` | Target all hosts in the named inventory group. |
| `--tag TEXT` | Target hosts carrying the given tag(s), comma-separated. |
| `-r, --regex TEXT` | Target hosts whose hostname matches the regex. |
| `-t, --targets TEXT` | Explicit comma-separated list of hostnames. |

**Authentication:**

| Option | Description |
|--------|-------------|
| `-u, --user TEXT` | SSH username (overrides config and keyring). |
| `-k, --key TEXT` | Path to SSH private key file. |
| `-p, --password TEXT` | SSH password (prefer `runner credentials set` instead). |

**Execution options:**

| Option | Description |
|--------|-------------|
| `-s, --sudo` | Run commands under `sudo`. |
| `-e, --echo` | Echo each command before its output. |
| `-T, --threads INT` | Maximum concurrent SSH connections (default: 50). |
| `--timeout INT` | Connection timeout in seconds (default: 10). |
| `-i, --inventory TEXT` | Path to inventory YAML file. |
| `--no-history` | Do not save this run to history. |

**Examples:**

```bash
# Check uptime on all production hosts
runner exec -c 'uptime' --tag production

# Restart nginx on the web group with sudo
runner exec -c 'systemctl restart nginx' -g web --sudo

# Run two commands in sequence on specific hosts
runner exec -c 'df -h, free -m' -t web01.example.com,web02.example.com

# Use a regex to target hosts
runner exec -c 'hostname' -r 'web0[123]'

# Limit concurrency and show echoed commands
runner exec -c 'id' -g staging --echo --threads 5

# Override inventory and username inline
runner exec -c 'whoami' -g web -i /path/to/inventory.yaml -u admin
```

---

### runner copy

Upload a local file or directory to remote hosts via SFTP.

```
runner copy SOURCE DESTINATION [OPTIONS]
```

| Argument | Description |
|----------|-------------|
| `SOURCE` | Local path to the file or directory to upload. |
| `DESTINATION` | Remote destination path. |

Accepts the same host selection and authentication options as `runner exec`.

**Examples:**

```bash
# Deploy a config file to all web hosts
runner copy ./nginx.conf /etc/nginx/nginx.conf -g web

# Upload a directory to the staging group
runner copy ./app/ /opt/app -g staging
```

---

### runner download

Download a file or directory from remote hosts via SFTP. Files are saved to `LOCAL_PATH/<hostname>/` so results from different hosts do not overwrite each other.

```
runner download REMOTE_PATH [LOCAL_PATH] [OPTIONS]
```

| Argument | Description |
|----------|-------------|
| `REMOTE_PATH` | Remote path to download. |
| `LOCAL_PATH` | Local destination directory (default: current directory). |

**Examples:**

```bash
# Collect /etc/hosts from all production servers into ./collected/
runner download /etc/hosts ./collected --tag production

# Pull application logs from the web group
runner download /var/log/app/app.log ./logs -g web
```

---

### runner inventory

Subcommands for inspecting your inventory.

#### runner inventory list

```bash
# List all hosts
runner inventory list

# Filter by group
runner inventory list -g web

# Filter by tag
runner inventory list --tag production
```

#### runner inventory groups

```bash
# Show all groups and their host counts
runner inventory groups
```

#### runner inventory tags

```bash
# Show all tags and the number of hosts carrying each tag
runner inventory tags
```

---

### runner config

Subcommands for managing runner's configuration file (`~/.runner/config.toml`).

#### runner config init

Create `~/.runner/` with a default `config.toml` and an example `inventory.yaml`.

```bash
runner config init

# Overwrite existing files
runner config init --force
```

#### runner config show

Display the current configuration.

```bash
runner config show
```

#### runner config set

Set a single configuration value.

```bash
runner config set timeout 30
runner config set max_connections 100
runner config set username deploy
runner config set use_agent false
```

---

### runner credentials

Store SSH passwords securely in the OS system keychain so they are never written to disk in plain text.

#### runner credentials set

```bash
# Prompt for username and password
runner credentials set

# Specify username; only prompt for password
runner credentials set --user deploy
```

#### runner credentials delete

```bash
runner credentials delete --user deploy
```

---

### runner history

Review past runs.

#### runner history list

```bash
# Show the 20 most recent runs
runner history list

# Show the last 5 runs
runner history list --limit 5
```

#### runner history show

```bash
# Show full details for a run (accepts a partial ID prefix)
runner history show 3f7a1b2c
```

---

## Inventory format

The inventory file is a YAML file (default: `~/.runner/inventory.yaml`).

```yaml
groups:

  web:
    hosts:
      - web01.example.com
      - web02.example.com
      - web03.example.com
    tags:
      - production
      - nginx
    vars:
      ssh_user: deploy
      ssh_port: 22

  db:
    hosts:
      - db01.example.com
      - db02.example.com
    tags:
      - production
      - postgres
    vars:
      ssh_user: postgres

  staging:
    hosts:
      - stage01.example.com
      - stage02.example.com
    tags:
      - staging
    vars:
      ssh_user: deploy

  bastion:
    hosts:
      - bastion.example.com
    tags:
      - infrastructure
    vars:
      ssh_user: ec2-user

  internal:
    hosts:
      - internal01.corp.example.com
    tags:
      - internal
    vars:
      ssh_user: admin
      jump_host: bastion.example.com   # tunnel through the bastion
```

### Inventory fields

| Field | Type | Description |
|-------|------|-------------|
| `hosts` | list | Hostnames or IP addresses in this group. |
| `tags` | list | Labels used to select hosts across groups. |
| `vars.ssh_user` | string | SSH username override for this group. |
| `vars.ssh_port` | integer | SSH port override (default: 22). |
| `vars.jump_host` | string | Hostname of a bastion/jump host to tunnel through. |

A host may appear in multiple groups; runner deduplicates automatically.

---

## Configuration reference

The config file lives at `~/.runner/config.toml`. Run `runner config init` to create it.

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `username` | string | `""` | Default SSH username. Falls back to `$USER`. |
| `key_file` | string | `~/.ssh/id_rsa` | Path to SSH private key. Set to `""` to disable. |
| `use_agent` | bool | `true` | Use the running SSH agent for key authentication. |
| `timeout` | int | `10` | Connection timeout in seconds. |
| `command_timeout` | int | `60` | Maximum time a single remote command may run. |
| `max_connections` | int | `50` | Maximum simultaneous SSH connections. |
| `retry_attempts` | int | `3` | Connection retry count (reserved). |
| `inventory_path` | string | `~/.runner/inventory.yaml` | Default inventory file location. |
| `history_enabled` | bool | `true` | Whether to save run history. |
| `history_path` | string | `~/.runner/history` | Directory for history JSON files. |
| `default_port` | int | `22` | Default SSH port. |

---

## Authentication methods

Runner supports four authentication methods, tried in the following order:

### 1. SSH agent (recommended, default)

If `use_agent = true` (the default) and no explicit key file or password is provided, runner lets asyncssh connect to the running SSH agent automatically. This is the most secure and convenient option.

```bash
# Add your key to the agent once
ssh-add ~/.ssh/id_rsa

# runner will use the agent automatically
runner exec -c 'whoami' -g web
```

### 2. Key file

Specify a private key explicitly, either on the command line or in `config.toml`.

```bash
runner exec -c 'whoami' -g web --key ~/.ssh/deploy_rsa
```

Or in config:

```toml
[defaults]
key_file = "~/.ssh/deploy_rsa"
```

### 3. System keychain (keyring)

Store a password once; runner retrieves it automatically at run time.

```bash
runner credentials set --user deploy
runner exec -c 'whoami' -g web -u deploy
```

### 4. Environment variables

| Variable | Description |
|----------|-------------|
| `RUNNER_USERNAME` | SSH username override. |
| `RUNNER_PASSWORD` | SSH password override (use keyring instead). |

---

## Host selection methods

You must specify exactly one host selector per command invocation.

| Selector | Flag | Description |
|----------|------|-------------|
| Group | `-g / --group` | All hosts in the named inventory group. |
| Tag | `--tag` | All hosts carrying one or more of the given tags. Multiple tags are comma-separated and matched with OR logic. |
| Regex | `-r / --regex` | Hosts whose hostname matches the Python regex pattern. |
| Explicit | `-t / --targets` | Comma-separated list of hostnames. Hosts not in the inventory are still targeted as ad-hoc entries. |

---

## Jump host / bastion configuration

To reach hosts that are not directly accessible, set `jump_host` in the inventory `vars` section. runner will establish an SSH tunnel through the jump host transparently.

```yaml
groups:
  internal:
    hosts:
      - db-internal.corp.example.com
    vars:
      ssh_user: admin
      jump_host: bastion.example.com
```

The bastion itself must be reachable with the same credentials (or you can add it as a separate group with different `vars`).

```bash
runner exec -c 'hostname' -g internal
```

No special flags are required — runner reads `jump_host` from the inventory automatically.
