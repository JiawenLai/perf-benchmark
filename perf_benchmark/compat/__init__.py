"""Explicit legacy import facades.

New code should import from the canonical ``cli``, ``application``,
``datasets`` and ``results`` packages directly.  This namespace keeps the
small transition shims together without polluting the package root.
"""
