"""Read-only smoke check against the live local API and Vite frontend.

Run with ``uv run --env-file ../.env python scripts/smoke_interview.py``.
It never starts ingestion or changes the application database.
"""

import json
import os
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

API = "http://127.0.0.1:8000"
FRONTEND = "http://127.0.0.1:5173"


def read(url: str) -> str:
    try:
        response = urlopen(url, timeout=30)
    except HTTPError as exc:
        response = exc
    with response:
        return response.read().decode("utf-8")


def main() -> None:
    secrets = [
        value
        for name in (
            "RESEARCHLENS_OPENALEX_API_KEY",
            "MONGO_APP_PASSWORD",
            "MONGO_INITDB_ROOT_PASSWORD",
        )
        if (value := os.environ.get(name))
    ]
    ready = json.loads(read(API + "/ready"))
    assert ready["status"] == "ready", ready
    institutions = json.loads(read(API + "/institutions"))
    publications = json.loads(read(API + "/publications?limit=1"))
    runs = json.loads(read(API + "/ingestions?limit=1"))
    assert publications["total"] == 143, publications["total"]
    assert runs["total"] == 8, runs["total"]
    assert institutions["total"] == 3, institutions["total"]
    for path in (
        "/analytics/overview?institution_id=I223822909",
        "/analytics/trends?institution_id=I223822909",
        "/analytics/topics?institution_id=I223822909",
        "/analytics/collaboration?institution_id=I223822909",
        "/analytics/quality?institution_id=I223822909",
        "/publications?institution_id=I223822909&limit=1",
        "/publications/W4399912888",
        "/publications/W4399912888/evidence",
        "/ingestions?institution_id=I223822909&limit=1",
    ):
        body = read(API + path)
        json.loads(body)
        assert all(secret not in body for secret in secrets), path
    error = json.loads(read(API + "/publications?limit=201"))
    assert error["error"]["code"] == "invalid_request", error
    assert all(secret not in json.dumps(error) for secret in secrets)
    for path in ("/", "/src/api.js", "/src/main.jsx"):
        body = read(FRONTEND + path)
        assert body, path
        assert all(secret not in body for secret in secrets), path
    assert (
        json.loads(read(API + "/analytics/overview?institution_id=I223822909"))[
            "work_records"
        ]
        == 20
    )
    assert (
        json.loads(read(API + "/analytics/overview?institution_id=I62916508"))[
            "work_records"
        ]
        == 20
    )
    root = Path(__file__).resolve().parents[2]
    logs = subprocess.run(
        ["docker", "compose", "logs", "--no-color", "backend"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert all(secret not in logs for secret in secrets), "credential appears in logs"
    print("API ready; 143 work records, eight runs, three institutions")
    print("Analytics, detail, evidence and history endpoints responded")
    print("Error, frontend and log responses contain no configured credentials")


if __name__ == "__main__":
    main()
