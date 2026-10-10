"""Compatibility entry point for generic SA discovery and invocation.

Action behavior belongs to standalone programs under sa/actions/.
"""
from sa.dispatcher import contracts, execute, public_actions

__all__ = ('contracts', 'execute', 'public_actions')
