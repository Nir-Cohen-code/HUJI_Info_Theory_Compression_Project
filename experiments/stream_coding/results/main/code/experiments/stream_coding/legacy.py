"""Reuse the unchanged, previously verified matcher and Huffman primitives."""
import sys
from pathlib import Path

OLD = Path(__file__).resolve().parents[1] / "homegrown"
if str(OLD) not in sys.path:
    sys.path.append(str(OLD))
import codec as old_codec
import configs as old_configs
import entropy as huffman
import lz77 as matcher

SELECTED = old_configs.Config(lazy=True)

