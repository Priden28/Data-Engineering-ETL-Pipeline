"""
config.py — Load pipeline configuration from YAML + environment overrides.

Priority (highest wins): environment variable → YAML value → hardcoded default.

ENV vars recognised:
  DB_HOST, DB_PORT, DB_NAME, DB_USER, DB_PASSWORD, DB_SCHEMA
  FILE_CUSTOMERS, FILE_ORDERS, FILE_ORDER_ITEMS
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------

@dataclass
class DatabaseConfig:
    host:     str = "localhost"
    port:     int = 5432
    dbname:   str = "pipeline_db"
    user:     str = "postgres"
    password: str = "postgres"
    schema:   str = "public"

    @property
    def conninfo(self) -> str:
        """psycopg v3 conninfo string."""
        return (
            f"host={self.host} port={self.port} dbname={self.dbname} "
            f"user={self.user} password={self.password}"
        )


@dataclass
class FilesConfig:
    customers:   Path = Path("data/customers.csv")
    orders:      Path = Path("data/orders.jsonl")
    order_items: Path = Path("data/order_items.csv")


@dataclass
class PipelineConfig:
    unknown_customer_strategy: str = "quarantine"
    invalid_status_strategy:   str = "quarantine"
    nonpositive_items_strategy: str = "quarantine"
    log_level: str = "INFO"
    log_file:  str = "logs/pipeline.log"


@dataclass
class Config:
    database: DatabaseConfig = field(default_factory=DatabaseConfig)
    files:    FilesConfig    = field(default_factory=FilesConfig)
    pipeline: PipelineConfig = field(default_factory=PipelineConfig)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ENV_RE = re.compile(r"\$\{(\w+)(?::([^}]*))?\}")   # ${VAR:default}


def _resolve(value: Any) -> Any:
    """Expand ${VAR:default} placeholders in string values."""
    if not isinstance(value, str):
        return value
    def _sub(m: re.Match) -> str:
        var, default = m.group(1), m.group(2) or ""
        return os.environ.get(var, default)
    return _ENV_RE.sub(_sub, value)


def _env(key: str, fallback: Any = None) -> Any:
    return os.environ.get(key, fallback)


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

def load(config_path: str | Path = "config.yaml") -> Config:
    """Load config from *config_path*, then apply environment overrides."""
    raw: dict = {}
    path = Path(config_path)
    if path.exists():
        with path.open() as fh:
            raw = yaml.safe_load(fh) or {}

    def _get(*keys: str, default: Any = None) -> Any:
        node = raw
        for k in keys:
            if not isinstance(node, dict):
                return default
            node = node.get(k, default)
        return _resolve(node) if node is not None else default

    db = DatabaseConfig(
        host=     _env("DB_HOST",     _get("database", "host",     default="localhost")),
        port=     int(_env("DB_PORT", _get("database", "port",     default=5432))),
        dbname=   _env("DB_NAME",     _get("database", "dbname",   default="pipeline_db")),
        user=     _env("DB_USER",     _get("database", "user",     default="postgres")),
        password= _env("DB_PASSWORD", _get("database", "password", default="postgres")),
        schema=   _env("DB_SCHEMA",   _get("database", "schema",   default="public")),
    )

    files = FilesConfig(
        customers=   Path(_env("FILE_CUSTOMERS",   _get("files", "customers",   default="data/customers.csv"))),
        orders=      Path(_env("FILE_ORDERS",       _get("files", "orders",      default="data/orders.jsonl"))),
        order_items= Path(_env("FILE_ORDER_ITEMS",  _get("files", "order_items", default="data/order_items.csv"))),
    )

    pl = PipelineConfig(
        unknown_customer_strategy=  _get("pipeline", "unknown_customer_strategy",   default="quarantine"),
        invalid_status_strategy=    _get("pipeline", "invalid_status_strategy",     default="quarantine"),
        nonpositive_items_strategy= _get("pipeline", "nonpositive_items_strategy",  default="quarantine"),
        log_level= _get("pipeline", "log_level", default="INFO"),
        log_file=  _get("pipeline", "log_file",  default="logs/pipeline.log"),
    )

    return Config(database=db, files=files, pipeline=pl)
