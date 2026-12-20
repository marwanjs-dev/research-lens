from typing import Annotated

from fastapi import APIRouter, Query

from researchlens_backend.api.dependencies import AnalyticsDep, AnalyticsFilterDep
from researchlens_backend.api.errors import ERROR_RESPONSES, invalid
from researchlens_backend.services.analytics import (
    MAX_RANKING,
    Collaboration,
    Overview,
    QualitySummary,
    Topics,
    Trends,
)

router = APIRouter(prefix="/analytics", tags=["analytics"], responses=ERROR_RESPONSES)

RankingLimit = Annotated[int, Query(ge=1, le=MAX_RANKING)]


@router.get("/overview")
def get_overview(analytics: AnalyticsDep, filters: AnalyticsFilterDep) -> Overview:
    """Work records, DOI coverage and citation statistics of the selection."""
    return analytics.overview(filters)


@router.get("/trends")
def get_trends(analytics: AnalyticsDep, filters: AnalyticsFilterDep) -> Trends:
    """Per publication year. Citations are those of works published in the
    year, not citations received during it."""
    return analytics.trends(filters)


@router.get("/topics")
def get_topics(
    analytics: AnalyticsDep, filters: AnalyticsFilterDep, limit: RankingLimit = 10
) -> Topics:
    """Most frequent topics. A record counts once for each of its topics."""
    return analytics.topics(filters, limit=limit)


@router.get("/collaboration")
def get_collaboration(
    analytics: AnalyticsDep, filters: AnalyticsFilterDep, limit: RankingLimit = 10
) -> Collaboration:
    """Institutions sharing work records with ``institution_id`` (required)."""
    if filters.institution_id is None:
        raise invalid("institution_id is required", "query.institution_id")
    return analytics.collaboration(filters, limit=limit)


@router.get("/quality")
def get_quality(analytics: AnalyticsDep, filters: AnalyticsFilterDep) -> QualitySummary:
    """Cross-source agreement and metadata completeness of the stored records."""
    return analytics.quality(filters)
