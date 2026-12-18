from sqlalchemy.exc import OperationalError

from app.db.session import get_db
from app.main import app


def test_root_returns_application_information(client) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "app_name": "Pramaan",
        "version": "0.1.0",
        "environment": "development",
        "status": "ok",
    }


def test_health_endpoint_returns_ok(client) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app_name": "Pramaan",
        "version": "0.1.0",
    }


def test_database_health_executes_query(database_client) -> None:
    response = database_client.get("/api/v1/health/db")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_database_health_reports_unavailable(client) -> None:
    def unavailable_db():
        class UnavailableSession:
            def execute(self, statement):
                assert str(statement) == "SELECT 1"
                raise OperationalError(
                    "SELECT 1",
                    {},
                    OSError("database unavailable"),
                )

        yield UnavailableSession()

    app.dependency_overrides[get_db] = unavailable_db
    response = client.get("/api/v1/health/db")

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}


def test_swagger_and_redoc_are_available(client) -> None:
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
