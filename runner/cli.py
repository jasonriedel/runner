"""Main CLI entry point for runner — modern parallel SSH fleet execution."""

import asyncio
import time
import os
from pathlib import Path
from typing import Optional, Annotated
import typer
from rich.prompt import Prompt
from rich.syntax import Syntax
from rich.table import Table
from rich import box
from dataclasses import fields as dataclass_fields, asdict
import toml

from . import __version__
from .config import load_config, save_config, init_runner_dir, Config, CONFIG_FILE, DEFAULT_INVENTORY
from .credentials import get_password, set_password, delete_password, get_username
from .inventory import Inventory, HostConfig
from .ssh import run_on_host, copy_to_host, download_from_host, HostResult
from .output import console, print_host_result, print_summary, make_progress, print_inventory_table
from .history import save_run, list_runs, load_run

# ---------------------------------------------------------------------------
# App definitions
# ---------------------------------------------------------------------------

app = typer.Typer(
    name="runner",
    help="Modern parallel SSH execution across your fleet.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

inventory_app = typer.Typer(
    help="Manage host inventory.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

config_app = typer.Typer(
    help="Manage runner configuration.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

creds_app = typer.Typer(
    help="Manage stored credentials.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

history_app = typer.Typer(
    help="View run history.",
    no_args_is_help=True,
    rich_markup_mode="rich",
)

app.add_typer(inventory_app, name="inventory")
app.add_typer(config_app, name="config")
app.add_typer(creds_app, name="credentials")
app.add_typer(history_app, name="history")

# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def version_callback(value: bool) -> None:
    """Print version and exit."""
    if value:
        console.print(f"[bold]runner[/bold] version [cyan]{__version__}[/cyan]")
        raise typer.Exit()


def resolve_hosts(
    cfg: Config,
    inventory_path: Optional[str],
    group: Optional[str],
    tag: Optional[str],
    regex: Optional[str],
    hosts: Optional[str],
) -> tuple[list[HostConfig], Inventory]:
    """
    Resolve the target host list from inventory using group/tag/regex/explicit hosts.
    Exits with an error if nothing is found or no selector is provided.
    """
    inv_path = inventory_path or cfg.inventory_path
    inventory = Inventory(inv_path)

    selected: list[HostConfig] = []

    if group:
        selected = inventory.get_group(group)
        if not selected:
            console.print(f"[failure]No hosts found in group '{group}'.[/failure]")
            raise typer.Exit(1)

    elif tag:
        tags = [t.strip() for t in tag.split(",") if t.strip()]
        selected = inventory.get_by_tags(tags)
        if not selected:
            console.print(f"[failure]No hosts found with tag(s): {', '.join(tags)}[/failure]")
            raise typer.Exit(1)

    elif regex:
        selected = inventory.get_by_regex(regex)
        if not selected:
            console.print(f"[failure]No hosts matched regex '{regex}'.[/failure]")
            raise typer.Exit(1)

    elif hosts:
        hostnames = [h.strip() for h in hosts.split(",") if h.strip()]
        selected = inventory.get_by_hostnames(hostnames)
        if not selected:
            console.print("[failure]No valid hosts specified.[/failure]")
            raise typer.Exit(1)

    else:
        console.print(
            "[warning]No host selector provided.[/warning]\n"
            "Use one of: [bold]-g/--group[/bold], [bold]--tag[/bold], "
            "[bold]-r/--regex[/bold], or [bold]-t/--targets[/bold]"
        )
        raise typer.Exit(1)

    return selected, inventory


def get_credentials(
    cfg: Config,
    username: Optional[str],
    key_file: Optional[str],
    password: Optional[str],
) -> tuple[str, Optional[str], Optional[str]]:
    """
    Resolve username, password, and key file from CLI args, config, env, and keyring.

    Priority:
      username : CLI arg > cfg.username > env USER
      key_file : CLI arg > cfg.key_file (if file exists)
      password : CLI arg > keyring/env lookup
    """
    # Username
    resolved_user = username or cfg.username or get_username() or ""

    # Key file
    resolved_key: Optional[str] = None
    if key_file:
        resolved_key = key_file
    elif cfg.key_file:
        expanded = str(Path(cfg.key_file).expanduser())
        if Path(expanded).exists():
            resolved_key = expanded

    # Password
    resolved_password: Optional[str] = password
    if resolved_password is None and resolved_user:
        resolved_password = get_password(resolved_user)

    return resolved_user, resolved_password, resolved_key


async def _exec_fleet(
    selected_hosts: list[HostConfig],
    commands: list[str],
    username: str,
    password: Optional[str],
    key_file: Optional[str],
    cfg: Config,
    sudo: bool,
    echo: bool,
    max_conn: int,
    conn_timeout: int,
    on_done_callback,
) -> list[HostResult]:
    """Run commands on all hosts concurrently, bounded by a semaphore."""
    semaphore = asyncio.Semaphore(max_conn)

    async def _run_one(host_config: HostConfig) -> HostResult:
        async with semaphore:
            return await run_on_host(
                host_config=host_config,
                commands=commands,
                username=username,
                password=password,
                key_file=key_file,
                use_agent=cfg.use_agent,
                sudo=sudo,
                timeout=conn_timeout,
                command_timeout=cfg.command_timeout,
                callback=on_done_callback,
            )

    return list(await asyncio.gather(*[_run_one(h) for h in selected_hosts]))


# ---------------------------------------------------------------------------
# exec command
# ---------------------------------------------------------------------------


@app.command(name="exec")
def execute(
    command: Annotated[
        str,
        typer.Option("-c", "--command", help="Command(s) to run, comma-separated."),
    ],
    group: Annotated[
        Optional[str],
        typer.Option("-g", "--group", help="Target hosts by inventory group."),
    ] = None,
    tag: Annotated[
        Optional[str],
        typer.Option("--tag", help="Target hosts by tag(s), comma-separated."),
    ] = None,
    regex: Annotated[
        Optional[str],
        typer.Option("-r", "--regex", help="Target hosts matching a hostname regex."),
    ] = None,
    targets: Annotated[
        Optional[str],
        typer.Option("-t", "--targets", help="Explicit host list, comma-separated."),
    ] = None,
    user: Annotated[
        Optional[str],
        typer.Option("-u", "--user", help="SSH username (overrides config)."),
    ] = None,
    key: Annotated[
        Optional[str],
        typer.Option("-k", "--key", help="Path to SSH private key."),
    ] = None,
    password: Annotated[
        Optional[str],
        typer.Option("-p", "--password", help="SSH password (prefer keyring instead)."),
    ] = None,
    sudo: Annotated[
        bool,
        typer.Option("-s", "--sudo", help="Run commands with sudo."),
    ] = False,
    echo: Annotated[
        bool,
        typer.Option("-e", "--echo", help="Echo each command before its output."),
    ] = False,
    threads: Annotated[
        Optional[int],
        typer.Option("-T", "--threads", help="Max concurrent SSH connections."),
    ] = None,
    timeout: Annotated[
        Optional[int],
        typer.Option("--timeout", help="Connection timeout in seconds."),
    ] = None,
    inventory: Annotated[
        Optional[str],
        typer.Option("-i", "--inventory", help="Path to inventory YAML file."),
    ] = None,
    no_history: Annotated[
        bool,
        typer.Option("--no-history", help="Do not save this run to history."),
    ] = False,
) -> None:
    """Execute one or more commands across a fleet of SSH hosts in parallel."""
    cfg = load_config()

    selected_hosts, inv = resolve_hosts(cfg, inventory, group, tag, regex, targets)
    resolved_user, resolved_password, resolved_key = get_credentials(cfg, user, key, password)

    # Parse commands (split on comma, strip whitespace)
    commands = [c.strip() for c in command.split(",") if c.strip()]
    if not commands:
        console.print("[failure]No commands specified.[/failure]")
        raise typer.Exit(1)

    max_conn = threads or cfg.max_connections
    conn_timeout = timeout or cfg.timeout

    console.print(
        f"[meta]Running [bold]{len(commands)}[/bold] command(s) on "
        f"[bold]{len(selected_hosts)}[/bold] host(s), "
        f"max [bold]{max_conn}[/bold] concurrent connections[/meta]"
    )

    results: list[HostResult] = []
    start_time = time.monotonic()

    with make_progress() as progress:
        task_id = progress.add_task(
            f"[cyan]Executing on {len(selected_hosts)} hosts…", total=len(selected_hosts)
        )

        def on_host_done(result: HostResult) -> None:
            results.append(result)
            progress.advance(task_id)
            print_host_result(result, echo=echo)

        asyncio.run(
            _exec_fleet(
                selected_hosts=selected_hosts,
                commands=commands,
                username=resolved_user,
                password=resolved_password,
                key_file=resolved_key,
                cfg=cfg,
                sudo=sudo,
                echo=echo,
                max_conn=max_conn,
                conn_timeout=conn_timeout,
                on_done_callback=on_host_done,
            )
        )

    total_duration = time.monotonic() - start_time
    print_summary(results, total_duration)

    if cfg.history_enabled and not no_history:
        run_id = save_run(
            history_path=cfg.history_path,
            commands=commands,
            hosts=[h.hostname for h in selected_hosts],
            results=results,
            total_duration=total_duration,
        )
        console.print(f"[meta]Run saved: {run_id}[/meta]")

    if any(not r.success for r in results):
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# copy command
# ---------------------------------------------------------------------------


@app.command()
def copy(
    source: Annotated[str, typer.Argument(help="Local file or directory to upload.")],
    destination: Annotated[str, typer.Argument(help="Remote destination path.")],
    group: Annotated[Optional[str], typer.Option("-g", "--group", help="Target group.")] = None,
    tag: Annotated[Optional[str], typer.Option("--tag", help="Target tag(s).")] = None,
    regex: Annotated[Optional[str], typer.Option("-r", "--regex", help="Hostname regex.")] = None,
    targets: Annotated[Optional[str], typer.Option("-t", "--targets", help="Explicit hosts.")] = None,
    user: Annotated[Optional[str], typer.Option("-u", "--user", help="SSH username.")] = None,
    key: Annotated[Optional[str], typer.Option("-k", "--key", help="SSH private key path.")] = None,
    password: Annotated[Optional[str], typer.Option("-p", "--password", help="SSH password.")] = None,
    threads: Annotated[Optional[int], typer.Option("-T", "--threads", help="Max concurrent connections.")] = None,
    timeout: Annotated[Optional[int], typer.Option("--timeout", help="Connection timeout.")] = None,
    inventory: Annotated[Optional[str], typer.Option("-i", "--inventory", help="Inventory file.")] = None,
) -> None:
    """Upload a local file or directory to remote hosts via SFTP."""
    cfg = load_config()
    selected_hosts, _ = resolve_hosts(cfg, inventory, group, tag, regex, targets)
    resolved_user, resolved_password, resolved_key = get_credentials(cfg, user, key, password)

    max_conn = threads or cfg.max_connections
    conn_timeout = timeout or cfg.timeout

    console.print(
        f"[meta]Uploading [bold]{source}[/bold] -> [bold]{destination}[/bold] "
        f"on [bold]{len(selected_hosts)}[/bold] host(s)[/meta]"
    )

    results: list[HostResult] = []
    start_time = time.monotonic()

    with make_progress() as progress:
        task_id = progress.add_task(
            f"[cyan]Uploading to {len(selected_hosts)} hosts…", total=len(selected_hosts)
        )
        semaphore = asyncio.Semaphore(max_conn)

        def on_host_done(result: HostResult) -> None:
            results.append(result)
            progress.advance(task_id)
            print_host_result(result)

        async def _run_all() -> None:
            async def _one(hc: HostConfig) -> HostResult:
                async with semaphore:
                    return await copy_to_host(
                        host_config=hc,
                        local_path=source,
                        remote_path=destination,
                        username=resolved_user,
                        password=resolved_password,
                        key_file=resolved_key,
                        use_agent=cfg.use_agent,
                        timeout=conn_timeout,
                        callback=on_host_done,
                    )

            await asyncio.gather(*[_one(h) for h in selected_hosts])

        asyncio.run(_run_all())

    total_duration = time.monotonic() - start_time
    print_summary(results, total_duration)

    if any(not r.success for r in results):
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# download command
# ---------------------------------------------------------------------------


@app.command()
def download(
    remote_path: Annotated[str, typer.Argument(help="Remote file or directory path to download.")],
    local_path: Annotated[str, typer.Argument(help="Local destination directory.")] = ".",
    group: Annotated[Optional[str], typer.Option("-g", "--group", help="Target group.")] = None,
    tag: Annotated[Optional[str], typer.Option("--tag", help="Target tag(s).")] = None,
    regex: Annotated[Optional[str], typer.Option("-r", "--regex", help="Hostname regex.")] = None,
    targets: Annotated[Optional[str], typer.Option("-t", "--targets", help="Explicit hosts.")] = None,
    user: Annotated[Optional[str], typer.Option("-u", "--user", help="SSH username.")] = None,
    key: Annotated[Optional[str], typer.Option("-k", "--key", help="SSH private key path.")] = None,
    password: Annotated[Optional[str], typer.Option("-p", "--password", help="SSH password.")] = None,
    threads: Annotated[Optional[int], typer.Option("-T", "--threads", help="Max concurrent connections.")] = None,
    timeout: Annotated[Optional[int], typer.Option("--timeout", help="Connection timeout.")] = None,
    inventory: Annotated[Optional[str], typer.Option("-i", "--inventory", help="Inventory file.")] = None,
) -> None:
    """Download a file or directory from remote hosts via SFTP. Files are saved to local_path/<hostname>/."""
    cfg = load_config()
    selected_hosts, _ = resolve_hosts(cfg, inventory, group, tag, regex, targets)
    resolved_user, resolved_password, resolved_key = get_credentials(cfg, user, key, password)

    max_conn = threads or cfg.max_connections
    conn_timeout = timeout or cfg.timeout

    console.print(
        f"[meta]Downloading [bold]{remote_path}[/bold] from [bold]{len(selected_hosts)}[/bold] host(s) "
        f"-> [bold]{local_path}/<hostname>/[/bold][/meta]"
    )

    results: list[HostResult] = []
    start_time = time.monotonic()

    with make_progress() as progress:
        task_id = progress.add_task(
            f"[cyan]Downloading from {len(selected_hosts)} hosts…", total=len(selected_hosts)
        )
        semaphore = asyncio.Semaphore(max_conn)

        def on_host_done(result: HostResult) -> None:
            results.append(result)
            progress.advance(task_id)
            print_host_result(result)

        async def _run_all() -> None:
            async def _one(hc: HostConfig) -> HostResult:
                async with semaphore:
                    return await download_from_host(
                        host_config=hc,
                        remote_path=remote_path,
                        local_path=local_path,
                        username=resolved_user,
                        password=resolved_password,
                        key_file=resolved_key,
                        use_agent=cfg.use_agent,
                        timeout=conn_timeout,
                        callback=on_host_done,
                    )

            await asyncio.gather(*[_one(h) for h in selected_hosts])

        asyncio.run(_run_all())

    total_duration = time.monotonic() - start_time
    print_summary(results, total_duration)

    if any(not r.success for r in results):
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# inventory subcommands
# ---------------------------------------------------------------------------


@inventory_app.command("list")
def inventory_list(
    group: Annotated[Optional[str], typer.Option("-g", "--group", help="Filter by group.")] = None,
    tag: Annotated[Optional[str], typer.Option("--tag", help="Filter by tag(s).")] = None,
    inventory: Annotated[Optional[str], typer.Option("-i", "--inventory", help="Inventory file.")] = None,
) -> None:
    """List all hosts in the inventory, optionally filtered."""
    cfg = load_config()
    inv_path = inventory or cfg.inventory_path
    inv = Inventory(inv_path)

    if group:
        hosts = inv.get_group(group)
    elif tag:
        tags = [t.strip() for t in tag.split(",") if t.strip()]
        hosts = inv.get_by_tags(tags)
    else:
        hosts = inv.all_hosts()

    if not hosts:
        console.print("[warning]No hosts found.[/warning]")
        raise typer.Exit(0)

    print_inventory_table(hosts)
    console.print(f"[meta]{len(hosts)} host(s)[/meta]")


@inventory_app.command("groups")
def inventory_groups(
    inventory: Annotated[Optional[str], typer.Option("-i", "--inventory", help="Inventory file.")] = None,
) -> None:
    """List all groups with their host counts."""
    cfg = load_config()
    inv_path = inventory or cfg.inventory_path
    inv = Inventory(inv_path)

    groups = inv.list_groups()
    if not groups:
        console.print("[warning]No groups found in inventory.[/warning]")
        raise typer.Exit(0)

    table = Table(title="Inventory Groups", box=box.ROUNDED, header_style="bold white")
    table.add_column("Group", style="cyan")
    table.add_column("Host Count", justify="right")

    for g in groups:
        count = len(inv.get_group(g))
        table.add_row(g, str(count))

    console.print(table)


@inventory_app.command("tags")
def inventory_tags(
    inventory: Annotated[Optional[str], typer.Option("-i", "--inventory", help="Inventory file.")] = None,
) -> None:
    """List all tags with their host counts."""
    cfg = load_config()
    inv_path = inventory or cfg.inventory_path
    inv = Inventory(inv_path)

    tags = inv.list_tags()
    if not tags:
        console.print("[warning]No tags found in inventory.[/warning]")
        raise typer.Exit(0)

    table = Table(title="Inventory Tags", box=box.ROUNDED, header_style="bold white")
    table.add_column("Tag", style="cyan")
    table.add_column("Host Count", justify="right")

    for tag_name in tags:
        count = len(inv.get_by_tags([tag_name]))
        table.add_row(tag_name, str(count))

    console.print(table)


# ---------------------------------------------------------------------------
# config subcommands
# ---------------------------------------------------------------------------

EXAMPLE_INVENTORY_CONTENT = """\
# Runner inventory example
# Copy this file to ~/.runner/inventory.yaml and edit to match your environment.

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
"""


@config_app.command("init")
def config_init(
    force: Annotated[
        bool,
        typer.Option("--force", "-f", help="Overwrite existing files."),
    ] = False,
) -> None:
    """Initialize the ~/.runner/ directory with default config and example inventory."""
    init_runner_dir()
    console.print(f"[success]✓[/success] Created directory [cyan]{CONFIG_FILE.parent}[/cyan]")

    # Write config
    if not CONFIG_FILE.exists() or force:
        save_config(Config())
        console.print(f"[success]✓[/success] Written default config to [cyan]{CONFIG_FILE}[/cyan]")
    else:
        console.print(f"[meta]Config already exists: {CONFIG_FILE}  (use --force to overwrite)[/meta]")

    # Write example inventory
    if not DEFAULT_INVENTORY.exists() or force:
        DEFAULT_INVENTORY.write_text(EXAMPLE_INVENTORY_CONTENT)
        console.print(
            f"[success]✓[/success] Written example inventory to [cyan]{DEFAULT_INVENTORY}[/cyan]"
        )
    else:
        console.print(
            f"[meta]Inventory already exists: {DEFAULT_INVENTORY}  (use --force to overwrite)[/meta]"
        )

    console.print(
        "\n[bold]Next steps:[/bold]\n"
        f"  1. Edit [cyan]{DEFAULT_INVENTORY}[/cyan] to add your hosts\n"
        f"  2. Run [bold]runner credentials set[/bold] to store your SSH password\n"
        f"  3. Run [bold]runner exec -c 'hostname' -g <group>[/bold] to test"
    )


@config_app.command("show")
def config_show() -> None:
    """Display the current configuration as TOML."""
    cfg = load_config()
    toml_str = toml.dumps({"defaults": asdict(cfg)})
    syntax = Syntax(toml_str, "toml", theme="monokai", line_numbers=False)
    console.print(f"\n[meta]Config file: {CONFIG_FILE}[/meta]\n")
    console.print(syntax)


@config_app.command("set")
def config_set(
    key: Annotated[str, typer.Argument(help="Config key to set (e.g. timeout).")],
    value: Annotated[str, typer.Argument(help="Value to assign.")],
) -> None:
    """Set a configuration value."""
    cfg = load_config()
    valid = {f.name: f for f in dataclass_fields(cfg)}

    if key not in valid:
        valid_keys = ", ".join(sorted(valid.keys()))
        console.print(f"[failure]Unknown config key: '{key}'[/failure]")
        console.print(f"[meta]Valid keys: {valid_keys}[/meta]")
        raise typer.Exit(1)

    field_type = valid[key].type
    # Coerce the string value to the correct type
    try:
        if field_type in (bool, "bool"):
            coerced = value.lower() in ("true", "1", "yes", "on")
        elif field_type in (int, "int"):
            coerced = int(value)
        else:
            coerced = value
    except (ValueError, TypeError):
        console.print(f"[failure]Cannot coerce '{value}' to type {field_type}[/failure]")
        raise typer.Exit(1)

    setattr(cfg, key, coerced)
    save_config(cfg)
    console.print(f"[success]✓[/success] Set [bold]{key}[/bold] = [cyan]{coerced}[/cyan]")


# ---------------------------------------------------------------------------
# credentials subcommands
# ---------------------------------------------------------------------------


@creds_app.command("set")
def creds_set(
    username: Annotated[
        Optional[str],
        typer.Option("-u", "--user", help="Username to store credentials for."),
    ] = None,
) -> None:
    """Store an SSH password in the system keychain."""
    if not username:
        username = Prompt.ask("Username")

    password = Prompt.ask("Password", password=True)

    try:
        set_password(username, password)
        console.print(
            f"[success]✓[/success] Password stored for [bold]{username}[/bold] in system keychain."
        )
    except RuntimeError as exc:
        console.print(f"[failure]Failed to store password: {exc}[/failure]")
        raise typer.Exit(1)


@creds_app.command("delete")
def creds_delete(
    username: Annotated[
        Optional[str],
        typer.Option("-u", "--user", help="Username whose credentials to remove."),
    ] = None,
) -> None:
    """Remove a stored SSH password from the system keychain."""
    if not username:
        username = Prompt.ask("Username")

    try:
        delete_password(username)
        console.print(
            f"[success]✓[/success] Credentials for [bold]{username}[/bold] removed from keychain."
        )
    except RuntimeError as exc:
        console.print(f"[failure]Failed to remove credentials: {exc}[/failure]")
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# history subcommands
# ---------------------------------------------------------------------------


@history_app.command("list")
def history_list(
    limit: Annotated[
        int,
        typer.Option("-n", "--limit", help="Number of recent runs to show."),
    ] = 20,
) -> None:
    """List recent run history."""
    cfg = load_config()
    runs = list_runs(cfg.history_path, limit=limit)

    if not runs:
        console.print("[warning]No run history found.[/warning]")
        raise typer.Exit(0)

    table = Table(title="Run History", box=box.ROUNDED, header_style="bold white")
    table.add_column("ID", style="meta", no_wrap=True)
    table.add_column("Timestamp")
    table.add_column("Commands")
    table.add_column("Hosts", justify="right")
    table.add_column("Duration", justify="right")
    table.add_column("Status", justify="center")

    for run in runs:
        run_id_short = run["run_id"][:8]
        ts = run["timestamp"].replace("T", " ").replace("+00:00", " UTC")[:22]
        commands_str = ", ".join(run["commands"])
        if len(commands_str) > 40:
            commands_str = commands_str[:37] + "…"

        hosts_str = f"{run['succeeded']}/{run['total_hosts']}"
        duration_str = f"{run['total_duration']:.2f}s"

        if run["failed"] == 0:
            status_str = "[success]✓ OK[/success]"
        else:
            status_str = f"[failure]✗ {run['failed']} failed[/failure]"

        table.add_row(run_id_short, ts, commands_str, hosts_str, duration_str, status_str)

    console.print(table)


@history_app.command("show")
def history_show(
    run_id: Annotated[str, typer.Argument(help="Run ID (or prefix) to display.")],
) -> None:
    """Show details of a specific historical run."""
    cfg = load_config()

    # Support partial ID — search for a file whose stem starts with the provided prefix
    from pathlib import Path as _Path
    history_dir = _Path(cfg.history_path)
    found = None

    if history_dir.exists():
        for f in history_dir.glob("*.json"):
            if run_id in f.stem:
                import json as _json
                try:
                    found = _json.loads(f.read_text())
                except Exception:
                    pass
                break

    if not found:
        console.print(f"[failure]Run '{run_id}' not found.[/failure]")
        raise typer.Exit(1)

    ts = found["timestamp"].replace("T", " ").replace("+00:00", " UTC")
    console.print(f"\n[bold]Run ID:[/bold] [cyan]{found['run_id']}[/cyan]")
    console.print(f"[bold]Timestamp:[/bold] {ts}")
    console.print(f"[bold]Commands:[/bold] {', '.join(found['commands'])}")
    console.print(
        f"[bold]Hosts:[/bold] {found['total_hosts']} total, "
        f"[success]{found['succeeded']} succeeded[/success], "
        f"[failure]{found['failed']} failed[/failure]"
    )
    console.print(f"[bold]Duration:[/bold] {found['total_duration']}s\n")

    for host_rec in found.get("results", []):
        if host_rec.get("error"):
            console.print(
                f"[failure]✗ {host_rec['host']}[/failure]  "
                f"[meta]{host_rec['error']}[/meta]"
            )
        else:
            icon = "[success]✓[/success]" if host_rec["success"] else "[failure]✗[/failure]"
            console.print(
                f"{icon} [bold]{host_rec['host']}[/bold]  "
                f"[meta]{host_rec['duration']}s[/meta]"
            )
            for cmd_rec in host_rec.get("commands", []):
                console.print(f"  [command]→ {cmd_rec['command']}[/command]")
                if cmd_rec.get("stdout"):
                    for line in cmd_rec["stdout"].splitlines():
                        console.print(f"    {line}")
                if cmd_rec.get("stderr") and not cmd_rec["success"]:
                    for line in cmd_rec["stderr"].splitlines():
                        console.print(f"    [failure]{line}[/failure]")


# ---------------------------------------------------------------------------
# Root callback (version flag)
# ---------------------------------------------------------------------------


@app.callback()
def main_callback(
    version: Annotated[
        Optional[bool],
        typer.Option(
            "--version",
            "-v",
            help="Show version and exit.",
            callback=version_callback,
            is_eager=True,
            expose_value=False,
        ),
    ] = None,
) -> None:
    """runner — modern parallel SSH execution across your fleet."""


if __name__ == "__main__":
    app()
