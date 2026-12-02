"""Support the suite's flat fixture imports during top-level unittest discovery."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
