"""Isolated OTB administrator settings storage — development only."""

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path("/home/def/otb-settings-dev-data")
SETTINGS = ROOT / "admin-settings.json"

CHAIN_CONFIG = Path(
    "/home/def/otb-node-directory/config/chains.json"
)


def registered_chains():
    """Read blockchain identifiers from the production registry."""
    data = json.loads(CHAIN_CONFIG.read_text())
    chains = data["chains"]

    if not isinstance(chains, dict) or not chains:
        raise ValueError("Invalid blockchain registry")

    return tuple(chains)



def empty_settings():
    return {
        "version": 1,
        "chains": {
            chain: {"rpc": [], "explorer": []}
            for chain in registered_chains()
        }
    }


def validate_endpoint(value):
    if not isinstance(value, str):
        raise ValueError("Endpoint must be a string")

    if len(value) > 2048 or value != value.strip():
        raise ValueError("Invalid endpoint length or whitespace")

    parsed = urlsplit(value)

    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or any(ord(c) < 33 or ord(c) == 127 for c in value)
    ):
        raise ValueError("Invalid HTTPS endpoint")

    # Full SSRF protection belongs in the future resolver,
    # including DNS resolution and connection-time checks.
    return value


def validate_settings(data):
    if not isinstance(data, dict):
        raise ValueError("Invalid settings")

    if set(data) != {"version", "chains"}:
        raise ValueError("Invalid settings structure")

    if data["version"] != 1:
        raise ValueError("Unsupported settings version")

    chains = data["chains"]

    if not isinstance(chains, dict) or set(chains) != set(registered_chains()):
        raise ValueError("Invalid blockchain configuration")

    for chain in registered_chains():
        entries = chains[chain]

        if not isinstance(entries, dict):
            raise ValueError("Invalid chain settings")

        if set(entries) != {"rpc", "explorer"}:
            raise ValueError("Invalid endpoint categories")

        for category in ("rpc", "explorer"):
            values = entries[category]

            if not isinstance(values, list) or len(values) > 20:
                raise ValueError("Invalid endpoint list")

            for value in values:
                validate_endpoint(value)

            if len(values) != len(set(values)):
                raise ValueError("Duplicate endpoints")

    return data


def load_settings():
    if not SETTINGS.exists():
        return empty_settings()

    if SETTINGS.is_symlink():
        raise ValueError("Symlinked settings file")

    with SETTINGS.open("r", encoding="utf-8") as handle:
        data = json.load(handle)

    # Initialize endpoint lists for newly registered chains.
    if isinstance(data, dict) and isinstance(data.get("chains"), dict):
        for chain in registered_chains():
            data["chains"].setdefault(
                chain, {"rpc": [], "explorer": []}
            )

    return validate_settings(data)


def save_settings(data):
    validate_settings(data)

    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)

    if ROOT.is_symlink() or SETTINGS.is_symlink():
        raise ValueError("Unsafe settings path")

    fd, temp = tempfile.mkstemp(
        prefix=".settings-",
        dir=str(ROOT)
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        os.chmod(temp, 0o600)
        os.replace(temp, SETTINGS)

        directory_fd = os.open(str(ROOT), os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    finally:
        if os.path.exists(temp):
            os.unlink(temp)


# Coordinated administrator settings updates.
# These functions will be used by the future authenticated API.

import fcntl
import hashlib

LOCK = ROOT / "admin-settings.lock"


class SettingsConflict(Exception):
    """Settings changed since the administrator loaded them."""


def settings_revision(data):
    """Generate a stable revision from validated settings."""
    validate_settings(data)

    encoded = json.dumps(
        data,
        sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")

    return hashlib.sha256(encoded).hexdigest()


def load_settings_with_revision():
    """Return current settings and their revision."""
    data = load_settings()

    return {
        "settings": data,
        "revision": settings_revision(data)
    }


def save_settings_if_current(data, expected_revision):
    """
    Save only when the administrator's revision is current.

    Lock the complete read, compare and write operation.
    """

    validate_settings(data)

    if (
        not isinstance(expected_revision, str)
        or len(expected_revision) != 64
        or any(c not in "0123456789abcdef"
               for c in expected_revision)
    ):
        raise ValueError("Invalid settings revision")

    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)

    if ROOT.is_symlink() or LOCK.is_symlink():
        raise ValueError("Unsafe settings directory or lock")

    # The lock is permanent and must not be removed between
    # requests, otherwise separate processes could lock
    # different files.
    fd = os.open(
        str(LOCK),
        os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
        0o600
    )

    try:
        fcntl.flock(fd, fcntl.LOCK_EX)

        current = load_settings()

        if settings_revision(current) != expected_revision:
            raise SettingsConflict(
                "Settings changed since they were loaded"
            )

        save_settings(data)

        return load_settings_with_revision()

    finally:
        os.close(fd)
