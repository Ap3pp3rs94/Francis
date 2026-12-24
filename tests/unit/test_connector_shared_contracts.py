import importlib
from pathlib import Path
import pytest

@pytest.mark.parametrize("folder", ["data_stores", "saas"])
def test_existing_connector_imports(folder):
    root = Path(__file__).resolve().parents[2]
    for p in (root / "connectors" / folder).glob("*.py"):
        if not p.stem.startswith("_"):
            importlib.import_module(f"connectors.{folder}.{p.stem}")

def test_database_contracts():
    from connectors.data_stores import DataStoreIdentity, DataStoreValidationError
    from connectors.data_stores.postgres import PostgresQuery, postgres_table_resource_ref
    from connectors.data_stores.mysql import MySqlQuery, mysql_table_resource_ref
    from connectors.data_stores.graph_db import GraphQuery
    secret = "private-key-example"
    for query in (PostgresQuery("SELECT 1", uri="postgresql://alice:"+secret+"@localhost/db", meta={"token":secret}),
                  MySqlQuery("SELECT 1", uri="mysql://alice:"+secret+"@localhost/db", meta={"token":secret})):
        assert query.read_only
        assert secret not in str(query.redacted_dict())
    identity = DataStoreIdentity(database="private-db", credentials={"token":secret})
    for r in (postgres_table_resource_ref(schema="public",table="users",identity=identity),
              mysql_table_resource_ref(database="public",table="users",identity=identity)):
        assert secret not in repr(r) + str(r.redacted_dict())
    with pytest.raises(DataStoreValidationError):
        PostgresQuery("SELECT 1", max_rows=0)

def test_github_contract_no_network(monkeypatch):
    from connectors.saas.github import GithubConnector, GithubConfig
    from connectors.saas import SaasPermissionError, SaasNetworkError, SaasBackoffPolicy, compute_backoff_s
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    info = GithubConnector(GithubConfig()).info()
    assert info.provider_id == "github"
    assert not SaasPermissionError("denied").retryable
    assert SaasNetworkError("unavailable").retryable
    assert compute_backoff_s(SaasBackoffPolicy(), attempt=10) <= 2
