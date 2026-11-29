#!/usr/bin/env python3
"""Publish shared OTB network tips to development feeds."""

import json
import os
import tempfile
from pathlib import Path


def registered_chains():
    registry = Path(__file__).resolve().parent.parent / "config/chains.json"
    data = json.loads(registry.read_text())
    chains = data["chains"]
    if not isinstance(chains, dict) or not chains:
        raise ValueError("Invalid chain registry")
    return tuple(sorted(
        chain for chain, settings in chains.items()
        if settings.get('enabled', False)
    ))



def publish_tips(tips, public_root, pending_root):
    """Update existing feeds without changing node or peer data."""

    if set(tips) != set(registered_chains()):
        raise ValueError("Missing or unexpected blockchain")

    updates = []

    for chain in registered_chains():
        tip = tips[chain]

        if not isinstance(tip, dict) or set(tip) != {
            "height", "source", "updated_at"
        }:
            raise ValueError("Invalid network tip")

        height = tip["height"]

        if (
            height is not None
            and (type(height) is not int or height < 0)
        ):
            raise ValueError("Invalid network height")

        if height is None and tip != {
            "height": None,
            "source": "unknown",
            "updated_at": None
        }:
            raise ValueError("Invalid unknown state")

        for root in (public_root, pending_root):
            path = Path(root) / chain / "all.json"

            if path.is_symlink() or not path.is_file():
                raise ValueError("Missing or unsafe feed")

            data = json.loads(path.read_text())

            if data.get("chain") != chain:
                raise ValueError("Feed blockchain mismatch")

            data["network_tip"] = dict(tip)
            updates.append((path, data))

    # Validate every destination before beginning writes.
    for path, data in updates:
        fd, temporary = tempfile.mkstemp(
            prefix=".tip-", dir=str(path.parent)
        )

        try:
            os.fchmod(fd, path.stat().st_mode & 0o777)
            with os.fdopen(fd, "w") as handle:
                json.dump(data, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    return len(updates)
