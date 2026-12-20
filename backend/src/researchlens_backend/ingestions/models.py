from pydantic import BaseModel


class OpenAlexPageMeta(BaseModel):
    """Metadata for a paginated OpenAlex response."""

    count: int
    next_cursor: str | None


class OpenAlexWorksPage(BaseModel):
    """A single page of scholarly works returned by OpenAlex."""

    meta: OpenAlexPageMeta
    results: list[dict[str, object]]


class CrossrefWorkResponse(BaseModel):
    """Response containing a single Crossref publication."""

    message: dict[str, object]
