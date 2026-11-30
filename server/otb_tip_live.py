#!/usr/bin/env python3
"""Update verified network tips in existing live OTB feeds."""

import json
import os
import tempfile
from pathlib import Path

from otb_tip_integration_dev import load_config
from otb_alt_tip_source import resolve_chain_tip
from otb_rpc_transport_dev import query_block_number, query_block

ROOT = Path("/var/www/nodelist.outsidethebox.top/feeds")


def main_locked():
    config = load_config()
    registry_path = Path(__file__).resolve().parent.parent / 'config/chains.json'
    registry = json.loads(registry_path.read_text())['chains']
    updates = []

    for chain in sorted(config["chains"]):
        if not registry[chain].get('enabled', False):
            continue
        tip = resolve_chain_tip(
            chain, config, query_block_number, query_block
        )

        height = tip.get("height")

        if type(height) is not int or height < 0:
            print(f"{chain.upper()}: verification unavailable; skipping")
            continue

        path = ROOT / chain / "all.json"

        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Missing or unsafe feed: {path}")

        data = json.loads(path.read_text())

        if data.get("chain") != chain or not isinstance(data.get("nodes"), list):
            raise RuntimeError(f"Invalid live feed: {path}")

        data["network_tip"] = dict(tip)
        updates.append((chain, path, data, height))

    for chain, path, data, height in updates:
        fd, temporary = tempfile.mkstemp(
            prefix=".network-tip-", dir=str(path.parent)
        )

        try:
            os.fchmod(fd, path.stat().st_mode & 0o777)

            with os.fdopen(fd, "w") as handle:
                json.dump(data, handle, separators=(",", ":"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(temporary, path)

        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

        print(f"{chain.upper()}: published verified tip {height:,}")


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
