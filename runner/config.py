"""Configuration management for runner."""

from dataclasses import dataclass, field, asdict, fields as dataclass_fields
from pathlib import Path
from typing import Optional
import toml

RUNNER_DIR = Path.home() / ".runner"
CONFIG_FILE = RUNNER_DIR / "config.toml"
HISTORY_DIR = RUNNER_DIR / "history"
DEFAULT_INVENTORY = RUNNER_DIR / "inventory.yaml"


@dataclass
class Config:
    username: str = ""
    key_file: str = "~/.ssh/id_rsa"
    use_agent: bool = True
    timeout: int = 10
    command_timeout: int = 60
    max_connections: int = 50
    retry_attempts: int = 3
    inventory_path: str = field(default_factory=lambda: str(Path.home() / ".runner" / "inventory.yaml"))
    history_enabled: bool = True
    history_path: str = field(default_factory=lambda: str(Path.home() / ".runner" / "history"))
    default_port: int = 22


def load_config() -> Config:
    """Load config from ~/.runner/config.toml if it exists, returning defaults otherwise."""
    if not CONFIG_FILE.exists():
        return Config()

    try:
        data = toml.loads(CONFIG_FILE.read_text())
        defaults = data.get("defaults", {})

        cfg = Config()
        valid_fields = {f.name for f in dataclass_fields(cfg)}
        for key, value in defaults.items():
            if key in valid_fields:
                setattr(cfg, key, value)
        return cfg
    except Exception:
        return Config()


def save_config(cfg: Config) -> None:
    """Write config to ~/.runner/config.toml."""
    RUNNER_DIR.mkdir(parents=True, exist_ok=True)
    data = {"defaults": asdict(cfg)}
    CONFIG_FILE.write_text(toml.dumps(data))


def init_runner_dir() -> None:
    """Create ~/.runner/ and ~/.runner/history/ directories."""
    RUNNER_DIR.mkdir(parents=True, exist_ok=True)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
