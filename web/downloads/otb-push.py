#!/usr/bin/env python3
# OTB Universal Uploader v3.0.0-universal

import argparse
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "v3.0.0-universal"

REGISTRY_URL = "https://nodelist.outsidethebox.top/api/v1/chains"

DEFAULT_URL = (
    "https://nodelist.outsidethebox.top"
    "/api/v1/observations"
)

SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")



def chain_config(chain):
    if not re.fullmatch(r"[a-z0-9_-]+", chain):
        raise RuntimeError("Invalid blockchain identifier")

    with urllib.request.urlopen(REGISTRY_URL, timeout=15) as response:
        raw = response.read(65537)

    if len(raw) > 65536:
        raise RuntimeError("Chain registry too large")

    registry = json.loads(raw)

    if registry.get("version") != 1:
        raise RuntimeError("Unsupported chain registry version")

    chains = registry.get("chains")
    if not isinstance(chains, dict):
        raise RuntimeError("Invalid chain registry")

    entry = chains.get(chain)
    if not isinstance(entry, dict):
        raise RuntimeError("Blockchain not active in OTB registry")

    network = entry.get("network")
    if (
        not isinstance(network, str)
        or not network
        or not network.isascii()
        or not network.isalnum()
    ):
        raise RuntimeError("Invalid observation network label")

    return entry


def main():
    parser = argparse.ArgumentParser(
        description="OTB Universal Uploader " + VERSION
    )

    parser.add_argument(
        "--chain",
        required=True
    )
    parser.add_argument("--network")
    parser.add_argument("--chain-id")
    parser.add_argument("--network-id")
    parser.add_argument("--collector", required=True)
    parser.add_argument("--input", required=True)
    parser.add_argument("--token-file")
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Validate observation without uploading"
    )

    args = parser.parse_args()

    if not SAFE_NAME.fullmatch(args.collector):
        parser.error("Invalid collector name")

    if not args.url.startswith("https://"):
        parser.error("HTTPS is required")

    path = Path(args.input)
    raw = path.read_bytes()

    if not 0 < len(raw) <= 262144:
        raise RuntimeError("Invalid observation size")

    data = json.loads(raw)

    if not isinstance(data, dict):
        raise RuntimeError("Observation must be a JSON object")

    supplied = (
        args.network, args.chain_id, args.network_id
    )
    if any(value is not None for value in supplied):
        if not all(value is not None for value in supplied):
            parser.error("Incomplete blockchain identity")
        if (
            not args.network.isascii()
            or not args.network.isalnum()
            or not args.chain_id.isdecimal()
            or not args.network_id.isdecimal()
        ):
            parser.error("Invalid blockchain identity")
        entry = {
            "network": args.network,
            "chain_id": args.chain_id,
            "network_id": args.network_id
        }
    else:
        entry = chain_config(args.chain)

    if data.get("network") != entry["network"]:
        raise RuntimeError("Incorrect blockchain network")

    if data.get("collector") != args.collector:
        raise RuntimeError("Collector identity mismatch")

    nodes = data.get("nodes")

    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 500:
        raise RuntimeError("Invalid node list")

    if not any(
        isinstance(node, dict)
        and node.get("collector") is True
        for node in nodes
    ):
        raise RuntimeError("Missing local collector node")

    print("OTB Uploader", VERSION)
    print("Blockchain:", args.chain)
    print("Collector:", args.collector)
    print("Nodes:", len(nodes))
    print("Observation size:", len(raw), "bytes")

    if args.check_only:
        print("Validation passed. Nothing uploaded.")
        return

    if not args.token_file:
        parser.error("--token-file is required for uploading")

    token_path = Path(args.token_file)

    if token_path.is_symlink():
        raise RuntimeError("Token file must not be a symlink")

    mode = stat.S_IMODE(token_path.stat().st_mode)

    if mode & 0o077:
        raise RuntimeError(
            "Token file permissions are too open"
        )

    token = token_path.read_text().strip()

    if not token:
        raise RuntimeError("Token file is empty")

    request = urllib.request.Request(
        args.url,
        data=raw,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(
            request, timeout=20
        ) as response:
            result = json.load(response)
            status = response.status

    except urllib.error.HTTPError as exc:
        print(
            "Upload rejected. HTTP:",
            exc.code,
            file=sys.stderr
        )
        sys.exit(1)

    except urllib.error.URLError as exc:
        print(
            "Upload connection failed:",
            exc.reason,
            file=sys.stderr
        )
        sys.exit(1)

    print("Upload HTTP:", status)
    print("Server response:", result.get("message"))

    if status != 200:
        sys.exit(1)


if __name__ == "__main__":
    main()
