"""Shared fixtures for integration tests."""

import pytest


@pytest.fixture
def workspace_headers(tmp_path, monkeypatch):
    """Give each caller read access to their own org's workspace without changing roles."""
    from pramanyx.metastore import store as catalog
    from pramanyx.org.context import using_org
    from pramanyx.workspace import store as spaces

    monkeypatch.setattr(catalog, "_DB_PATH", tmp_path / "catalog.db")
    monkeypatch.setattr(spaces, "_DB_PATH", tmp_path / "workspaces.db")

    def headers(org, user="amit"):
        with using_org(org):
            spaces.ensure_default_workspace()
            workspace = next(w for w in spaces.list_workspaces() if w.is_default)
            catalog.add_grant(f"user:{user}", f"workspace:{workspace.id}", "catalog_read", source="explicit")
        return {"X-Pramanyx-Org": org, "X-Pramanyx-User": user, "X-Pramanyx-Workspace": workspace.id}

    return headers
