#!/usr/bin/env python3
"""OutsideTheBox production administrator."""

from pathlib import Path

import otb_admin_settings_dev as settings
from otb_admin_api_dev import create_app

PROJECT = Path(__file__).resolve().parent.parent
PRIVATE = PROJECT / "private/admin"

settings.ROOT = PRIVATE
settings.SETTINGS = PRIVATE / "admin-settings.json"
settings.LOCK = PRIVATE / "admin-settings.lock"

app = create_app(
    account_path=PRIVATE / "account.json",
    origin="https://localhost:18891",
    registration_dir=PROJECT / "private",
    engine_root=None,
    audit_path=PRIVATE / "admin-audit.jsonl",
    production_engine=True,
    ledger_root=None,
    dashboard_dir=PROJECT / "admin",
    settings_audit_path=PRIVATE / "admin-settings-audit.jsonl"
)

if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=8891,
        debug=False,
        use_reloader=False,
        ssl_context="adhoc"
    )
