"""Errors shared by the telemetry commands."""

from __future__ import annotations


class EmptyInputError(RuntimeError):
    """A stage ran with nothing to read.

    Raised instead of continuing on empty input. Continuing made an empty run look
    byte-for-byte like a healthy one from the outside — the pipeline could not
    distinguish "no input" from "fine" and stayed broken for eleven days
    (ramseywise/librarian#60). Local mirror of core/cron.py's class of the same name.
    """
