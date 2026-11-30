#!/usr/bin/env python3
"""Share verified public Network Tips with pending explorer feeds."""

import json
import os
import tempfile
from pathlib import Path

ROOT = Path("/var/www/nodelist.outsidethebox.top")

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



def main_locked():
    for chain in registered_chains():
        public = ROOT / "feeds" / chain / "all.json"
        pending = ROOT / "pending-feeds" / chain / "all.json"

        public_data = json.loads(public.read_text())
        pending_data = json.loads(pending.read_text())

        if public_data.get("chain") != chain:
            raise RuntimeError(f"Invalid public {chain} feed")

        if (
            pending_data.get("chain") != chain
            or pending_data.get("status") != "pending"
        ):
            raise RuntimeError(f"Invalid pending {chain} feed")

        tip = public_data.get("network_tip")

        if not isinstance(tip, dict):
            print(f"{chain.upper()}: no verified tip available")
            continue

        height = tip.get("height")
        if type(height) is not int or height < 0:
            print(f"{chain.upper()}: no valid tip available")
            continue

        pending_data["network_tip"] = dict(tip)

        fd, temporary = tempfile.mkstemp(
            prefix=".pending-tip-",
            dir=str(pending.parent)
        )

        try:
            os.fchmod(fd, pending.stat().st_mode & 0o777)

            with os.fdopen(fd, "w") as handle:
                json.dump(pending_data, handle, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(temporary, pending)

        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

        print(f"{chain.upper()}: pending tip {height:,}")


def main():
    import fcntl
    from pathlib import Path

    lock_path = Path(
        "/home/def/otb-node-directory/private/enroll.lock"
    )

    with lock_path.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        main_locked()


if __name__ == "__main__":
    main()
