#!/usr/bin/env python3
"""OTB enrollment transaction writer — isolated development."""

import fcntl
import importlib.util
import json
import os
import tempfile
from pathlib import Path

import otb_registry_dev as otb_registry
import otb_consistency_dev

# Use the existing production enrollment registry.
# This must match the enrollment service's registration directory.
BASE = Path("/home/def/otb-node-directory/private")

FILES = {
    "tokens": "tokens.json",
    "registry": "collector-status.json",
    "config": "chains.json",
}

# Share the existing enrollment server's journal and recovery.
spec = importlib.util.spec_from_file_location(
    "otb_enrollment_shared_dev",
    Path(__file__).resolve().parent / "otb-enrollment-dev.py"
)
enrollment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(enrollment)

JOURNAL = enrollment.JOURNAL
LOCK = enrollment.LOCK

assert enrollment.REGISTRATION == BASE
assert JOURNAL == BASE / "enroll-transaction.json"
assert LOCK == BASE / "enroll.lock"


def save_json(path, data):
    """Atomically replace one JSON file, using private permissions."""
    fd, temporary = tempfile.mkstemp(
        prefix=".transaction-",
        dir=str(path.parent)
    )

    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        os.chmod(temporary, 0o600)
        os.replace(temporary, path)

        directory_fd = os.open(
            str(path.parent), os.O_RDONLY
        )

        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def validate_transaction(data):
    if not isinstance(data, dict):
        raise ValueError("Invalid transaction")

    if set(data) != set(FILES):
        raise ValueError("Incomplete transaction")

    if not all(isinstance(value, dict)
               for value in data.values()):
        raise ValueError("Invalid transaction contents")

    if data["registry"].get("version") != 1:
        raise ValueError("Invalid registry version")

    # Validate using the existing registration library.
    # The temporary registry is restricted to our test folder.
    fd, temporary = tempfile.mkstemp(
        prefix=".validate-",
        dir=str(BASE)
    )

    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(data["registry"], handle)

        otb_registry.load_registry(temporary)

        # Reject inconsistent registration data before
        # writing the shared transaction journal.
        otb_consistency_dev.validate(
            data["tokens"],
            data["config"],
            data["registry"]
        )

    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def recover_locked():
    """Recover the shared journal; caller holds the enrollment lock."""
    if not JOURNAL.exists():
        return False

    enrollment.recover_pending()
    return True


def recover():
    """Recover an interrupted transaction under the file lock."""
    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return recover_locked()


def commit_locked(staged, removal=None):
    """Commit through shared enrollment recovery.

    Caller must hold the exclusive enrollment lock.
    """
    validate_transaction(staged)

    if removal is not None:
        if not isinstance(removal, dict):
            raise ValueError("Invalid removal")

        if set(removal) != {"chain", "collector", "scope"}:
            raise ValueError("Incomplete removal")

        chain = removal["chain"]
        collector = removal["collector"]
        scope = removal["scope"]

        if (
            not isinstance(chain, str)
            or not isinstance(collector, str)
            or not otb_registry.VALID_NAME.fullmatch(chain)
            or not otb_registry.VALID_NAME.fullmatch(collector)
            or chain in (".", "..")
            or collector in (".", "..")
            or scope not in ("pending", "approved")
        ):
            raise ValueError("Invalid removal target")

        record = staged["registry"]["collectors"].get(
            chain, {}
        ).get(collector)

        if record is None or record["status"] != "revoked":
            raise ValueError("Removal requires revoked collector")

        if collector in staged["tokens"].get(chain, {}):
            raise ValueError("Revoked collector retains token")

        if collector in staged["config"]["chains"][chain]["collectors"]:
            raise ValueError("Revoked collector remains approved")

    if JOURNAL.exists():
        raise RuntimeError(
            "Pending transaction requires recovery"
        )

    # Preserve invitations from the current locked database.
    invitations = json.loads(
        enrollment.INVITES.read_text()
    )

    if not isinstance(invitations, dict):
        raise ValueError("Invalid invitations database")

    transaction = {
        "tokens": staged["tokens"],
        "config": staged["config"],
        "invitations": invitations,
        "registry": staged["registry"]
    }

    if removal is not None:
        transaction["removal"] = dict(removal)

    # Durable journal first; shared recovery performs all writes.
    save_json(JOURNAL, transaction)
    enrollment.recover_pending()


