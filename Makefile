PYTHON ?= python3
BACKEND_PYTHON := backend/.venv/bin/python

.PHONY: setup backend frontend db-up db-down clean

setup:
	$(PYTHON) -m venv backend/.venv
	$(BACKEND_PYTHON) -m pip install --upgrade pip
	$(BACKEND_PYTHON) -m pip install -r backend/requirements.txt
	cd frontend && npm install

backend:
	cd backend && .venv/bin/python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

frontend:
	cd frontend && npm run dev

db-up:
	docker compose up -d db

db-down:
	docker compose down

clean:
	rm -rf backend/.venv frontend/node_modules frontend/dist
