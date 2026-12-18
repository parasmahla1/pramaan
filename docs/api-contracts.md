# API contracts

The backend exposes `GET /` for application information, `GET /api/v1/health` for liveness, and `GET /api/v1/health/db` for database connectivity. The database probe returns HTTP 503 when its query fails. Swagger UI is available at `/docs` and ReDoc at `/redoc`.

Stage 3 domain schemas are internal data contracts. See [Data contracts](data-contracts.md).