def commit(staged):
    """Reject externally prepared registration snapshots.

    Call an operation that loads current state under the
    enrollment lock instead.
    """
    raise RuntimeError(
        "Direct snapshot commits are disabled; "
        "use a lock-protected registration operation"
    )


def enroll_provisional(chain, collector, enode):
    """Validate and register a collector under one exclusive lock."""
    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        # Finish any interrupted transaction first.
        recover_locked()

        config = json.loads(
            (enrollment.CONFIG).read_text()
        )
        tokens = json.loads(
            (BASE / "tokens.json").read_text()
        )
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        result = otb_registry.stage_provisional_registration(
            registry, tokens, config,
            chain, collector, enode
        )

        staged = {
            "tokens": result["tokens"],
            "registry": result["registry"],
            "config": result["config"]
        }

        commit_locked(staged)

        return {
            "chain": chain,
            "collector": collector,
            "token": result["token"],
            "status": "pending",
            "expires_at": result["registry"]["collectors"]
                [chain][collector]["expires_at"]
        }




def approve_collector(chain, collector):
    """Approve a pending collector under the enrollment lock."""
    from datetime import datetime, timezone

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        recover_locked()

        config = json.loads(
            (enrollment.CONFIG).read_text()
        )
        tokens = json.loads(
            (BASE / "tokens.json").read_text()
        )
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        if chain not in config["chains"]:
            raise ValueError("Unknown blockchain")

        settings = config["chains"][chain]

        if not settings.get("enabled"):
            raise ValueError("Blockchain disabled")

        record = registry["collectors"].get(
            chain, {}
        ).get(collector)

        if record is None:
            raise ValueError("Collector not registered")

        if record.get("status") != "pending":
            raise ValueError("Collector is not pending")

        expires = datetime.fromisoformat(
            record["expires_at"]
        )
        now = datetime.now(timezone.utc)

        if expires.tzinfo is None or now >= expires:
            raise ValueError("Provisional registration expired")

        if collector not in tokens.get(chain, {}):
            raise ValueError("Collector credential missing")

        if collector in settings["collectors"]:
            raise ValueError("Collector already approved")

        staged = {
            "tokens": tokens,
            "registry": registry,
            "config": config
        }

        record["status"] = "enabled"
        record["updated_at"] = now.isoformat()
        record["last_action"] = "admin_approved"

        settings["collectors"].append(collector)

        commit_locked(staged)

        return {
            "chain": chain,
            "collector": collector,
            "status": "enabled",
            "node_id": record["node_id"]
        }



def set_collector_enabled(chain, collector, enabled):
    """Suspend or re-enable an approved collector.

    Internal administrator operation; caller authorization
    must be enforced before exposing this through an API.
    """
    from datetime import datetime, timezone

    if not isinstance(enabled, bool):
        raise ValueError("Enabled must be a boolean")

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        recover_locked()

        config = json.loads(
            (enrollment.CONFIG).read_text()
        )
        tokens = json.loads(
            (BASE / "tokens.json").read_text()
        )
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        if chain not in config["chains"]:
            raise ValueError("Unknown blockchain")

        settings = config["chains"][chain]

        record = registry["collectors"].get(
            chain, {}
        ).get(collector)

        if record is None:
            raise ValueError("Collector not registered")

        current = record["status"]
        expected = "suspended" if enabled else "enabled"

        if current != expected:
            raise ValueError(
                "Invalid collector status transition"
            )

        if collector not in settings["collectors"]:
            raise ValueError("Collector not approved")

        if collector not in tokens.get(chain, {}):
            raise ValueError("Collector credential missing")

        new_status = "enabled" if enabled else "suspended"

        record["status"] = new_status
        record["updated_at"] = datetime.now(
            timezone.utc
        ).isoformat()
        record["last_action"] = (
            "admin_enabled" if enabled else "admin_suspended"
        )

        commit_locked({
            "tokens": tokens,
            "config": config,
            "registry": registry
        })

        return {
            "chain": chain,
            "collector": collector,
            "status": new_status,
            "node_id": record.get("node_id")
        }


