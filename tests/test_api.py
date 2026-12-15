from __future__ import annotations

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from service_copilot.server import create_app  # noqa: E402


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def test_health_and_meta(client) -> None:
    assert client.get("/api/health").json()["status"] == "ok"
    meta = client.get("/api/meta").json()
    assert meta["business_date"] == "2026-12-14"
    assert meta["counts"]["devices"] == 6
    assert meta["counts"]["kb_chunks"] > 0


def test_chat_endpoint_answers_with_citation(client) -> None:
    response = client.post("/api/chat", json={"message": "KR-1024 报 E-204 错误怎么处理？"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "completed"
    assert data["intent"] == "rag"
    assert data["citation_status"] == "verified"
    assert "E-204" in data["answer"]


def test_approval_endpoint_executes_after_approval(client) -> None:
    first = client.post("/api/chat", json={"message": "给 KR-1024 订一块主控板"}).json()
    assert first["status"] == "pending_approval"
    approval_id = first["approval"]["approval_id"]

    second = client.post(
        f"/api/approvals/{approval_id}",
        json={"decision": "approve"},
    )
    assert second.status_code == 200
    assert second.json()["status"] == "completed"
    assert "P-MAIN-03" in second.json()["answer"]


def test_evals_endpoint_returns_report(client) -> None:
    response = client.get("/api/evals")
    assert response.status_code == 200
    assert response.json()["total_cases"] == 18
