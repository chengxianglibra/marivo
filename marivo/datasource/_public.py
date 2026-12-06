"""Eager datasource public exports, loaded on first public attribute access."""

from marivo.datasource.credentials import CredentialRequest as CredentialRequest
from marivo.datasource.credentials import CredentialResolver as CredentialResolver
from marivo.datasource.credentials import SecretValue as SecretValue
from marivo.datasource.credentials import credential_scope as credential_scope
from marivo.datasource.credentials.inputs import EnvRef as EnvRef
from marivo.datasource.credentials.inputs import HttpBearerSecret as HttpBearerSecret
from marivo.datasource.credentials.inputs import HttpHeadersSecret as HttpHeadersSecret
from marivo.datasource.credentials.inputs import S3Secret as S3Secret
from marivo.datasource.credentials.inputs import env as env
from marivo.datasource.credentials.inputs import http_bearer_secret as http_bearer_secret
from marivo.datasource.credentials.inputs import http_headers_secret as http_headers_secret
from marivo.datasource.credentials.inputs import s3_secret as s3_secret
from marivo.datasource.errors import DatasourceCredentialError as DatasourceCredentialError
from marivo.datasource.errors import (
    DatasourceCredentialScopeError as DatasourceCredentialScopeError,
)
from marivo.datasource.inspection.catalog import DatasourceCatalog as DatasourceCatalog
from marivo.datasource.inspection.catalog import load as load
from marivo.datasource.inspection.details import PartitionInspection as PartitionInspection
from marivo.datasource.inspection.inspection import inspect as inspect
from marivo.datasource.inspection.manage import DatasourceDescription as DatasourceDescription
from marivo.datasource.inspection.manage import DatasourceList as DatasourceList
from marivo.datasource.inspection.manage import DatasourceSummary as DatasourceSummary
from marivo.datasource.inspection.manage import DatasourceTestResult as DatasourceTestResult
from marivo.datasource.inspection.manage import register as register
from marivo.datasource.inspection.manage import remove as remove
from marivo.datasource.inspection.raw_sql import raw_sql as raw_sql
from marivo.datasource.inspection.source import SourceInspection as SourceInspection
from marivo.datasource.source import TableSource as TableSource
from marivo.datasource.source import csv as csv
from marivo.datasource.source import json as json
from marivo.datasource.source import parquet as parquet
from marivo.datasource.source import partition as partition
from marivo.datasource.source import source_param as source_param
from marivo.datasource.source import table as table
from marivo.datasource.source import time_range as time_range
from marivo.datasource.source import unpruned as unpruned
from marivo.datasource.store.authoring import ClickHouseSpec as ClickHouseSpec
from marivo.datasource.store.authoring import DatasourceSpec as DatasourceSpec
from marivo.datasource.store.authoring import DuckDBSpec as DuckDBSpec
from marivo.datasource.store.authoring import MySQLSpec as MySQLSpec
from marivo.datasource.store.authoring import PostgresSpec as PostgresSpec
from marivo.datasource.store.authoring import TrinoSpec as TrinoSpec
from marivo.datasource.store.builders import clickhouse as clickhouse
from marivo.datasource.store.builders import duckdb as duckdb
from marivo.datasource.store.builders import mysql as mysql
from marivo.datasource.store.builders import postgres as postgres
from marivo.datasource.store.builders import trino as trino
from marivo.datasource.store.evidence import DiscoveryEvidence as DiscoveryEvidence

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
