#!/usr/bin/env python3
"""Backward-compatible entry point for the http2hydra CLI."""

from http2hydra.cli import main


if __name__ == "__main__":
    raise SystemExit(main())
