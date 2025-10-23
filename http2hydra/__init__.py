"""HTTP request to Hydra command conversion utilities."""

from ._meta import APP_AUTHOR, APP_NAME, __version__
from .cli import main

__all__ = ["main", "__version__", "APP_NAME", "APP_AUTHOR"]
