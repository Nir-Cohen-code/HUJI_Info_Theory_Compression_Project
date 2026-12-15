"""Fresh-process decoder: encoded stdin -> decoded stdout, no source-file argument."""
import sys
from pathlib import Path

# -I excludes the script directory from sys.path; add only our codec code.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from methods import decode

sys.stdout.buffer.write(decode(sys.stdin.buffer.read()))
