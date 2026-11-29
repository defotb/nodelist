#!/usr/bin/env python3
"""OutsideTheBox production observation receiver."""

import fcntl
import hmac
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parent / "server"
sys.path.insert(0, str(SERVER))

import otb_registry_dev as otb_registry
import otb_transactions_dev as tx

HOST = "127.0.0.1"
PORT = 8766
MAX_SIZE = 262144

BASE = tx.BASE.parent
INCOMING = BASE / "incoming"

NODE_ID = re.compile(r"^[0-9a-fA-F]{64}$")


class Handler(BaseHTTPRequestHandler):

    def reply(self, status, message):
        body = json.dumps({"message": message}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path != "/api/v1/observations":
            return self.reply(404, "Not found")

        try:
            size = int(self.headers.get("Content-Length", "0"))

            if not 1 <= size <= MAX_SIZE:
                return self.reply(413, "Invalid request size")

            content_type = self.headers.get(
                "Content-Type", ""
            ).split(";")[0].strip().lower()

            if content_type != "application/json":
                return self.reply(415, "JSON required")

            auth = self.headers.get("Authorization", "")
            supplied = auth[7:] if auth.startswith("Bearer ") else ""

            if not supplied:
                return self.reply(401, "Unauthorized")

            with tx.LOCK.open("r") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)

                if tx.JOURNAL.exists():
                    return self.reply(
                        503, "Registration recovery required"
                    )

                config = json.loads(
                    tx.enrollment.CONFIG.read_text()
                )["chains"]

                tokens = json.loads(
                    (tx.BASE / "tokens.json").read_text()
                )

                registry = otb_registry.load_registry(
                    tx.BASE / "collector-status.json"
                )

                identity = None

                for chain, collectors in tokens.items():
                    for collector, secret in collectors.items():
                        if hmac.compare_digest(secret, supplied):
                            if identity is not None:
                                raise ValueError(
                                    "Ambiguous credential"
                                )
                            identity = (chain, collector)

                if identity is None:
                    return self.reply(401, "Unauthorized")

                chain, collector = identity

                record = registry["collectors"].get(
                    chain, {}
                ).get(collector)

                if not record:
                    return self.reply(403, "Unknown collector")

                state = record.get("status")

                if state not in ("pending", "enabled"):
                    return self.reply(403, "Collector disabled")

                now = datetime.now(timezone.utc)

                if state == "pending":
                    expires = datetime.fromisoformat(
                        record["expires_at"]
                    )

                    if expires.tzinfo is None or now >= expires:
                        return self.reply(
                            403, "Provisional registration expired"
                        )

                settings = config.get(chain)

                if not settings or not settings.get("enabled"):
                    return self.reply(
                        403, "Blockchain unavailable"
                    )

                data = json.loads(self.rfile.read(size))

                if not isinstance(data, dict):
                    raise ValueError("Expected JSON object")

                if data.get("network") != settings["network"]:
                    raise ValueError("Incorrect blockchain network")

                if data.get("collector") != collector:
                    raise ValueError("Collector identity mismatch")

                if data.get("chain", chain) != chain:
                    raise ValueError("Blockchain identity mismatch")

                nodes = data.get("nodes")

                if not isinstance(nodes, list) or not 1 <= len(nodes) <= 500:
                    raise ValueError("Invalid node list")

                ids = set()
                local = []

                for node in nodes:
                    if not isinstance(node, dict):
                        raise ValueError("Invalid node record")

                    node_id = node.get("id")

                    if not isinstance(node_id, str) or not NODE_ID.fullmatch(node_id):
                        raise ValueError("Invalid node ID")

                    if node_id.lower() in ids:
                        raise ValueError("Duplicate node ID")

                    ids.add(node_id.lower())

                    otb_registry.node_id_from_enode(
                        node.get("enode")
                    )

                    if node.get("collector") is True:
                        local.append(node)

                if len(local) != 1:
                    raise ValueError(
                        "Exactly one collector node required"
                    )

                observed = otb_registry.node_id_from_enode(
                    local[0]["enode"]
                )

                if state == "pending":
                    if observed != record["node_id"]:
                        return self.reply(
                            403, "Registered enode identity mismatch"
                        )

                elif collector not in settings["collectors"]:
                    return self.reply(
                        403, "Collector not approved"
                    )

                timestamp = datetime.fromisoformat(
                    data["timestamp"].replace("Z", "+00:00")
                )

                if timestamp.tzinfo is None:
                    raise ValueError("Timestamp requires timezone")

                age = (now - timestamp).total_seconds()

                if not -300 <= age <= 600:
                    raise ValueError(
                        "Observation timestamp outside allowed window"
                    )

                data["chain"] = chain
                data["collector"] = collector
                data["received_at"] = now.isoformat()

                # Pending and enabled observations share the
                # production incoming directory. Publishers decide
                # which observations appear in each Explorer.
                destination = INCOMING / chain
                destination.mkdir(parents=True, exist_ok=True)

                fd, temporary = tempfile.mkstemp(
                    prefix=".pending-incoming-",
                    dir=str(destination)
                )

                try:
                    with os.fdopen(fd, "w") as handle:
                        json.dump(data, handle, indent=2)
                        handle.write("\n")
                        handle.flush()
                        os.fsync(handle.fileno())

                    os.chmod(temporary, 0o600)

                    os.replace(
                        temporary,
                        destination / (collector + ".json")
                    )

                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)

                print(
                    f"Accepted {state} {chain}/{collector}: "
                    f"{len(nodes)} nodes",
                    flush=True
                )

                return self.reply(
                    200, "Observation accepted"
                )

        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.log_error("Invalid observation: %s", exc)
            return self.reply(400, "Invalid observation")

        except Exception:
            self.log_error("Internal processing error")
            return self.reply(500, "Internal server error")


if __name__ == "__main__":
    print(
        f"OTB production receiver on {HOST}:{PORT}",
        flush=True
    )

    HTTPServer((HOST, PORT), Handler).serve_forever()
