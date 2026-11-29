"""Tests for the CEO layer. No network, no API key, no model required.

    python3 -m unittest discover -s ceo/tests -t . -v
"""
import os

# Keep the daemon's JSON event log out of the test output; it is asserted on
# directly where it matters.
os.environ.setdefault("CEO_QUIET", "1")