def _admin_remove_collector(chain, collector, action):
    """Perform an internal, lock-protected administrator removal."""
    from datetime import datetime, timezone

    if action not in ("deny", "revoke"):
        raise ValueError("Invalid administrator removal action")

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        recover_locked()

        config = json.loads(
            (enrollment.CONFIG).read_text()
        )
        tokens = json.loads(
            (BASE / "tokens.json").read_text()
        )
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        if chain not in config["chains"]:
            raise ValueError("Unknown blockchain")

        settings = config["chains"][chain]
        record = registry["collectors"].get(
            chain, {}
        ).get(collector)

        if record is None:
            raise ValueError("Collector not registered")

        status = record["status"]
        approved = collector in settings["collectors"]

        if action == "deny":
            if status != "pending" or approved:
                raise ValueError(
                    "Denial requires a pending collector"
                )
            scope = "pending"
            last_action = "admin_denied"

        else:
            if status not in ("enabled", "suspended"):
                raise ValueError(
                    "Revocation requires an approved collector"
                )
            if not approved:
                raise ValueError("Approved membership missing")
            scope = "approved"
            last_action = "admin_revoked"

        if collector not in tokens.get(chain, {}):
            raise ValueError("Collector credential missing")

        node_id = record.get("node_id")

        # Preserve the identity reservation.
        record["status"] = "revoked"
        record["updated_at"] = datetime.now(
            timezone.utc
        ).isoformat()
        record["last_action"] = last_action

        # Remove credentials and approved membership as applicable.
        del tokens[chain][collector]

        if scope == "approved":
            settings["collectors"].remove(collector)

        commit_locked(
            {
                "tokens": tokens,
                "config": config,
                "registry": registry
            },
            removal={
                "chain": chain,
                "collector": collector,
                "scope": scope
            }
        )

        return {
            "chain": chain,
            "collector": collector,
            "status": "revoked",
            "node_id": node_id,
            "action": last_action
        }


def deny_collector(chain, collector):
    """Deny a pending collector registration."""
    return _admin_remove_collector(chain, collector, "deny")


def revoke_collector(chain, collector):
    """Revoke an enabled or suspended collector registration."""
    return _admin_remove_collector(chain, collector, "revoke")


if __name__ == "__main__":
    print("OTB transaction module — development")
    print("Test directory:", BASE)
    print("No transactions executed.")


