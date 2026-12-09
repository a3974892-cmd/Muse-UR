"""pytest 配置：保证项目根目录在 sys.path 里。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
