"""Rich terminal output helpers for runner."""

from rich.console import Console
from rich.table import Table
from rich.text import Text
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn
from rich.syntax import Syntax
from rich import box
from rich.theme import Theme

from .ssh import HostResult, CommandResult
from .inventory import HostConfig

THEME = Theme(
    {
        "host": "bold cyan",
        "success": "bold green",
        "failure": "bold red",
        "warning": "bold yellow",
        "command": "bold white",
        "meta": "dim white",
    }
)

console = Console(theme=THEME)


def print_host_result(result: HostResult, echo: bool = False) -> None:
    """Print the outcome of running commands on a single host."""
    if result.error:
        console.print(f"[failure]✗ {result.host}[/failure]  [meta]Connection failed: {result.error}[/meta]")
        return

    for cmd_result in result.results:
        if echo:
            console.print(f"[command]→ {result.host}  {cmd_result.command}[/command]")

        if cmd_result.stdout:
            for line in cmd_result.stdout.splitlines():
                console.print(f"[host]{result.host}[/host]  {line}")

        if cmd_result.stderr and not cmd_result.success:
            for line in cmd_result.stderr.splitlines():
                console.print(f"[host]{result.host}[/host]  [failure]{line}[/failure]")

        if not cmd_result.success and not cmd_result.stderr and not cmd_result.stdout:
            console.print(
                f"[failure]✗ {result.host}[/failure]  "
                f"[meta]Command exited with code {cmd_result.exit_code}[/meta]"
            )


def print_summary(results: list[HostResult], total_duration: float) -> None:
    """Print a Rich table summarising all host results."""
    table = Table(
        title="Run Summary",
        box=box.ROUNDED,
        show_header=True,
        header_style="bold white",
        show_footer=True,
    )

    table.add_column("Host", style="cyan", footer="Total")
    table.add_column("Status", justify="center")
    table.add_column("Duration", justify="right", footer=f"{total_duration:.2f}s")
    table.add_column("Commands", justify="right", footer=str(sum(len(r.results) for r in results)))

    ok_count = 0
    fail_count = 0

    for result in sorted(results, key=lambda r: r.host):
        if result.success:
            status = Text("✓ OK", style="success")
            ok_count += 1
        else:
            status = Text("✗ FAILED", style="failure")
            fail_count += 1

        table.add_row(
            result.host,
            status,
            f"{result.duration:.2f}s",
            str(len(result.results)),
        )

    console.print()
    console.print(table)
    console.print(
        f"\n[success]{ok_count} succeeded[/success]  "
        f"[failure]{fail_count} failed[/failure]  "
        f"[meta]total {total_duration:.2f}s[/meta]"
    )


def make_progress() -> Progress:
    """Return a configured Rich Progress instance."""
    return Progress(
        SpinnerColumn(),
        TextColumn("{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        console=console,
    )


def print_inventory_table(hosts: list[HostConfig]) -> None:
    """Print a Rich table listing hosts from the inventory."""
    table = Table(
        title="Inventory",
        box=box.ROUNDED,
        show_header=True,
        header_style="bold white",
    )

    table.add_column("Hostname", style="cyan")
    table.add_column("Groups")
    table.add_column("Tags")
    table.add_column("User")
    table.add_column("Port", justify="right")
    table.add_column("Jump Host")

    for host in sorted(hosts, key=lambda h: h.hostname):
        table.add_row(
            host.hostname,
            ", ".join(host.groups) if host.groups else "",
            ", ".join(host.tags) if host.tags else "",
            host.ssh_user or "",
            str(host.ssh_port),
            host.jump_host or "",
        )

    console.print(table)