def create_chain(chain, name, network, chain_id, network_id):
    """Register a blockchain using the shared enrollment transaction."""

    import re

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 80
        or name != name.strip()
    ):
        raise ValueError("Invalid blockchain name")

    if (
        not isinstance(network, str)
        or not re.fullmatch(r"[A-Z][A-Z0-9_-]{1,31}", network)
    ):
        raise ValueError("Invalid network label")

    if (
        not isinstance(network_id, str)
        or not re.fullmatch(r"[0-9]{1,12}", network_id)
        or int(network_id) < 1
    ):
        raise ValueError("Invalid network ID")

    if (
        not isinstance(chain_id, str)
        or not re.fullmatch(r"[0-9]{1,12}", chain_id)
        or int(chain_id) < 1
    ):
        raise ValueError("Invalid chain ID")

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        recover_locked()

        config = json.loads(enrollment.CONFIG.read_text())
        tokens = json.loads((BASE / "tokens.json").read_text())
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        if chain in config["chains"]:
            raise ValueError("Blockchain already registered")

        # Preserve identities reserved by revoked registrations.
        # Compare names and identifiers without case sensitivity.
        requested_name = name.casefold()
        requested_id = chain.casefold()

        for existing_id, existing in config["chains"].items():
            if not isinstance(existing, dict):
                raise ValueError("Invalid blockchain registration")

            existing_name = existing.get("name")

            if not isinstance(existing_name, str):
                raise ValueError("Invalid registered blockchain name")

            if (
                requested_id == existing_id.casefold()
                or requested_name == existing_name.casefold()
                or requested_name == existing_id.casefold()
                or requested_id == existing_name.casefold()
            ):
                raise ValueError(
                    "Blockchain identity already registered"
                )

        if (
            chain in tokens
            or chain in registry["collectors"]
        ):
            raise ValueError("Existing blockchain registration data")

        config["chains"][chain] = {
            "name": name,
            "network": network,
            "chain_id": chain_id,
            "network_id": network_id,
            "status": "inactive",
            "enabled": False,
            "collectors": []
        }

        tokens[chain] = {}
        registry["collectors"][chain] = {}

        staged = {
            "tokens": tokens,
            "registry": registry,
            "config": config
        }

        commit_locked(staged)

        return {
            "chain": chain,
            "name": name,
            "network": network,
            "chain_id": chain_id,
            "network_id": network_id,
            "status": "inactive",
            "enabled": False
        }


def stage_chain_config_edit(
    config, chain, name, chain_id, network_id
):
    """Stage safe blockchain metadata changes without writing files."""

    import re

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 80
        or name != name.strip()
    ):
        raise ValueError("Invalid blockchain name")

    if not isinstance(config, dict):
        raise ValueError("Invalid blockchain configuration")

    chains = config.get("chains")

    if not isinstance(chains, dict):
        raise ValueError("Invalid blockchain registry")

    entry = chains.get(chain)

    if not isinstance(entry, dict):
        raise ValueError("Blockchain not registered")

    updates = {}

    for field, proposed in (
        ("chain_id", chain_id),
        ("network_id", network_id)
    ):
        if not isinstance(proposed, str):
            raise ValueError("Invalid " + field)

        existing = entry.get(field)

        if existing is not None and (
            not isinstance(existing, str)
            or not re.fullmatch(r"[0-9]{1,12}", existing)
            or int(existing) < 1
        ):
            raise ValueError("Invalid existing " + field)

        if proposed == "":
            updates[field] = existing
            continue

        if (
            not re.fullmatch(r"[0-9]{1,12}", proposed)
            or int(proposed) < 1
        ):
            raise ValueError("Invalid " + field)

        if existing is not None and proposed != existing:
            raise ValueError(
                "Existing " + field + " cannot be replaced"
            )

        updates[field] = proposed

    entry["name"] = name

    for field, value in updates.items():
        if value is not None:
            entry[field] = value

    return {
        "chain": chain,
        "name": entry["name"],
        "network": entry["network"],
        "chain_id": entry.get("chain_id"),
        "network_id": entry.get("network_id"),
        "status": entry.get(
            "status",
            "active" if entry.get("enabled") else "inactive"
        ),
        "enabled": entry["enabled"]
    }


def edit_chain(chain, name, chain_id, network_id):
    """Edit blockchain metadata through the shared transaction journal."""

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        recover_locked()

        config = json.loads(enrollment.CONFIG.read_text())
        tokens = json.loads((BASE / "tokens.json").read_text())
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        original_entry = json.loads(json.dumps(
            config["chains"].get(chain)
        ))

        result = stage_chain_config_edit(
            config, chain, name, chain_id, network_id
        )

        if config["chains"][chain] == original_entry:
            result["changed"] = False
            return result

        staged = {
            "tokens": tokens,
            "registry": registry,
            "config": config
        }

        commit_locked(staged)

        result["changed"] = True
        return result


