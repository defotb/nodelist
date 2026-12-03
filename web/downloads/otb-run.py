#!/usr/bin/env python3
# OTB Universal Collector Runner v2.1.0{alt,bsc,etho,etica}

import argparse
import json
import subprocess
import sys
from pathlib import Path

VERSION = "v3.0.0-universal"

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(
        description="OTB Collector Runner " + VERSION
    )

    parser.add_argument("--config", required=True)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()

    config = json.loads(Path(args.config).read_text())

    chain = config["chain"]
    collector = config["collector"]
    ipc = config["ipc"]
    output = config["output"]

    print("OTB Collector Runner", VERSION, flush=True)
    print("Chain:", chain, flush=True)
    print("Collector:", collector, flush=True)

    collect = [
        sys.executable,
        str(HERE / "otb-collect.py"),
        "--chain", chain,
        "--collector", collector,
        "--ipc", ipc,
        "--output", output
    ]

    identity_fields = (
        "network", "chain_id", "network_id"
    )

    supplied = [
        field in config for field in identity_fields
    ]

    if any(supplied) and not all(supplied):
        raise RuntimeError("Incomplete configured blockchain identity")

    identity_args = []

    if all(supplied):
        identity_args = [
            "--network", config["network"],
            "--chain-id", config["chain_id"],
            "--network-id", config["network_id"]
        ]
        collect.extend(identity_args)

    if config.get("advertise_ip"):
        collect.extend([
            "--advertise-ip",
            config["advertise_ip"]
        ])

    if config.get("collector_app_version"):
        collect.extend([
            "--collector-app-version",
            config["collector_app_version"]
        ])

    subprocess.run(collect, check=True)

    push = [
        sys.executable,
        str(HERE / "otb-push.py"),
        "--chain", chain,
        "--collector", collector,
        "--input", output
    ]

    push.extend(identity_args)

    if args.check_only:
        push.append("--check-only")
    else:
        push.extend([
            "--token-file",
            config["token_file"]
        ])

    subprocess.run(push, check=True)

    print("Collector cycle completed.", flush=True)


if __name__ == "__main__":
    main()
