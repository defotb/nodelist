#!/usr/bin/env python3
"""OutsideTheBox production multichain node feed publisher.

Source reconstruction of the original OTB publisher.
Aggregates authorized collector observations into public feeds.
"""

import json
import fcntl
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone

BASE = Path("/home/def/otb-node-directory")
CONFIG = BASE / "config/chains.json"
LOCK = BASE / "private/enroll.lock"
INCOMING = BASE / "incoming"
WEB = Path("/var/www/nodelist.outsidethebox.top/feeds")

MAX_AGE = 180

FIELDS = (
    "id",
    "enode",
    "client",
    "collector",
    "connected",
    "name",
    "block_height",
    "head_hash",
    "height_source",
    "sync_status",
    "protocols",
)


def publish_json(path, data):
    """Atomically publish JSON with permissions 0640."""
    fd, temp = tempfile.mkstemp(
        prefix=".feed-",
        dir=str(path.parent)
    )

    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, separators=(",", ":"))
            f.write("\n")

        os.chmod(temp, 0o640)
        os.replace(temp, path)

    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def process_chain(chain, settings):
    """Publish individual and aggregated collector observations."""

    source_dir = INCOMING / chain
    output_dir = WEB / chain

    # Prepare publication directory for newly enabled chains.
    if output_dir.is_symlink():
        raise RuntimeError("Symlinked blockchain feed directory")

    output_dir.mkdir(mode=0o750, exist_ok=True)

    if not output_dir.is_dir():
        raise RuntimeError("Invalid blockchain feed directory")

    merged = {}
    edges = set()
    timestamps = []
    active_sources = []

    for collector in settings["collectors"]:
        source = source_dir / (collector + ".json")

        if not source.exists():
            print(chain, collector, "no observation")
            continue

        try:
            data = json.loads(source.read_text())

            if data.get("chain") != chain:
                raise ValueError("Chain mismatch")

            if data.get("network") != settings["network"]:
                raise ValueError("Network mismatch")

            if data.get("collector") != collector:
                raise ValueError("Collector mismatch")

            received = datetime.fromisoformat(
                data["received_at"].replace("Z", "+00:00")
            )

            age = (
                datetime.now(timezone.utc) - received
            ).total_seconds()

            if age < -300 or age > MAX_AGE:
                print(chain, collector, "stale observation")
                continue

            nodes = [
                {k: n[k] for k in FIELDS if k in n}
                for n in data["nodes"]
                if isinstance(n, dict)
            ]

        except (ValueError, KeyError, TypeError, OSError) as exc:
            print(chain, collector, "skipped:", exc)
            continue

        public = {
            "network": settings["network"],
            "chain": chain,
            "collector": collector,
            "timestamp": data["timestamp"],
            "total_nodes": len(nodes),
            "connected_peers": sum(
                1 for n in nodes
                if not n.get("collector")
                and n.get("connected") is True
            ),
            "nodes": nodes,
        }

        publish_json(
            output_dir / (collector + ".json"),
            public
        )

        active_sources.append(collector)
        timestamps.append(data["timestamp"])

        local = next(
            (n for n in nodes if n.get("collector") is True),
            None
        )

        for node in nodes:
            node_id = node.get("id")

            if not node_id:
                continue

            if node_id not in merged:
                merged[node_id] = dict(node)
                merged[node_id]["sources"] = [collector]

                merged[node_id]["_height_time"] = (
                    data["timestamp"]
                    if node.get("block_height") is not None
                    else ""
                )

            else:
                old = merged[node_id]

                if collector not in old["sources"]:
                    old["sources"].append(collector)

                if node.get("collector") is True:
                    old["collector"] = True
                    old["name"] = (
                        node.get("name") or old.get("name")
                    )

                if node.get("connected") is True:
                    old["connected"] = True

                for field in ("client", "enode", "protocols"):
                    if not old.get(field) and node.get(field):
                        old[field] = node[field]

                if node.get("block_height") is not None:
                    if (
                        old.get("block_height") is None
                        or data["timestamp"] >= old["_height_time"]
                    ):
                        for field in (
                            "block_height",
                            "head_hash",
                            "height_source"
                        ):
                            old[field] = node.get(field)

                        old["_height_time"] = data["timestamp"]

                if (
                    node.get("collector") is True
                    and "sync_status" in node
                ):
                    old["sync_status"] = node["sync_status"]

            if (
                local
                and node.get("connected") is True
                and node_id != local["id"]
            ):
                edges.add((local["id"], node_id))

    # Remove collector-specific feeds for inactive observations.
    for collector in settings["collectors"]:
        if collector not in active_sources:
            stale_feed = output_dir / (collector + ".json")

            if stale_feed.exists():
                stale_feed.unlink()
                print(chain, collector, "stale public feed removed")

    combined = {
        "network": settings["network"],
        "chain": chain,
        "collector": "All collectors",
        "timestamp": (
            max(timestamps)
            if timestamps
            else datetime.now(timezone.utc).isoformat()
        ),
        "total_nodes": len(merged),
        "connected_peers": sum(
            1 for n in merged.values()
            if n.get("connected") is True
            and not n.get("collector")
        ),
        "sources": active_sources,
        "nodes": [
            {
                k: v
                for k, v in n.items()
                if k != "_height_time"
            }
            for n in merged.values()
        ],
        "edges": [
            {"from": a, "to": b}
            for a, b in sorted(edges)
        ],
    }

    publish_json(output_dir / "all.json", combined)

    print(
        chain, "published:",
        len(merged), "nodes,",
        len(active_sources), "active collectors"
    )


