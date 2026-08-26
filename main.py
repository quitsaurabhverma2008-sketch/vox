#!/usr/bin/env python3
"""VOX entry shim — real logic lives in vox_cli.py.

    python main.py            # = vox serve
    python main.py --setup    # guided wizard
    python main.py --tui      # terminal dashboard
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from vox_cli import cli_entry
    cli_entry(sys.argv[1:])
except KeyboardInterrupt:
    print("\nVOX signing off.")
    os._exit(0)
