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
    key = os.environ.get("RESEARCHLENS_OPENALEX_API_KEY", "")
    ready = json.loads(read(API + "/ready"))
    assert ready["status"] == "ready", ready
    institutions = json.loads(read(API + "/institutions"))
    publications = json.loads(read(API + "/publications?limit=1"))
    runs = json.loads(read(API + "/ingestions?limit=1"))
    assert publications["total"] == 130, publications["total"]
    assert runs["total"] == 6, runs["total"]
    assert institutions["total"] == 2, institutions["total"]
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
        assert not key or key not in body, path
    error = json.loads(read(API + "/publications?limit=201"))
    assert error["error"]["code"] == "invalid_request", error
    assert not key or key not in json.dumps(error)
    for path in ("/", "/src/api.js", "/src/main.jsx"):
        body = read(FRONTEND + path)
        assert body, path
        assert not key or key not in body, path
    assert (
        json.loads(read(API + "/analytics/overview?institution_id=I223822909"))[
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
    assert not key or key not in logs, "OpenAlex key appears in application logs"
    print("API ready; 130 work records, six runs, two institutions unchanged")
    print("Analytics, detail, evidence and history endpoints responded")
    print("Error, frontend and log responses contain no OpenAlex key")


if __name__ == "__main__":
    main()
