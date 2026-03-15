"""Async SSH execution engine built on asyncssh."""

import asyncio
import asyncssh
import time
from dataclasses import dataclass, field
from typing import Optional, Callable
from pathlib import Path

from .inventory import HostConfig


@dataclass
class CommandResult:
    host: str
    command: str
    stdout: str
    stderr: str
    exit_code: int
    duration: float
    success: bool


@dataclass
class HostResult:
    host: str
    results: list[CommandResult] = field(default_factory=list)
    error: Optional[str] = None
    duration: float = 0.0

    @property
    def success(self) -> bool:
        return self.error is None and all(r.success for r in self.results)


async def _make_connect_kwargs(
    host_config: HostConfig,
    username: str,
    password: Optional[str],
    key_file: Optional[str],
    use_agent: bool,
    timeout: int,
) -> dict:
    """Build keyword arguments for asyncssh.connect()."""
    kwargs: dict = {
        "host": host_config.hostname,
        "port": host_config.ssh_port,
        "username": host_config.ssh_user or username,
        "known_hosts": None,
        "connect_timeout": timeout,
    }

    if password:
        # Password auth: disable keys and agent
        kwargs["password"] = password
        kwargs["client_keys"] = []
        kwargs["agent_path"] = None
    elif key_file:
        # Explicit key file
        expanded = str(Path(key_file).expanduser())
        kwargs["client_keys"] = [expanded]
    elif use_agent:
        # Let asyncssh auto-detect the SSH agent
        kwargs["agent_path"] = None
    else:
        kwargs["client_keys"] = []
        kwargs["agent_path"] = None

    return kwargs


async def _open_connection(
    host_config: HostConfig,
    username: str,
    password: Optional[str],
    key_file: Optional[str],
    use_agent: bool,
    timeout: int,
) -> asyncssh.SSHClientConnection:
    """
    Open an SSH connection to the target host, optionally via a jump host.
    Returns the connection object; the caller is responsible for closing it.
    """
    kwargs = await _make_connect_kwargs(
        host_config, username, password, key_file, use_agent, timeout
    )

    if host_config.jump_host:
        # Connect through a bastion / jump host
        jump_kwargs = {
            "host": host_config.jump_host,
            "username": host_config.ssh_user or username,
            "known_hosts": None,
            "connect_timeout": timeout,
        }
        if password:
            jump_kwargs["password"] = password
            jump_kwargs["client_keys"] = []
            jump_kwargs["agent_path"] = None
        elif key_file:
            jump_kwargs["client_keys"] = [str(Path(key_file).expanduser())]
        elif use_agent:
            jump_kwargs["agent_path"] = None
        else:
            jump_kwargs["client_keys"] = []
            jump_kwargs["agent_path"] = None

        tunnel_conn = await asyncssh.connect(**jump_kwargs)
        try:
            kwargs["tunnel"] = tunnel_conn
            conn = await asyncssh.connect(**kwargs)
        except Exception:
            tunnel_conn.close()
            raise

        # Attach tunnel to connection so we can close it later
        conn._runner_tunnel = tunnel_conn  # type: ignore[attr-defined]
        return conn

    return await asyncssh.connect(**kwargs)


async def run_command(
    conn: asyncssh.SSHClientConnection,
    host: str,
    command: str,
    sudo: bool,
    password: Optional[str],
    timeout: int,
) -> CommandResult:
    """Run a single command over an open SSH connection."""
    start = time.monotonic()

    if sudo:
        full_command = f"sudo -S -p '' {command}"
        stdin_data = (password + "\n") if password else "\n"
    else:
        full_command = command
        stdin_data = None

    try:
        result = await asyncio.wait_for(
            conn.run(full_command, input=stdin_data, check=False),
            timeout=timeout,
        )
        duration = time.monotonic() - start
        stdout = (result.stdout or "").strip()
        stderr = (result.stderr or "").strip()
        exit_code = result.exit_status if result.exit_status is not None else -1
        success = exit_code == 0
        return CommandResult(
            host=host,
            command=command,
            stdout=stdout,
            stderr=stderr,
            exit_code=exit_code,
            duration=duration,
            success=success,
        )
    except asyncio.TimeoutError:
        duration = time.monotonic() - start
        return CommandResult(
            host=host,
            command=command,
            stdout="",
            stderr=f"Command timed out after {timeout}s",
            exit_code=-1,
            duration=duration,
            success=False,
        )


