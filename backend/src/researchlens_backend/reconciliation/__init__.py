"""Evidence-aware comparison of OpenAlex and Crossref metadata."""

from researchlens_backend.reconciliation.checks import (
    IngestionScope,
    check_crossref,
    check_publication,
)
from researchlens_backend.reconciliation.engine import (
    flag_duplicates,
    overall_status,
    reconcile_publication,
)
from researchlens_backend.reconciliation.fields import (
    compare_doi,
    compare_title,
    compare_year,
)
from researchlens_backend.reconciliation.models import (
    Classification,
    ClassificationCounts,
    Evidence,
    FieldComparison,
    FieldSummary,
    IssueCount,
    QualityIssue,
    QualityReport,
    ReconciliationResult,
)
from researchlens_backend.reconciliation.report import build_quality_report

__all__ = [
    "Classification",
    "ClassificationCounts",
    "Evidence",
    "FieldComparison",
    "FieldSummary",
    "IngestionScope",
    "IssueCount",
    "QualityIssue",
    "QualityReport",
    "ReconciliationResult",
    "build_quality_report",
    "check_crossref",
    "check_publication",
    "compare_doi",
    "compare_title",
    "compare_year",
    "flag_duplicates",
    "overall_status",
    "reconcile_publication",
]
