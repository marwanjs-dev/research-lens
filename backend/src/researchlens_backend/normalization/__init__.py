"""Pure functions that convert raw source records into canonical models."""

from researchlens_backend.normalization._values import NormalizationError
from researchlens_backend.normalization.crossref import normalize_crossref
from researchlens_backend.normalization.openalex import (
    normalize_openalex,
    normalize_openalex_institution,
)
from researchlens_backend.normalization.pubmed import normalize_pubmed

__all__ = [
    "NormalizationError",
    "normalize_crossref",
    "normalize_openalex",
    "normalize_openalex_institution",
    "normalize_pubmed",
]
