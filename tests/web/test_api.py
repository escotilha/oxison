"""API behavior: CSRF token guard, artifact confinement, run launch/collision.

Uses FastAPI's TestClient (httpx) against an app built with a known token. No
real subprocess is spawned except the cancel/launch flow, which uses a harmless
command via monkeypatching the launcher.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from oxison.web.app import create_app
from oxison.web.security import TOKEN_HEADER

TOKEN = "known-test-token"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # Run the app with cwd inside tmp so the artifact allow-list is scoped there.
    monkeypatch.chdir(tmp_path)
    app = create_app(token=TOKEN)
    return TestClient(app)


def _auth() -> dict[str, str]:
    return {TOKEN_HEADER: TOKEN}


# --- CSRF token guard -------------------------------------------------------

def test_mutation_without_token_is_403(client: TestClient) -> None:
    r = client.post("/api/runs/run", json={"target": "/tmp/repo"})
    assert r.status_code == 403


def test_mutation_with_wrong_token_is_403(client: TestClient) -> None:
    r = client.post(
        "/api/runs/run", json={"target": "/tmp/repo"}, headers={TOKEN_HEADER: "nope"}
    )
    assert r.status_code == 403


def test_read_endpoints_need_no_token(client: TestClient) -> None:
    assert client.get("/api/runs").status_code == 200
    assert client.get("/api/config").status_code == 200


# --- artifact confinement ---------------------------------------------------

def test_artifacts_outside_allowed_root_400(client: TestClient) -> None:
    r = client.get("/api/artifacts", params={"dir": "/etc"})
    assert r.status_code == 400


def test_artifacts_traversal_rejected(client: TestClient, tmp_path: Path) -> None:
    # cwd is tmp_path (the allowed root). Make an output dir under it with a file.
    out = tmp_path / "oxison-output"
    out.mkdir()
    (out / "PRODUCT.md").write_text("# hi", encoding="utf-8")
    # Listing the allowed dir works.
    r = client.get("/api/artifacts", params={"dir": str(out)})
    assert r.status_code == 200
    names = [a["name"] for a in r.json()["artifacts"]]
    assert "PRODUCT.md" in names
    # A traversal filename escaping the dir is rejected.
    r = client.get(
        "/api/artifacts/read", params={"dir": str(out), "name": "../secret.txt"}
    )
    assert r.status_code == 400


def test_artifact_read_returns_content(client: TestClient, tmp_path: Path) -> None:
    out = tmp_path / "oxison-output"
    out.mkdir()
    (out / "roadmap.json").write_text(json.dumps({"tasks": []}), encoding="utf-8")
    r = client.get(
        "/api/artifacts/read", params={"dir": str(out), "name": "roadmap.json"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["type"] == "json"
    assert "tasks" in body["content"]


# --- run launch + collision -------------------------------------------------

def test_run_launch_and_output_dir_collision(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stub the launcher so no real oxison subprocess is spawned.
    launched: list[tuple[str, list[str]]] = []

    def fake_launch(self: object, run_id: str, args: list[str]) -> None:
        launched.append((run_id, args))

    monkeypatch.setattr("oxison.web.launcher.Launcher.launch", fake_launch)

    out = tmp_path / "out1"
    body = {"target": str(tmp_path), "output_dir": str(out)}
    r1 = client.post("/api/runs/run", json=body, headers=_auth())
    assert r1.status_code == 200
    rec = r1.json()["run"]
    assert rec["kind"] == "run"
    assert rec["status"] in ("starting", "running")
    # The launched argv carries the verified flags (target + --output-dir).
    assert launched and launched[0][1][0] == "run"
    assert str(out) in launched[0][1]

    # A second launch to the same output_dir collides (registry guard). The
    # stubbed launcher never advances status past 'starting', so the first run
    # is still "active".
    r2 = client.post("/api/runs/run", json=body, headers=_auth())
    assert r2.status_code == 409


def test_ideate_requires_input(client: TestClient) -> None:
    r = client.post("/api/runs/ideate", json={}, headers=_auth())
    assert r.status_code == 422


def test_get_run_includes_manifest_when_present(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "oxison.web.launcher.Launcher.launch", lambda self, rid, args: None
    )
    out = tmp_path / "out2"
    out.mkdir()
    # Write a manifest the way the pipeline would.
    (out / ".oxison-run.json").write_text(
        json.dumps(
            {
                "run_id": "x",
                "target": str(tmp_path),
                "started_at": "t",
                "steps": {"map": {"status": "done", "cost_usd": 0.0, "artifact": "m", "error": None}},
            }
        ),
        encoding="utf-8",
    )
    r = client.post(
        "/api/runs/run",
        json={"target": str(tmp_path), "output_dir": str(out)},
        headers=_auth(),
    )
    run_id = r.json()["run"]["run_id"]
    g = client.get(f"/api/runs/{run_id}")
    assert g.status_code == 200
    manifest = g.json()["manifest"]
    assert manifest is not None
    assert manifest["steps"]["map"]["status"] == "done"
    # Unrecorded steps are normalized to pending so the UI table is stable.
    assert manifest["steps"]["branch"]["status"] == "pending"
