"""连接器独立单测 conftest：把连接器根目录加进 sys.path，使仓库根运行时可 import connector。

与平台 tests/conftest.py 完全隔离（连接器不 import src）。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
