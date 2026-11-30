"""Load the platform Word service from a skill subprocess."""

import os
from pathlib import Path
import sys


def load_word_service():
    project_root = os.environ.get("PROJECT_ROOT") or str(Path(__file__).resolve().parents[4])
    if project_root not in sys.path:
        sys.path.insert(0, project_root)
    from src.services import word

    return word