def stage_chain_transition(config, chain, action):
    """Stage a blockchain status transition in an in-memory config.

    Does not commit, publish, archive feeds, or modify live files.
    Caller must perform those operations under the appropriate locks.
    """

    if not isinstance(config, dict):
        raise ValueError("Invalid blockchain configuration")

    chains = config.get("chains")
    if not isinstance(chains, dict) or chain not in chains:
        raise ValueError("Blockchain not registered")

    entry = chains[chain]
    if not isinstance(entry, dict):
        raise ValueError("Invalid blockchain entry")

    enabled = entry.get("enabled")
    if not isinstance(enabled, bool):
        raise ValueError("Invalid blockchain enabled flag")

    # Legacy registrations have no explicit status.
    status = entry.get("status")
    if status is None:
        status = "active" if enabled else "inactive"

    expected_enabled = {
        "active": True,
        "inactive": False,
        "suspended": False,
        "revoked": False
    }

    if status not in expected_enabled:
        raise ValueError("Invalid blockchain status")

    if enabled is not expected_enabled[status]:
        raise ValueError("Inconsistent blockchain status")

    transitions = {
        "enable": (("inactive",), "active"),
        "suspend": (("active",), "suspended"),
        "resume": (("suspended",), "active"),
        "revoke": (("active", "suspended"), "revoked"),
        "restore": (("revoked",), "inactive")
    }

    if action not in transitions:
        raise ValueError("Unsupported blockchain action")

    required, resulting = transitions[action]

    if status not in required:
        raise ValueError(
            "Cannot " + action + " blockchain in " +
            status + " state"
        )

    entry["status"] = resulting
    entry["enabled"] = resulting == "active"

    return {
        "chain": chain,
        "previous_status": status,
        "status": resulting,
        "enabled": entry["enabled"]
    }


def activate_chain(chain, action):
    """Enable or resume a blockchain using the shared transaction journal.

    Suspension requires coordinated feed withdrawal and is deliberately
    not supported by this function.
    """

    if action not in ("enable", "resume"):
        raise ValueError("Unsupported activation action")

    if (
        not isinstance(chain, str)
        or not otb_registry.VALID_NAME.fullmatch(chain)
        or chain in (".", "..")
    ):
        raise ValueError("Invalid blockchain identifier")

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        recover_locked()

        config = json.loads(enrollment.CONFIG.read_text())
        tokens = json.loads((BASE / "tokens.json").read_text())
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        result = stage_chain_transition(
            config, chain, action
        )

        staged = {
            "tokens": tokens,
            "registry": registry,
            "config": config
        }

        commit_locked(staged)

        if action == "resume":
            result["archive_history"] = (
                rotate_chain_feed_archives(
                    chain, BASE / "suspended-feeds"
                )
            )

        return result


def withdraw_chain_feeds(chain, public_root, archive_root):
    """Preserve and withdraw a blockchain's published directories.

    Caller must coordinate the publishers before invoking this function.
    Directory moves must be on the same filesystem. An interrupted
    withdrawal may be retried without overwriting an archived directory.
    """

    import re

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    public_root = Path(public_root)
    archive_root = Path(archive_root)

    locations = (
        ("public", public_root / "feeds"),
        ("pending", public_root / "pending-feeds")
    )

    # Check every destination before moving anything.
    plans = []

    for label, root in locations:
        source = root / chain
        destination = archive_root / label / chain

        if source.is_symlink() or destination.is_symlink():
            raise RuntimeError("Symlink feed directory rejected")

        if source.exists() and not source.is_dir():
            raise RuntimeError("Invalid feed source")

        if destination.exists() and not destination.is_dir():
            raise RuntimeError("Invalid feed archive")

        if source.exists() and destination.exists():
            raise RuntimeError(
                "Feed source and archive both exist: " + label
            )

        plans.append((label, source, destination))

    result = {}

    for label, source, destination in plans:
        if source.exists():
            destination.parent.mkdir(
                parents=True, exist_ok=True, mode=0o700
            )

            source.rename(destination)
            result[label] = "archived"

        elif destination.exists():
            result[label] = "already archived"

        else:
            result[label] = "no existing feed"

        if source.exists() or source.is_symlink():
            raise RuntimeError(
                "Feed withdrawal incomplete: " + label
            )

    return result


