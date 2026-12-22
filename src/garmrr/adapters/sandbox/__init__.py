"""Isolated machines for untrusted code. Services decide how to use them, these modules only operate them."""

from contextvars import ContextVar

# The sandbox that the running review may read from and run code in.
current = ContextVar("sandbox", default=None)
