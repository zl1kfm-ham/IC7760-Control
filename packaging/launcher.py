# SPDX-License-Identifier: GPL-3.0-or-later
# IC7760 Control - Copyright (C) 2026 the IC7760 Control contributors
"""Entry script for the packaged program (PyInstaller needs a file, not `-m`)."""
import sys

from icomctl.app import main

sys.exit(main())
