"""Credential management using system keyring with environment variable fallback."""

import os
from typing import Optional

try:
    import keyring
    from keyring.errors import PasswordDeleteError
    _KEYRING_AVAILABLE = True
except ImportError:
    _KEYRING_AVAILABLE = False
    PasswordDeleteError = Exception

SERVICE_NAME = "runner"


def get_password(username: str) -> Optional[str]:
    """
    Retrieve password for the given username.
    Tries system keyring first, then falls back to RUNNER_PASSWORD env var.
    """
    if _KEYRING_AVAILABLE and username:
        try:
            pw = keyring.get_password(SERVICE_NAME, username)
            if pw:
                return pw
        except Exception:
            pass
    return os.environ.get("RUNNER_PASSWORD")


def set_password(username: str, password: str) -> None:
    """Store password for username in the system keyring."""
    if not _KEYRING_AVAILABLE:
        raise RuntimeError(
            "keyring package is not available. Install it with: pip install keyring"
        )
    keyring.set_password(SERVICE_NAME, username, password)


def delete_password(username: str) -> None:
    """Remove stored password for username from the system keyring."""
    if not _KEYRING_AVAILABLE:
        raise RuntimeError(
            "keyring package is not available. Install it with: pip install keyring"
        )
    try:
        keyring.delete_password(SERVICE_NAME, username)
    except PasswordDeleteError:
        pass
    except Exception:
        pass


def get_username() -> Optional[str]:
    """Return the current username from environment variables."""
    return os.environ.get("RUNNER_USERNAME") or os.environ.get("USER")
