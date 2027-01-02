"""The running version. Release Please updates version.txt in each release PR."""
from pathlib import Path

try:
    VERSION = (Path(__file__).resolve().parent.parent / 'version.txt').read_text().strip()
except OSError:
    VERSION = 'unknown'
