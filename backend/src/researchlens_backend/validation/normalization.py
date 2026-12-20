import re

def normalize_doi(doi: str | None) -> str | None:
    """
    Normalize a DOI by removing the "https://doi.org/" prefix if present.

    Args:
        doi (str | None): The DOI to normalize.
        Returns:
        str | None: The normalized DOI, or None if the input is None.
    """
    pattern = r"10\.\d{4,9}/\S+"
    if doi is None:
        return None
    match = re.search(pattern, doi.strip().lower())
    if match:
        return match.group()
    return None