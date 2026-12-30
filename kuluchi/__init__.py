"""Kuluchi: a personal voice assistant for this PC."""

import os
import sys

__version__ = "1.0.0"

# A fresh Windows doesn't include Microsoft's C++ runtime, which the speech
# models need. Setup installs a copy inside Kuluchi's own environment; this tells
# Windows to look there. It has to happen before any speech library is loaded.
_runtime = os.path.join(sys.prefix, "Scripts")
if os.path.exists(os.path.join(_runtime, "msvcp140.dll")):
    os.add_dll_directory(_runtime)