def suspend_chain(chain, public_root=None, archive_root=None):
    """Commit suspension and withdraw feed directories.

    Coordinated with publishers through the shared enrollment lock.
    Interrupted feed withdrawals are reconciled during publication.
    """

    import re

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    if public_root is None:
        public_root = Path(
            "/var/www/nodelist.outsidethebox.top"
        )

    if archive_root is None:
        archive_root = BASE / "suspended-feeds"

    public_root = Path(public_root)
    archive_root = Path(archive_root)

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        recover_locked()

        config = json.loads(enrollment.CONFIG.read_text())
        tokens = json.loads((BASE / "tokens.json").read_text())
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        entry = config["chains"].get(chain)

        if not isinstance(entry, dict):
            raise ValueError("Blockchain not registered")

        status = entry.get(
            "status",
            "active" if entry.get("enabled") else "inactive"
        )

        if status == "active":
            # Validate without modifying the configuration yet.
            staged_config = json.loads(json.dumps(config))
            result = stage_chain_transition(
                staged_config, chain, "suspend"
            )

            staged = {
                "tokens": tokens,
                "registry": registry,
                "config": staged_config
            }

            # The shared transaction journal commits the registry
            # before the feed directories are withdrawn.
            commit_locked(staged)

        elif status == "suspended":
            if entry.get("enabled") is not False:
                raise ValueError(
                    "Inconsistent suspended blockchain"
                )

            # Allow completion of an interrupted withdrawal.
            result = {
                "chain": chain,
                "previous_status": "suspended",
                "status": "suspended",
                "enabled": False
            }

        else:
            raise ValueError(
                "Cannot suspend blockchain in " + status + " state"
            )

        result["feeds"] = withdraw_chain_feeds(
            chain, public_root, archive_root
        )

        result["listings"] = withdraw_chain_listings(
            chain, public_root
        )

        # Verify withdrawal before reporting completion.
        for category in ("feeds", "pending-feeds"):
            directory = public_root / category

            if (directory / chain).exists():
                raise RuntimeError(
                    "Suspended blockchain feed still published"
                )

            listing = json.loads(
                (directory / "chains.json").read_text()
            )

            if chain in listing["chains"]:
                raise RuntimeError(
                    "Suspended blockchain still listed"
                )

        return result



def revoke_chain(chain, public_root=None, archive_root=None):
    """Revoke a blockchain without deleting its registration or tokens.

    Feed withdrawal shares the enrollment lock with publishers.
    Repeated calls can complete interrupted withdrawal.
    """

    import re

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    if public_root is None:
        public_root = Path("/var/www/nodelist.outsidethebox.top")

    if archive_root is None:
        archive_root = BASE / "suspended-feeds"

    public_root = Path(public_root)
    archive_root = Path(archive_root)

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        recover_locked()

        config = json.loads(enrollment.CONFIG.read_text())
        tokens = json.loads((BASE / "tokens.json").read_text())
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        entry = config["chains"].get(chain)

        if not isinstance(entry, dict):
            raise ValueError("Blockchain not registered")

        status = entry.get(
            "status",
            "active" if entry.get("enabled") else "inactive"
        )

        if status in ("active", "suspended"):
            staged_config = json.loads(json.dumps(config))
            result = stage_chain_transition(
                staged_config, chain, "revoke"
            )

            commit_locked({
                "tokens": tokens,
                "registry": registry,
                "config": staged_config
            })

        elif status == "revoked":
            if entry.get("enabled") is not False:
                raise ValueError("Inconsistent revoked blockchain")

            result = {
                "chain": chain,
                "previous_status": "revoked",
                "status": "revoked",
                "enabled": False
            }

        else:
            raise ValueError(
                "Cannot revoke blockchain in " + status + " state"
            )

        result["feeds"] = withdraw_chain_feeds(
            chain, public_root, archive_root
        )

        result["listings"] = withdraw_chain_listings(
            chain, public_root
        )

        for category in ("feeds", "pending-feeds"):
            directory = public_root / category

            if (directory / chain).exists():
                raise RuntimeError(
                    "Revoked blockchain feed still published"
                )

            listing = json.loads(
                (directory / "chains.json").read_text()
            )

            if chain in listing["chains"]:
                raise RuntimeError(
                    "Revoked blockchain still listed"
                )

        return result



