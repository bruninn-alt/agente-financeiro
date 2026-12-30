from fastapi.testclient import TestClient

from app.main import app


def test_home_returns_online():
    with TestClient(app) as client:
        response = client.get("/")
    assert response.status_code == 200
    assert response.json()["status"] == "online"


def test_health_returns_healthy():
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_database_health_reports_sqlite_connected():
    with TestClient(app) as client:
        response = client.get("/health/database")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "connected"
    assert body["engine"] == "sqlite"
