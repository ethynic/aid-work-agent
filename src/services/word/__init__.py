"""Deterministic Word document operations for callers with local files."""

from .layout import inspect_layout
from .layout_fill import fill_layout

__all__ = ["inspect_layout", "fill_layout"]
