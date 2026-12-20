from researchlens_backend.models.partial_date import PartialDate
from researchlens_backend.models.publication import CanonicalModel, DataIssue


class CrossrefMetadata(CanonicalModel):
    """Publication metadata as registered with Crossref.

    The four dates mean different things and are kept apart:
    ``published_online`` and ``published_print`` are what the publisher
    deposited; ``published`` and ``issued`` are derived by Crossref as the
    earliest of those. An article can be online in 2025 and in print in 2026.
    ``created`` is when Crossref first registered the DOI, not a publication
    date.
    """

    doi: str
    raw_doi: str | None = None
    title: str | None = None
    subtitle: str | None = None
    published: PartialDate | None = None
    published_online: PartialDate | None = None
    published_print: PartialDate | None = None
    issued: PartialDate | None = None
    created: PartialDate | None = None
    issues: tuple[DataIssue, ...] = ()

    @property
    def full_title(self) -> str | None:
        """Title and subtitle joined the way OpenAlex and PubMed present them."""
        if self.title is None or self.subtitle is None:
            return self.title
        return f"{self.title}: {self.subtitle}"

    @property
    def published_year(self) -> int | None:
        return self.published.year if self.published else None

    @property
    def published_online_year(self) -> int | None:
        return self.published_online.year if self.published_online else None

    @property
    def published_print_year(self) -> int | None:
        return self.published_print.year if self.published_print else None

    @property
    def issued_year(self) -> int | None:
        return self.issued.year if self.issued else None
