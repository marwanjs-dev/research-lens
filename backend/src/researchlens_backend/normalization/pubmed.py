import re
from collections.abc import Mapping

from researchlens_backend.models import DataIssue, ExternalEvidence, PartialDate
from researchlens_backend.normalization._values import (
    NormalizationError,
    build_partial_date,
    flag,
    read_text,
    require_mapping,
)
from researchlens_backend.validation.identifiers import normalize_doi

_MONTHS = {
    name: number
    for number, name in enumerate(
        [
            "Jan",
            "Feb",
            "Mar",
            "Apr",
            "May",
            "Jun",
            "Jul",
            "Aug",
            "Sep",
            "Oct",
            "Nov",
            "Dec",
        ],
        start=1,
    )
}
_PUBMED_DATE = re.compile(r"(\d{4})(?: ([A-Za-z]{3})(?: (\d{1,2}))?)?")


def normalize_pubmed(doi: str, raw: object) -> ExternalEvidence:
    """Convert a PubMed summary for ``doi`` into ExternalEvidence.

    Pure function: no I/O. PubMed's ``epubdate`` is the electronic publication
    date and ``pubdate`` the journal issue date.

    Raises:
        NormalizationError: If ``raw`` is not an object or ``doi`` is invalid.
    """
    record = require_mapping(raw, "PubMed summary")
    normalized_doi = normalize_doi(doi)
    if normalized_doi is None:
        raise NormalizationError("PubMed evidence needs a valid DOI")
    issues: list[DataIssue] = []

    title = read_text(record, "title", issues, "title")
    # PubMed ends every title with a full stop that is not part of the title.
    if title is not None and title.endswith(".") and not title.endswith("..."):
        title = title[:-1]

    return ExternalEvidence(
        doi=normalized_doi,
        source="pubmed",
        record_id=read_text(record, "uid", issues, "uid"),
        title=title,
        electronic_date=_read_date(record, "epubdate", issues),
        issue_date=_read_date(record, "pubdate", issues),
        issues=tuple(issues),
    )


def _read_date(
    record: Mapping[str, object], key: str, issues: list[DataIssue]
) -> PartialDate | None:
    """Read dates such as "2026 Mar 12", "2025 Jun" or "2025"."""
    text = read_text(record, key, issues, key)
    if text is None:
        return None
    parsed = None
    match = _PUBMED_DATE.fullmatch(text)
    if match:
        year, month_name, day = match.groups()
        month = _MONTHS.get(month_name) if month_name else None
        if month_name is None or month is not None:
            parsed = build_partial_date(int(year), month, int(day) if day else None)
    if parsed is None:
        flag(issues, key, "not a recognised PubMed date", text)
    return parsed