async def run_on_host(
    host_config: HostConfig,
    commands: list[str],
    username: str,
    password: Optional[str],
    key_file: Optional[str],
    use_agent: bool,
    sudo: bool,
    timeout: int,
    command_timeout: int,
    callback: Optional[Callable] = None,
) -> HostResult:
    """
    Connect to a host, run each command sequentially, and return a HostResult.
    Optionally calls callback(result) after each command completes.
    """
    start = time.monotonic()
    result = HostResult(host=host_config.hostname)
    conn = None
    tunnel = None

    try:
        conn = await _open_connection(
            host_config, username, password, key_file, use_agent, timeout
        )
        tunnel = getattr(conn, "_runner_tunnel", None)

        for cmd in commands:
            cmd_result = await run_command(
                conn, host_config.hostname, cmd, sudo, password, command_timeout
            )
            result.results.append(cmd_result)
            # Stop running further commands on failure
            if not cmd_result.success:
                break

    except asyncssh.PermissionDenied:
        result.error = "Authentication failed (permission denied)"
    except asyncssh.DisconnectError as exc:
        result.error = f"Disconnected: {exc}"
    except asyncssh.Error as exc:
        result.error = f"SSH error: {exc}"
    except OSError as exc:
        result.error = f"Connection error: {exc}"
    except Exception as exc:
        result.error = f"Unexpected error: {exc}"
    finally:
        if conn is not None:
            conn.close()
        if tunnel is not None:
            tunnel.close()

    result.duration = time.monotonic() - start

    if callback is not None:
        callback(result)

    return result


async def copy_to_host(
    host_config: HostConfig,
    local_path: str,
    remote_path: str,
    username: str,
    password: Optional[str],
    key_file: Optional[str],
    use_agent: bool,
    timeout: int,
    callback: Optional[Callable] = None,
) -> HostResult:
    """Upload a local file or directory to the remote host via SFTP."""
    start = time.monotonic()
    result = HostResult(host=host_config.hostname)
    conn = None
    tunnel = None

    try:
        conn = await _open_connection(
            host_config, username, password, key_file, use_agent, timeout
        )
        tunnel = getattr(conn, "_runner_tunnel", None)

        async with conn.start_sftp_client() as sftp:
            await sftp.put(local_path, remote_path, recurse=True)

        # Represent the transfer as a synthetic CommandResult
        result.results.append(
            CommandResult(
                host=host_config.hostname,
                command=f"scp {local_path} -> {remote_path}",
                stdout=f"Uploaded {local_path} to {remote_path}",
                stderr="",
                exit_code=0,
                duration=time.monotonic() - start,
                success=True,
            )
        )

    except asyncssh.PermissionDenied:
        result.error = "Authentication failed (permission denied)"
    except asyncssh.DisconnectError as exc:
        result.error = f"Disconnected: {exc}"
    except asyncssh.Error as exc:
        result.error = f"SSH error: {exc}"
    except OSError as exc:
        result.error = f"Transfer error: {exc}"
    except Exception as exc:
        result.error = f"Unexpected error: {exc}"
    finally:
        if conn is not None:
            conn.close()
        if tunnel is not None:
            tunnel.close()

    result.duration = time.monotonic() - start

    if callback is not None:
        callback(result)

    return result


async def download_from_host(
    host_config: HostConfig,
    remote_path: str,
    local_path: str,
    username: str,
    password: Optional[str],
    key_file: Optional[str],
    use_agent: bool,
    timeout: int,
    callback: Optional[Callable] = None,
) -> HostResult:
    """Download a remote file or directory to a local path via SFTP."""
    start = time.monotonic()
    result = HostResult(host=host_config.hostname)
    conn = None
    tunnel = None

    try:
        conn = await _open_connection(
            host_config, username, password, key_file, use_agent, timeout
        )
        tunnel = getattr(conn, "_runner_tunnel", None)

        # Create host-specific local directory to avoid collisions
        local_dest = Path(local_path) / host_config.hostname
        local_dest.mkdir(parents=True, exist_ok=True)

        async with conn.start_sftp_client() as sftp:
            await sftp.get(remote_path, str(local_dest), recurse=True)

        result.results.append(
            CommandResult(
                host=host_config.hostname,
                command=f"sftp get {remote_path} -> {local_dest}",
                stdout=f"Downloaded {remote_path} to {local_dest}",
                stderr="",
                exit_code=0,
                duration=time.monotonic() - start,
                success=True,
            )
        )

    except asyncssh.PermissionDenied:
        result.error = "Authentication failed (permission denied)"
    except asyncssh.DisconnectError as exc:
        result.error = f"Disconnected: {exc}"
    except asyncssh.Error as exc:
        result.error = f"SSH error: {exc}"
    except OSError as exc:
        result.error = f"Download error: {exc}"
    except Exception as exc:
        result.error = f"Unexpected error: {exc}"
    finally:
        if conn is not None:
            conn.close()
        if tunnel is not None:
            tunnel.close()

    result.duration = time.monotonic() - start

    if callback is not None:
        callback(result)

    return result
