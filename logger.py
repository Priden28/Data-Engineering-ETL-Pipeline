"""
logger.py — Centralised logging setup for the pipeline.

Outputs to both console (stdout) and a rotating file under logs/.
"""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path


def get_logger(name: str, log_file: str = "logs/pipeline.log", level: str = "INFO") -> logging.Logger:
    """
    Return a named logger writing to stdout *and* a rotating file.

    Parameters
    ----------
    name:     Logger name (use __name__ in callers).
    log_file: Path to the log file; parent directories are created if needed.
    level:    Logging level string ("DEBUG", "INFO", "WARNING", "ERROR").
    """
    logger = logging.getLogger(name)

    if logger.handlers:
        # Already configured (e.g. called twice in tests); return as-is.
        return logger

    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logger.setLevel(numeric_level)

    fmt = logging.Formatter(
        fmt="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Console handler
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(numeric_level)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    # Rotating file handler (5 MB × 3 backups)
    log_path = Path(log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fh.setLevel(numeric_level)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    return logger
