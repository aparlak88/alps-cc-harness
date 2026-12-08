#!/usr/bin/env python3
"""Shared deterministic core library for Alps CC Harness hooks, CLI tools, and daemon.

This module serves as the single source of truth for command parsing, package
verification, Markdown glossary and walkthrough validation, Git code-tree
hashing, stamp freshness checks, environment diagnostics, and iOS crash
parsing across both the persistent ``harness-daemon`` sidecar and cold
fallback hook scripts.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import ast
import contextlib
import fcntl
import fnmatch
import functools
import glob
import http.client
import json
import math
import os
import plistlib
import posixpath
import re
import shlex
import shutil
import socket
import stat
import subprocess
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

PLUGIN_ROOT = Path(__file__).resolve().parents[2]


def _load_parts() -> None:
    """Execute ordered ``harness_core_parts/NN_*.py`` files into this module's namespace.

    Every part shares one globals dict so cross-part calls resolve at call time and
    ``harness_core.<name> = patched`` overrides stay effective for all callers.
    """
    parts_dir = Path(__file__).resolve().parent / "harness_core_parts"
    for part in sorted(parts_dir.glob("[0-9][0-9]_*.py")):
        exec(compile(part.read_text(encoding="utf-8"), str(part), "exec", dont_inherit=True), globals())


_load_parts()


if __name__ == "__main__":
    sys.exit(main())