def restore_chain(chain, public_root=None, archive_root=None):
    """Restore a revoked registration as inactive without changing tokens.

    Complete publication withdrawal before restoring the registration.
    The administrator must explicitly enable the restored blockchain.
    """

    import re

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    if public_root is None:
        public_root = Path("/var/www/nodelist.outsidethebox.top")

    if archive_root is None:
        archive_root = BASE / "suspended-feeds"

    public_root = Path(public_root)
    archive_root = Path(archive_root)

    with LOCK.open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)

        recover_locked()

        config = json.loads(enrollment.CONFIG.read_text())
        tokens = json.loads((BASE / "tokens.json").read_text())
        registry = otb_registry.load_registry(
            BASE / "collector-status.json"
        )

        entry = config["chains"].get(chain)

        if not isinstance(entry, dict):
            raise ValueError("Blockchain not registered")

        if (
            entry.get("status") != "revoked"
            or entry.get("enabled") is not False
        ):
            raise ValueError(
                "Only a disabled revoked blockchain can be restored"
            )

        # Finish any interrupted withdrawal while still revoked.
        feeds = withdraw_chain_feeds(
            chain, public_root, archive_root
        )

        listings = withdraw_chain_listings(
            chain, public_root
        )

        for category in ("feeds", "pending-feeds"):
            directory = public_root / category
            feed = directory / chain

            if feed.exists() or feed.is_symlink():
                raise RuntimeError(
                    "Blockchain feed remains published"
                )

            listing = json.loads(
                (directory / "chains.json").read_text()
            )

            if chain in listing["chains"]:
                raise RuntimeError(
                    "Blockchain remains publicly listed"
                )

        staged_config = json.loads(json.dumps(config))
        result = stage_chain_transition(
            staged_config, chain, "restore"
        )

        commit_locked({
            "tokens": tokens,
            "registry": registry,
            "config": staged_config
        })

        result["feeds"] = feeds
        result["listings"] = listings

        return result


def withdraw_chain_listings(chain, public_root):
    """Remove one chain from public and pending blockchain listings.

    Caller holds the shared enrollment lock. This operation is
    retryable, but cross-file crash recovery is handled separately.
    """

    import re
    import stat

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    root = Path(public_root)

    paths = (
        root / "feeds" / "chains.json",
        root / "pending-feeds" / "chains.json"
    )

    updates = []

    # Validate both listings before modifying either.
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise RuntimeError("Invalid blockchain listing: " + str(path))

        data = json.loads(path.read_text())

        if not isinstance(data, dict):
            raise ValueError("Invalid blockchain listing")

        chains = data.get("chains")

        if not isinstance(chains, dict):
            raise ValueError("Missing blockchain listing entries")

        chains.pop(chain, None)
        updates.append((path, data))

    for path, data in updates:
        fd, temporary = tempfile.mkstemp(
            prefix=".chains-withdraw-",
            dir=str(path.parent)
        )

        try:
            mode = stat.S_IMODE(path.stat().st_mode)
            os.fchmod(fd, mode)

            with os.fdopen(fd, "w") as handle:
                json.dump(data, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(temporary, path)

            directory_fd = os.open(
                str(path.parent), os.O_RDONLY
            )
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)

        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    return {
        "chain": chain,
        "public_listing": "updated",
        "pending_listing": "updated"
    }


