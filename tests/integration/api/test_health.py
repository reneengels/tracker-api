"""
File: test_health.py
Project: tracker-api
Created: Sunday, 12th July 2026
Author: Rene Engels

Copyright (c) 2025 Factory. All rights reserved.
"""

from fastapi.testclient import TestClient
import pytest


@pytest.mark.integration
def test_health_endpoint(client_with_fake_db: TestClient) -> None:
    """
    Test health check endpoint.

    Args:
        client_with_fake_db: TestClient fixture with DB dependency faked.
    """
    response = client_with_fake_db.get("/health")
    assert response.status_code == 200

    data = response.json()
    assert data["success"] is True
    assert data["message"] == "Service is healthy"
    assert data["data"]["status"] == "ok"
    assert data["data"]["database"] == "ok"


@pytest.mark.integration
def test_health_returns_json(client_with_fake_db: TestClient) -> None:
    """
    Verify health check returns JSON.

    Args:
        client_with_fake_db: TestClient fixture with DB dependency faked.
    """
    response = client_with_fake_db.get("/health")
    assert response.headers["content-type"] == "application/json"
