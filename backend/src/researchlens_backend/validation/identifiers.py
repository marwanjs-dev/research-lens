import re

_DOI = re.compile(r"10\.\d{4,9}/\S+")
_OPENALEX_ID = re.compile(r"(?:https?://openalex\.org/)?([a-z])(\d+)", re.IGNORECASE)
_ORCID = re.compile(
    r"(?:https?://orcid\.org/)?(\d{4}-\d{4}-\d{4}-\d{3}[\dx])", re.IGNORECASE
)
_ROR = re.compile(
    r"(?:https?://ror\.org/)?(0[a-hj-km-np-tv-z0-9]{6}\d{2})", re.IGNORECASE
)


def normalize_doi(doi: str | None) -> str | None:
    """Return the lowercase bare DOI, or None if the input contains no DOI.

    Accepts bare DOIs and DOI URLs such as "https://doi.org/10.1234/ABC".
    """
    if doi is None:
        return None
    match = _DOI.search(doi.strip().lower())
    if match:
        return match.group()
    return None


def normalize_openalex_id(value: str | None, prefix: str) -> str | None:
    """Return the short OpenAlex key, e.g. "W123" for a work ID or URL.

    ``prefix`` is the entity letter (W work, A author, I institution,
    T topic, S source); an ID of another entity type is rejected.
    """
    if value is None:
        return None
    match = _OPENALEX_ID.fullmatch(value.strip())
    if match is None or match.group(1).upper() != prefix:
        return None
    return f"{prefix}{match.group(2)}"


def normalize_orcid(value: str | None) -> str | None:
    """Return the bare ORCID iD ("0000-0002-1825-0097"), or None if malformed."""
    if value is None:
        return None
    match = _ORCID.fullmatch(value.strip())
    return match.group(1).upper() if match else None


def normalize_ror(value: str | None) -> str | None:
    """Return the bare ROR ID ("043j0f473"), or None if malformed."""
    if value is None:
        return None
    match = _ROR.fullmatch(value.strip())
    return match.group(1).lower() if match else None
