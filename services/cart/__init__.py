"""Deterministic cart logic. See service.py.

No LLM anywhere in this module -- prices, totals, stock, and ownership are
all resolved from the database, server-side, exactly like
services/catalog/search.py. services/agent/tools.py's cart tools are thin
wrappers around these same functions; nothing about "AI-initiated" changes
what gets validated here.
"""
