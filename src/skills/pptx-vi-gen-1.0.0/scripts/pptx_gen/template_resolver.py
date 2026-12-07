"""Template resolution: uploaded > user-level config default > no template.

Hard rule: pptx_gen has NO built-in fixed template. When neither the caller
nor the user-level config supplies one, generation proceeds template-free:
visual identity comes entirely from ``content["theme"] / ["master"] /
["colors"]`` (see native._palette).

Config file (user scope):
    ~/.workbuddy/skills/pptx_gen/config.json
    {"default_template": "/absolute/or/relative/path/to/template.pptx"}

An empty / missing / invalid ``default_template`` means "no template".
"""
from __future__ import annotations

import json
import os
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.path.expanduser("~/.workbuddy/skills/pptx_gen/config.json"))


def read_config() -> dict:
    """Read the user-level config; never raise on missing or broken JSON."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def default_template_path() -> str | None:
    """Return the configured default template path, or None if unusable."""
    value = read_config().get("default_template")
    if not isinstance(value, str) or not value.strip():
        return None
    path = os.path.expandvars(os.path.expanduser(value.strip()))
    if not os.path.isabs(path):
        path = str(SKILL_DIR / path)
    return path if os.path.isfile(path) else None


def resolve_template(template_path=None) -> tuple[str | None, str]:
    """Resolve (path, source) for a template argument.

    Returns:
        (path, "uploaded")  -- explicit argument from the caller
        (path, "config")    -- user-level config default_template
        (None, "none")      -- no template at all (content drives visuals)
    """
    if template_path:
        path = os.path.expandvars(os.path.expanduser(str(template_path)))
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            raise FileNotFoundError(f"Template not found: {path}")
        return path, "uploaded"
    configured = default_template_path()
    if configured:
        return configured, "config"
    return None, "none"
