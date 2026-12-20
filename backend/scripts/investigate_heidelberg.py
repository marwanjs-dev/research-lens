"""Read-only summary of saved Heidelberg affiliation evidence through the API."""

import json
import os
import sys
from collections import Counter
from urllib.request import urlopen

import httpx

from researchlens_backend.ingestions.openalex import OpenAlexClient

BASE = "http://127.0.0.1:8000"
HEIDELBERG = "I223822909"


def get(path: str) -> dict:
    with urlopen(BASE + path, timeout=30) as response:
        return json.load(response)


def short_id(value: str | None) -> str | None:
    return value.rsplit("/", 1)[-1] if value else None


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    page = get(f"/publications?institution_id={HEIDELBERG}&limit=200")
    overview = get(f"/analytics/overview?institution_id={HEIDELBERG}")
    print("institution_list_total", page["total"])
    print("institution_analytics_work_records", overview["work_records"])
    flagged = []
    for row in page["items"]:
        work_id = row["openalex_id"]
        detail = get(f"/publications/{work_id}")
        if any(
            issue["code"] == "no_institution_association"
            for issue in detail["quality_issues"]
        ):
            flagged.append((row, detail))
    print("flagged", len(flagged))
    api_key = os.environ.get("RESEARCHLENS_OPENALEX_API_KEY")
    client = (
        httpx.Client(base_url="https://api.openalex.org", timeout=30)
        if api_key
        else None
    )
    openalex = OpenAlexClient(client, api_key) if client and api_key else None
    for row, detail in flagged:
        evidence = get(f"/publications/{row['openalex_id']}/evidence")
        original = next(
            item
            for item in evidence["original_sources"]
            if item["source"] == "openalex"
        )
        source = json.loads(original["raw"])
        raw_ids = Counter(
            short_id(inst.get("id"))
            for author in source.get("authorships", [])
            for inst in author.get("institutions", [])
        )
        canonical_ids = Counter(
            inst["openalex_id"]
            for author in detail["publication"]["authors"]
            for inst in author["institutions"]
        )
        affiliation_ids = Counter(
            short_id(value)
            for author in source.get("authorships", [])
            for affiliation in author.get("affiliations", [])
            for value in affiliation.get("institution_ids", [])
        )
        names = Counter(
            inst.get("display_name")
            for author in source.get("authorships", [])
            for inst in author.get("institutions", [])
        )
        full = openalex._get(f"/works/{row['openalex_id']}", {}) if openalex else None
        full_authors = full.get("authorships", []) if full else []
        full_matches = [
            index + 1
            for index, author in enumerate(full_authors)
            if any(
                short_id(inst.get("id")) == HEIDELBERG
                for inst in author.get("institutions", [])
            )
        ]
        print(
            json.dumps(
                {
                    "work_id": row["openalex_id"],
                    "title": row["title"],
                    "associated_for_analytics": HEIDELBERG in detail["institution_ids"],
                    "source_authorship_has_heidelberg": HEIDELBERG in raw_ids,
                    "source_affiliation_ids_have_heidelberg": HEIDELBERG
                    in affiliation_ids,
                    "canonical_authorship_has_heidelberg": HEIDELBERG in canonical_ids,
                    "source_authorship_count": len(source.get("authorships", [])),
                    "full_authorship_count": len(full_authors) if full else None,
                    "full_heidelberg_author_positions": full_matches,
                    "source_author_fields": {
                        key: value
                        for key, value in source.items()
                        if "author" in key.lower() and key != "authorships"
                    },
                    "raw_affiliation_mentions_heidelberg": any(
                        "heidelberg"
                        in str(author.get("raw_affiliation_strings", [])).lower()
                        for author in source.get("authorships", [])
                    ),
                    "source_institution_ids": raw_ids.most_common(5),
                    "source_affiliation_ids": affiliation_ids.most_common(5),
                    "canonical_institution_ids": canonical_ids.most_common(5),
                    "source_institution_names": names.most_common(5),
                },
                ensure_ascii=False,
            )
        )
    if client:
        client.close()


if __name__ == "__main__":
    main()
