# ResearchLens

An evidence-verified research intelligence platform
for institutional scholarly data ingestion,
validation, analytics, and automated testing.

## Project status

Under active development.

## Technology stack

- Python
- FastAPI
- UV
- pytest
- Ruff
- mypy

## Backend development

From the repository root:

    cd backend
    uv sync --locked
    uv run python -m uvicorn researchlens_backend.main:app --reload

## Running tests

From the backend directory:

    uv run python -m pytest

## Project scope

ResearchLens is an independent educational and
portfolio project focused on reliable scholarly
data engineering and software quality assurance.