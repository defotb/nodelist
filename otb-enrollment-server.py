#!/usr/bin/env python3
"""OTB production collector enrollment service."""

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SERVER = ROOT / "server"

# Load the maintained server modules rather than older
# project-root development copies.
sys.path.insert(0, str(SERVER))

runpy.run_path(
    str(SERVER / "otb-enrollment-dev.py"),
    run_name="__main__"
)