def reconcile_suspended_chains_locked(
    config, public_root, archive_root
):
    """Complete unfinished withdrawals for suspended blockchains.

    Caller must hold the shared enrollment lock. This function
    does not modify blockchain registry records.
    """

    if not isinstance(config, dict):
        raise ValueError("Invalid blockchain configuration")

    chains = config.get("chains")
    if not isinstance(chains, dict):
        raise ValueError("Invalid blockchain registry")

    recovered = []

    for chain, entry in chains.items():
        if not isinstance(entry, dict):
            raise ValueError("Invalid blockchain entry")

        if entry.get("status") not in ("suspended", "revoked"):
            continue

        if entry.get("enabled") is not False:
            raise ValueError(
                "Withdrawn blockchain remains enabled: " + chain
            )

        feeds = withdraw_chain_feeds(
            chain, public_root, archive_root
        )

        listings = withdraw_chain_listings(
            chain, public_root
        )

        for category in ("feeds", "pending-feeds"):
            directory = Path(public_root) / category

            if (directory / chain).exists():
                raise RuntimeError(
                    "Suspended feed still published: " + chain
                )

            listing = json.loads(
                (directory / "chains.json").read_text()
            )

            if chain in listing["chains"]:
                raise RuntimeError(
                    "Suspended blockchain still listed: " + chain
                )

        recovered.append({
            "chain": chain,
            "feeds": feeds,
            "listings": listings
        })

    return recovered


def rotate_chain_feed_archives(chain, archive_root):
    """Retain existing suspension archives before resuming a chain.

    Caller must hold the shared enrollment lock.
    Does not change blockchain registration or published feeds.
    """

    import re
    import uuid

    if (
        not isinstance(chain, str)
        or not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", chain)
    ):
        raise ValueError("Invalid blockchain identifier")

    archive_root = Path(archive_root)

    if archive_root.is_symlink():
        raise RuntimeError("Symlink archive root rejected")

    history = archive_root / "history" / chain

    plans = []

    for label in ("public", "pending"):
        source = archive_root / label / chain

        if source.is_symlink():
            raise RuntimeError("Symlink archive rejected")

        if source.exists():
            if not source.is_dir():
                raise RuntimeError("Invalid archive directory")

            plans.append((label, source))

    if not plans:
        return {}

    if history.is_symlink():
        raise RuntimeError("Symlink archive history rejected")

    history.mkdir(parents=True, exist_ok=True, mode=0o700)

    result = {}

    for label, source in plans:
        while True:
            identifier = uuid.uuid4().hex
            destination = history / (label + "-" + identifier)

            if not destination.exists() and not destination.is_symlink():
                break

        source.rename(destination)

        if source.exists() or source.is_symlink():
            raise RuntimeError("Archive rotation incomplete")

        result[label] = str(destination)

    return result


def reconcile_active_chain_archives_locked(config, archive_root):
    """Rotate leftover archives for active blockchains.

    Caller must hold the shared enrollment lock.
    Does not change registry records or public feeds.
    """

    if not isinstance(config, dict):
        raise ValueError("Invalid blockchain configuration")

    chains = config.get("chains")
    if not isinstance(chains, dict):
        raise ValueError("Invalid blockchain registry")

    recovered = []

    for chain, entry in chains.items():
        if not isinstance(entry, dict):
            raise ValueError("Invalid blockchain entry")

        enabled = entry.get("enabled")
        if not isinstance(enabled, bool):
            raise ValueError("Invalid blockchain enabled flag")

        status = entry.get(
            "status",
            "active" if enabled else "inactive"
        )

        if status != "active":
            continue

        if enabled is not True:
            raise ValueError(
                "Active blockchain is disabled: " + chain
            )

        rotated = rotate_chain_feed_archives(
            chain, archive_root
        )

        if rotated:
            recovered.append({
                "chain": chain,
                "archive_history": rotated
            })

    return recovered


def reconcile_chain_publication_locked(
    config, public_root, archive_root
):
    """Reconcile blockchain feeds before normal publication.

    Caller must already hold the shared enrollment lock.
    Does not acquire the lock or change registry records.
    """

    suspended = reconcile_suspended_chains_locked(
        config, public_root, archive_root
    )

    active = reconcile_active_chain_archives_locked(
        config, archive_root
    )

    return {
        "suspended": suspended,
        "active_archives": active
    }