def main():
    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        config = json.loads(CONFIG.read_text())["chains"]

        for chain, settings in config.items():
            if settings.get("enabled"):
                process_chain(chain, settings)

        # Keep enrichment under the same enrollment lock.
        publish_collector_versions()



# Preserve the original publisher's processing and enrich only
# the authenticated collector nodes with installer version metadata.
def publish_collector_versions():
    import json
    import os
    import re
    import tempfile

    base = Path("/home/def/otb-node-directory")
    incoming = base / "incoming"
    output = Path("/var/www/nodelist.outsidethebox.top/feeds")

    valid_version = re.compile(
        r"v[0-9]+\.[0-9]+\.[0-9]+(?:-beta)?"
    )

    registry = json.loads(
        (base / "config/chains.json").read_text()
    )
    chains = registry["chains"]

    if not isinstance(chains, dict) or not chains:
        raise ValueError("Invalid blockchain registry")

    for chain in sorted(chains):
        if not chains[chain].get("enabled", False):
            continue

        feed_path = output / chain / "all.json"

        if not feed_path.is_file():
            continue

        feed = json.loads(feed_path.read_text())
        active = set(feed.get("sources", []))
        versions = {}

        for collector in active:
            if not isinstance(collector, str):
                continue
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", collector):
                continue
            if collector in (".", ".."):
                continue

            source_path = incoming / chain / (collector + ".json")

            if not source_path.is_file() or source_path.is_symlink():
                continue

            observation = json.loads(source_path.read_text())

            if observation.get("collector") != collector:
                continue

            for node in observation.get("nodes", []):
                if not isinstance(node, dict):
                    continue
                if node.get("collector") is not True:
                    continue

                version = node.get("collector_app_version")

                if (
                    isinstance(version, str)
                    and valid_version.fullmatch(version)
                    and isinstance(node.get("id"), str)
                ):
                    versions[node["id"]] = version

        for target in [feed_path] + [
            output / chain / (name + ".json")
            for name in active
            if isinstance(name, str)
            and re.fullmatch(r"[A-Za-z0-9_.-]+", name)
            and name not in (".", "..")
        ]:
            if not target.is_file() or target.is_symlink():
                continue

            data = json.loads(target.read_text())
            changed = False

            for node in data.get("nodes", []):
                if not isinstance(node, dict):
                    continue

                version = versions.get(node.get("id"))

                if node.get("collector") is True and version:
                    if node.get("collector_app_version") != version:
                        node["collector_app_version"] = version
                        changed = True

            if not changed:
                continue

            fd, temporary = tempfile.mkstemp(
                prefix=".version-",
                dir=str(target.parent)
            )

            try:
                with os.fdopen(fd, "w") as handle:
                    json.dump(data, handle, separators=(",", ":"))
                    handle.write("\n")
                os.chmod(temporary, 0o640)
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)

            print("Collector versions published:", target)


if __name__ == "__main__":
    main()
