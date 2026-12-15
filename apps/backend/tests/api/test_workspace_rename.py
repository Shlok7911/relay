"""Workspace display names can change without changing the workspace id."""


def test_rename_preserves_the_workspace_id_and_isolates_the_other_workspace(client):
    owner = client.post("/api/v1/workspaces", json={"name": "Nexora"})
    other = client.post("/api/v1/workspaces", json={"name": "Elsewhere"})
    assert owner.status_code == 201, owner.text
    assert other.status_code == 201, other.text
    owner_body = owner.json()
    other_body = other.json()
    headers = {"X-Workspace-Id": owner_body["id"]}

    renamed = client.patch(
        f"/api/v1/workspaces/{owner_body['id']}",
        headers=headers,
        json={"name": "Northstar Systems Group"},
    )
    assert renamed.status_code == 200, renamed.text
    body = renamed.json()
    assert body["id"] == owner_body["id"]
    assert body["name"] == "Northstar Systems Group"
    assert body["slug"] == "northstar-systems-group"
    assert body["id"] != other_body["id"]

    loaded = client.get(f"/api/v1/workspaces/{owner_body['id']}", headers=headers)
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["name"] == "Northstar Systems Group"
    assert loaded.json()["id"] == owner_body["id"]

    other_loaded = client.get(
        f"/api/v1/workspaces/{other_body['id']}",
        headers={"X-Workspace-Id": other_body["id"]},
    )
    assert other_loaded.json()["name"] == "Elsewhere"
    assert other_loaded.json()["slug"] == other_body["slug"]


def test_rename_rejects_a_different_workspace_id(client):
    owner = client.post("/api/v1/workspaces", json={"name": "Owner"})
    other = client.post("/api/v1/workspaces", json={"name": "Other"})
    owner_id = owner.json()["id"]
    other_id = other.json()["id"]
    rejected = client.patch(
        f"/api/v1/workspaces/{other_id}",
        headers={"X-Workspace-Id": owner_id},
        json={"name": "Northstar Systems Group"},
    )
    assert rejected.status_code == 404
    loaded = client.get(f"/api/v1/workspaces/{other_id}", headers={"X-Workspace-Id": other_id})
    assert loaded.json()["name"] == "Other"
