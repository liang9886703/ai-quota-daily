"""Exercise the standalone entry points without installing any packages."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('collector', 'client', 'server', 'web', 'ios')]
