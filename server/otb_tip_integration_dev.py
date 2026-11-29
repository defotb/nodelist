#!/usr/bin/env python3
"""OTB development Network Tip integration."""

import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path("/home/def/otb-node-directory/admin")))

import otb_admin_settings_dev as settings_store

from otb_alt_tip_source import resolve_chain_tip
from otb_rpc_transport_dev import query_block_number, query_block
from otb_tip_publish_dev import publish_tips, registered_chains


# Same private database used by the authenticated browser test.
PRIVATE = Path("/home/def/otb-node-directory/private/admin")


def load_config():
    settings_store.ROOT = PRIVATE
    settings_store.SETTINGS = PRIVATE / "admin-settings.json"
    settings_store.LOCK = PRIVATE / "admin-settings.lock"

    return settings_store.load_settings()


def resolve_all(query_rpc=query_block_number,
                query_hash=query_block):
    config = load_config()

    return {
        chain: resolve_chain_tip(
            chain, config, query_rpc, query_hash
        )
        for chain in registered_chains()
    }


def publish_cycle(public_root, pending_root,
                  query_rpc=query_block_number,
                  query_hash=query_block):
    """Verify each blockchain and publish to both explorers."""
    tips = resolve_all(query_rpc=query_rpc, query_hash=query_hash)
    count = publish_tips(tips, public_root, pending_root)
    return tips, count


if __name__ == "__main__":
    # No live network requests from this entry point.
    config = load_config()

    for chain in registered_chains():
        rpc_count = len(config["chains"][chain]["rpc"])
        explorer_count = len(config["chains"][chain]["explorer"])

        print(
            f"{chain.upper()}: "
            f"{rpc_count} RPC endpoint(s), "
            f"{explorer_count} Explorer endpoint(s)"
        )

    print("Settings integration ready.")
    print("No RPC requests performed.")
