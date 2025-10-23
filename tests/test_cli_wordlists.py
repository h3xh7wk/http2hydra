"""Tests for CLI wordlist helper utilities."""

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from http2hydra.cli import _recommended_next_component


def test_recommended_component_for_root_path():
    recommended = Path("/usr/share/wordlists/rockyou.txt").parts

    assert _recommended_next_component(Path("/"), recommended) == "usr"
    assert _recommended_next_component(Path("/usr"), recommended) == "share"
    assert _recommended_next_component(Path("/usr/share"), recommended) == "wordlists"
    assert _recommended_next_component(Path("/usr/share/wordlists"), recommended) == "rockyou.txt"


def test_recommended_component_outside_prefix_returns_none():
    recommended = Path("/usr/share/wordlists/rockyou.txt").parts

    assert _recommended_next_component(Path("/opt"), recommended) is None
    assert _recommended_next_component(Path("/usr/share/wordlists/rockyou.txt"), recommended) is None
