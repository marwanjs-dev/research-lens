.DEFAULT_GOAL := help

.PHONY: help dev up down logs urls frontend-setup frontend-dev frontend-test frontend-build frontend-lint frontend-e2e backend-setup test-db backend-test backend-lint backend-lock frontend-lock test-live test check smoke

help:
	@echo ResearchLens commands
	@echo   $(notdir $(MAKE)) dev             Start backend and frontend
	@echo   $(notdir $(MAKE)) up              Start backend and MongoDB only
	@echo   $(notdir $(MAKE)) frontend-dev    Start the frontend only
	@echo   $(notdir $(MAKE)) frontend-setup  Install locked frontend packages
	@echo   $(notdir $(MAKE)) backend-setup   Sync locked Python packages
	@echo   $(notdir $(MAKE)) test-db         Start the isolated test MongoDB
	@echo   $(notdir $(MAKE)) smoke           Read-only check of the running application
	@echo   $(notdir $(MAKE)) test            Offline backend and frontend tests
	@echo   $(notdir $(MAKE)) backend-test    Offline backend tests with coverage
	@echo   $(notdir $(MAKE)) frontend-test   Frontend unit tests
	@echo   $(notdir $(MAKE)) frontend-e2e    Deterministic browser tests (mock API)
	@echo   $(notdir $(MAKE)) frontend-lint   ESLint checks
	@echo   $(notdir $(MAKE)) frontend-build  Frontend production build
	@echo   $(notdir $(MAKE)) backend-lock    Verify UV lockfile
	@echo   $(notdir $(MAKE)) frontend-lock   Verify npm lockfile with npm ci
	@echo   $(notdir $(MAKE)) backend-lint    Ruff and mypy checks
	@echo   $(notdir $(MAKE)) check           Lint, type check, tests, and frontend build
	@echo   $(notdir $(MAKE)) test-live       Run the three external API tests
	@echo   $(notdir $(MAKE)) logs            Follow backend logs
	@echo   $(notdir $(MAKE)) urls            Print application URLs
	@echo   $(notdir $(MAKE)) down            Stop Compose services; keep database volume

dev: up frontend-setup
	cd frontend && npm run dev

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f backend

urls:
	@echo Frontend: http://127.0.0.1:5173/
	@echo API: http://127.0.0.1:8000/
	@echo API docs: http://127.0.0.1:8000/docs

frontend-setup: frontend/node_modules/.package-lock.json

frontend/node_modules/.package-lock.json: frontend/package.json frontend/package-lock.json
	cd frontend && npm ci

frontend-dev: frontend-setup
	cd frontend && npm run dev

frontend-test: frontend-setup
	cd frontend && npm test

frontend-e2e: frontend-setup
ifeq ($(OS),Windows_NT)
	powershell -NoProfile -File frontend/scripts/run-e2e.ps1
else
	cd frontend && npm run test:e2e
endif

frontend-lint: frontend-setup
	cd frontend && npm run lint

frontend-build: frontend-setup
	cd frontend && npm run build

backend-setup:
	cd backend && uv sync --locked

backend-lock:
	cd backend && uv lock --check

frontend-lock:
	cd frontend && npm ci

test-db:
	docker compose --profile test up -d mongodb-test

backend-test: export RESEARCHLENS_REQUIRE_TEST_MONGODB := 1
backend-test: test-db backend-setup
	cd backend && uv run python -m pytest -m "not live" --cov

backend-lint: backend-setup
	cd backend && uv run ruff check .
	cd backend && uv run ruff format --check .
	cd backend && uv run mypy

test-live: backend-setup
	cd backend && uv run --env-file ../.env python -m pytest -m live

test: backend-test frontend-test

check: backend-lock backend-lint backend-test frontend-lock frontend-lint frontend-test frontend-build frontend-e2e

smoke:
	cd backend && uv run --env-file ../.env python scripts/smoke_interview.py
