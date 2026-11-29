#!/usr/bin/env python3
"""Run the test suite with every outbound connection blocked.

This is the machine-checkable version of the claim "no network, no model":

    python3 ceo/scripts/verify-offline.py

It patches `socket.socket.connect`, `connect_ex` and `create_connection` to
raise, then runs the whole suite in-process. If any test (or the code it
exercises) reaches for Ollama, DeepSeek, GitHub or DNS, the run fails loudly.

Why patch `connect` rather than replace `socket.socket` with a function: `ssl`
subclasses the socket type at import time, so a blunt replacement breaks
`http.client` and produces import errors that look like network use but are not.

What this proves:  the orchestrator works with nothing plugged in.
What it cannot:    that a model gives good answers, that Ollama is installed and
                   fast enough, that a live cloud key works, or that the deployed
                   site really 404s its source paths. Those need `ceo doctor`,
                   `ceo security --online` and a real run.
"""
import os
import socket
import sys
import unittest


class NetworkUsed(RuntimeError):
    pass


def _blocked(self, *args, **kwargs):
    raise NetworkUsed(f"outbound connection attempted: {args[:1]}")


def main() -> int:
    socket.socket.connect = _blocked
    socket.socket.connect_ex = _blocked
    socket.create_connection = lambda *a, **k: _blocked(None, *a)

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    os.chdir(root)
    sys.path.insert(0, root)

    suite = unittest.defaultTestLoader.discover(os.path.join(root, "ceo", "tests"),
                                                top_level_dir=root)
    result = unittest.TextTestRunner(verbosity=0).run(suite)
    print(f"\nnetwork blocked: {result.testsRun} tests, "
          f"{len(result.failures)} failures, {len(result.errors)} errors")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
