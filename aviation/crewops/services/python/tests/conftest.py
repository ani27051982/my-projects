# Author: Animesh Kumar Dubey
"""The tests of one service call it without tokens. Token checks are on by default; tests/common/test_auth.py runs
the apps that way."""

import os

os.environ.setdefault("AUTH_ENABLED", "false")
