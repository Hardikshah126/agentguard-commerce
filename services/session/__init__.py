"""Minimal session/auth service. See service.py.

Deliberately not a full auth system, per docs/security.md section 2 and
AD-09: guest sessions only (no passwords, no OAuth, no email verification).
This exists specifically because Day 4's cart introduces the first resource
that needs real ownership -- see docs/architecture-decisions.md AD-09 and
services/agent/orchestrator.py's prior deferral note, which this module
resolves.
"""
