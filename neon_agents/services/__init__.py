"""Neon Legacies agent services (A2A workers).

Each module is a standalone FastAPI app with two wire primitives:

    GET  /.well-known/agent-card.json   discovery
    POST /a2a/task                      JSON-RPC 2.0 -> TaskResult

The CEO (orchestration/neon_ceo.py) discovers workers by card and never imports
their internals.
"""
