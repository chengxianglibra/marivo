"""Project-level datasource authoring and management API."""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from marivo.datasource._public import ClickHouseSpec as ClickHouseSpec
    from marivo.datasource._public import CredentialRequest as CredentialRequest
    from marivo.datasource._public import CredentialResolver as CredentialResolver
    from marivo.datasource._public import DatasourceCatalog as DatasourceCatalog
    from marivo.datasource._public import DatasourceCredentialError as DatasourceCredentialError
    from marivo.datasource._public import (
        DatasourceCredentialScopeError as DatasourceCredentialScopeError,
    )
    from marivo.datasource._public import DatasourceDescription as DatasourceDescription
    from marivo.datasource._public import DatasourceList as DatasourceList
    from marivo.datasource._public import DatasourceSpec as DatasourceSpec
    from marivo.datasource._public import DatasourceSummary as DatasourceSummary
    from marivo.datasource._public import DatasourceTestResult as DatasourceTestResult
    from marivo.datasource._public import DiscoveryEvidence as DiscoveryEvidence
    from marivo.datasource._public import DuckDBSpec as DuckDBSpec
    from marivo.datasource._public import EnvRef as EnvRef
    from marivo.datasource._public import HttpBearerSecret as HttpBearerSecret
    from marivo.datasource._public import HttpHeadersSecret as HttpHeadersSecret
    from marivo.datasource._public import MySQLSpec as MySQLSpec
    from marivo.datasource._public import PartitionInspection as PartitionInspection
    from marivo.datasource._public import PostgresSpec as PostgresSpec
    from marivo.datasource._public import S3Secret as S3Secret
    from marivo.datasource._public import SecretValue as SecretValue
    from marivo.datasource._public import SourceInspection as SourceInspection
    from marivo.datasource._public import TableSource as TableSource
    from marivo.datasource._public import TrinoSpec as TrinoSpec
    from marivo.datasource._public import clickhouse as clickhouse
    from marivo.datasource._public import credential_scope as credential_scope
    from marivo.datasource._public import csv as csv
    from marivo.datasource._public import duckdb as duckdb
    from marivo.datasource._public import env as env
    from marivo.datasource._public import http_bearer_secret as http_bearer_secret
    from marivo.datasource._public import http_headers_secret as http_headers_secret
    from marivo.datasource._public import inspect as inspect
    from marivo.datasource._public import json as json
    from marivo.datasource._public import load as load
    from marivo.datasource._public import mysql as mysql
    from marivo.datasource._public import parquet as parquet
    from marivo.datasource._public import partition as partition
    from marivo.datasource._public import postgres as postgres
    from marivo.datasource._public import raw_sql as raw_sql
    from marivo.datasource._public import register as register
    from marivo.datasource._public import remove as remove
    from marivo.datasource._public import s3_secret as s3_secret
    from marivo.datasource._public import source_param as source_param
    from marivo.datasource._public import table as table
    from marivo.datasource._public import time_range as time_range
    from marivo.datasource._public import trino as trino
    from marivo.datasource._public import unpruned as unpruned

__all__ = [
    "ClickHouseSpec",
    "CredentialRequest",
    "CredentialResolver",
    "DatasourceCatalog",
    "DatasourceCredentialError",
    "DatasourceCredentialScopeError",
    "DatasourceDescription",
    "DatasourceList",
    "DatasourceSpec",
    "DatasourceSummary",
    "DatasourceTestResult",
    "DiscoveryEvidence",
    "DuckDBSpec",
    "EnvRef",
    "HttpBearerSecret",
    "HttpHeadersSecret",
    "MySQLSpec",
    "PartitionInspection",
    "PostgresSpec",
    "S3Secret",
    "SecretValue",
    "SourceInspection",
    "TableSource",
    "TrinoSpec",
    "clickhouse",
    "credential_scope",
    "csv",
    "duckdb",
    "env",
    "http_bearer_secret",
    "http_headers_secret",
    "inspect",
    "json",
    "load",
    "mysql",
    "parquet",
    "partition",
    "postgres",
    "raw_sql",
    "register",
    "remove",
    "s3_secret",
    "source_param",
    "table",
    "time_range",
    "trino",
    "unpruned",
]


if not TYPE_CHECKING:

    def __getattr__(name: str) -> object:
        """Resolve one deferred datasource export on first access."""
        if name not in __all__:
            raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
        return getattr(_initialize_public(), name)


def _initialize_public() -> ModuleType:
    """Load the datasource facade only when a deferred export is requested."""
    return import_module("marivo.datasource._public")


def __dir__() -> list[str]:
    """Expose the deliberate datasource public surface without loading it."""
    return sorted(__all__)
