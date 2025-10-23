"""Utilities for discovering common wordlist locations."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable, List, Sequence

DEFAULT_SEARCH_ROOTS: Sequence[Path] = (Path("/usr/share/wordlists"),)


def discover_wordlists(
    search_roots: Iterable[Path] = DEFAULT_SEARCH_ROOTS,
    limit: int = 200,
) -> List[Path]:
    """Return candidate wordlist files from the filesystem.

    The search deliberately caps the number of results so the interactive menu
    remains usable even on hosts with very large wordlist directories.
    """

    found: List[Path] = []
    for root in search_roots:
        if not root.exists():
            continue
        if root.is_file():
            found.append(root)
            continue
        try:
            for path in root.rglob("*"):
                if path.is_file():
                    found.append(path)
                    if len(found) >= limit:
                        return sorted(found)
        except PermissionError:
            continue
    return sorted(found)


def pick_preferred_wordlist(wordlists: Sequence[Path]) -> Path | None:
    """Choose a preferred wordlist, favouring ``rockyou.txt`` when available."""

    preferences = ("rockyou.txt", "rockyou.txt.gz")
    for preferred in preferences:
        for candidate in wordlists:
            if candidate.name.lower() == preferred:
                return candidate
    return wordlists[0] if wordlists else None


__all__ = ["discover_wordlists", "pick_preferred_wordlist", "DEFAULT_SEARCH_ROOTS"]
