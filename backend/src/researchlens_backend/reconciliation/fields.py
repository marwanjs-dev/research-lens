"""Field-level comparison rules. Pure functions: models in, FieldComparison out."""

import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher

from researchlens_backend.models import (
    CrossrefMetadata,
    DataIssue,
    ExternalEvidence,
    PartialDate,
    Publication,
)
from researchlens_backend.reconciliation.models import (
    Classification,
    Evidence,
    FieldComparison,
)

# Typographic variants of the same punctuation mark, folded for comparison only.
_TYPOGRAPHIC = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2013": "-",
        "\u2014": "-",
    }
)
# Punctuation that may stand between a title and its subtitle (after folding).
_SUBTITLE_SEPARATORS = ":;.?!- "
_SUBTITLE_OPENERS = (":", ";", ".", "?", "!", " - ", "- ")


def title_key(title: str) -> str:
    """Comparison form of a title; the original is never altered.

    Folds Unicode compatibility forms, letter case, whitespace and typographic
    quote and dash variants. Words and other punctuation are kept.
    """
    folded = unicodedata.normalize("NFKC", title).casefold().translate(_TYPOGRAPHIC)
    return " ".join(folded.split())


def compare_doi(
    publication: Publication, crossref: CrossrefMetadata
) -> FieldComparison:
    """Check that both records carry the same identifier."""

    def result(
        classification: Classification, reason: str, *, review: bool = False
    ) -> FieldComparison:
        return FieldComparison(
            field="doi",
            openalex_value=publication.raw_doi,
            crossref_value=crossref.raw_doi or crossref.doi,
            openalex_normalized=publication.doi,
            crossref_normalized=crossref.doi,
            classification=classification,
            reason=reason,
            needs_review=review,
        )

    if publication.doi_status == "invalid":
        return result("invalid", "The OpenAlex DOI is malformed.", review=True)
    if publication.doi is None:
        return result("missing", "OpenAlex has no DOI for this publication.")
    if publication.doi != crossref.doi:
        return result(
            "conflict",
            "The records carry different DOIs, so they describe different "
            "publications and their metadata is not compared.",
            review=True,
        )
    if publication.raw_doi == (crossref.raw_doi or crossref.doi):
        return result("match", "Both sources give the identical DOI string.")
    return result("equivalent", "The same DOI written in different notation.")


def compare_title(
    publication: Publication,
    crossref: CrossrefMetadata,
    external: ExternalEvidence | None = None,
) -> FieldComparison:
    """Compare titles; only source metadata or evidence can explain a difference."""
    openalex_title, main, subtitle = (
        publication.title,
        crossref.title,
        crossref.subtitle,
    )

    def result(
        classification: Classification,
        reason: str,
        evidence: Sequence[Evidence] = (),
        *,
        crossref_key: str | None = None,
        review: bool = False,
    ) -> FieldComparison:
        return FieldComparison(
            field="title",
            openalex_value=openalex_title,
            crossref_value=main,
            openalex_normalized=title_key(openalex_title) if openalex_title else None,
            crossref_normalized=crossref_key or (title_key(main) if main else None),
            classification=classification,
            reason=reason,
            evidence=tuple(evidence),
            needs_review=review,
        )

    if openalex_title is None or main is None:
        classification, reason = _absent(
            "title",
            openalex_title is None,
            _has_issue(publication.issues, "display_name"),
            main is None,
            _has_issue(crossref.issues, "title"),
        )
        return result(classification, reason, review=classification == "invalid")

    openalex_key, main_key = title_key(openalex_title), title_key(main)

    if subtitle is None:
        if openalex_title == main:
            return result("match", "Both sources give the identical title.")
        if openalex_key == main_key:
            return result(
                "equivalent",
                "The titles differ only in letter case, whitespace, Unicode form "
                "or typographic punctuation.",
            )
    else:
        subtitle_evidence = Evidence(
            source="crossref", description="Crossref subtitle field", value=subtitle
        )
        full_key = title_key(f"{main}: {subtitle}")
        if _joins(main_key, title_key(subtitle), openalex_key):
            return result(
                "equivalent",
                "The OpenAlex title equals the Crossref title joined with the "
                "Crossref subtitle.",
                [subtitle_evidence],
                crossref_key=full_key,
            )
        if openalex_key == main_key:
            return result(
                "explained_difference",
                "Crossref records a subtitle that the OpenAlex title omits.",
                [subtitle_evidence],
            )

    similarity = Evidence(
        source="derived",
        description="Character similarity of the two titles, 0 to 1. "
        "Supplementary only: it never decides the classification.",
        value=f"{SequenceMatcher(None, openalex_key, main_key).ratio():.3f}",
    )
    evidence = [similarity]
    if external is not None and external.title is not None:
        evidence.append(
            Evidence(
                source=external.source,
                description=f"Title recorded by {external.source}",
                value=external.title,
            )
        )

    for shorter, longer, lacking in (
        (main_key, openalex_key, "Crossref"),
        (openalex_key, main_key, "OpenAlex"),
    ):
        if not _continues_as_subtitle(shorter, longer):
            continue
        if (
            external is not None
            and external.title is not None
            and title_key(external.title) == longer
        ):
            return result(
                "explained_difference",
                f"The {lacking} title lacks a subtitle that {external.source} "
                "confirms is part of the title.",
                evidence,
            )
        return result(
            "conflict",
            f"The {lacking} title looks like the other title without its "
            "subtitle, but no source metadata or evidence confirms the subtitle.",
            evidence,
            review=True,
        )

    return result("conflict", "The titles differ.", evidence, review=True)


def compare_year(
    publication: Publication,
    crossref: CrossrefMetadata,
    external: ExternalEvidence | None = None,
) -> FieldComparison:
    """Compare the OpenAlex year with Crossref's ``published`` year."""
    openalex_year, crossref_year = publication.publication_year, crossref.published_year
    evidence = _date_evidence(publication, crossref)

    def result(
        classification: Classification, reason: str, *, review: bool = False
    ) -> FieldComparison:
        return FieldComparison(
            field="publication_year",
            openalex_value=openalex_year,
            crossref_value=crossref_year,
            openalex_normalized=openalex_year,
            crossref_normalized=crossref_year,
            classification=classification,
            reason=reason,
            evidence=tuple(evidence),
            needs_review=review,
        )

    if openalex_year is None or crossref_year is None:
        classification, reason = _absent(
            "publication year",
            openalex_year is None,
            _has_issue(publication.issues, "publication_year"),
            crossref_year is None,
            _has_issue(crossref.issues, "published"),
        )
        return result(classification, reason, review=classification == "invalid")

    if openalex_year == crossref_year:
        return result("match", "Both sources give the same publication year.")

    # Crossref's own dates: OpenAlex may be reporting a different publication event.
    for label, date in (
        ("online", crossref.published_online),
        ("print", crossref.published_print),
        ("issued", crossref.issued),
    ):
        if date is not None and date.year == openalex_year:
            return result(
                "explained_difference",
                f"The OpenAlex year equals the year of the Crossref {label} date; "
                "the Crossref 'published' date refers to a different "
                "publication event.",
            )

    # A third source that records both events, one per year.
    if (
        external is not None
        and external.electronic_date is not None
        and external.issue_date is not None
        and {external.electronic_date.year, external.issue_date.year}
        == {openalex_year, crossref_year}
    ):
        evidence.extend(
            [
                Evidence(
                    source=external.source,
                    description="Electronic publication date",
                    value=str(external.electronic_date),
                ),
                Evidence(
                    source=external.source,
                    description="Journal issue date",
                    value=str(external.issue_date),
                ),
            ]
        )
        return result(
            "explained_difference",
            f"{external.source} records electronic publication in "
            f"{external.electronic_date.year} and the journal issue in "
            f"{external.issue_date.year}: the sources report different "
            "publication events.",
        )

    if crossref.created is not None and crossref.created.year == openalex_year:
        evidence.append(
            Evidence(
                source="crossref",
                description="DOI registration date. Consistent with earlier "
                "online publication, but a registration date is not a "
                "publication date and proves nothing.",
                value=str(crossref.created),
            )
        )
    return result(
        "conflict",
        "The publication years differ and no available date explains why.",
        review=True,
    )


def _has_issue(issues: Sequence[DataIssue], field: str) -> bool:
    return any(issue.field == field for issue in issues)


def _absent(
    what: str,
    openalex_absent: bool,
    openalex_invalid: bool,
    crossref_absent: bool,
    crossref_invalid: bool,
) -> tuple[Classification, str]:
    """Classify a comparison that cannot be made, naming the source at fault."""
    invalid = [
        name
        for name, absent, bad in (
            ("OpenAlex", openalex_absent, openalex_invalid),
            ("Crossref", crossref_absent, crossref_invalid),
        )
        if absent and bad
    ]
    if invalid:
        return "invalid", f"{' and '.join(invalid)} supplied an unusable {what}."
    missing = [
        name
        for name, absent in (
            ("OpenAlex", openalex_absent),
            ("Crossref", crossref_absent),
        )
        if absent
    ]
    return "missing", f"{' and '.join(missing)} supplied no {what}."


def _joins(main_key: str, subtitle_key: str, whole_key: str) -> bool:
    """True if ``whole`` is ``main`` + separator punctuation + ``subtitle``."""
    if len(main_key) + len(subtitle_key) >= len(whole_key):
        return False
    if not whole_key.startswith(main_key) or not whole_key.endswith(subtitle_key):
        return False
    between = whole_key[len(main_key) : len(whole_key) - len(subtitle_key)]
    return all(character in _SUBTITLE_SEPARATORS for character in between)


def _continues_as_subtitle(shorter_key: str, longer_key: str) -> bool:
    """True if ``longer`` is ``shorter`` followed by subtitle punctuation and text.

    A shared prefix alone is not enough: "Deep learning" and "Deep learning
    for vision" are different titles, not a title and its subtitle.
    """
    if not shorter_key or not longer_key.startswith(shorter_key):
        return False
    rest = longer_key[len(shorter_key) :]
    opens_subtitle = rest.startswith(_SUBTITLE_OPENERS) or (
        shorter_key[-1] in "?!" and rest.startswith(" ")
    )
    return opens_subtitle and any(character.isalnum() for character in rest)


def _date_evidence(
    publication: Publication, crossref: CrossrefMetadata
) -> list[Evidence]:
    dates: tuple[tuple[str, str, PartialDate | None], ...] = (
        ("openalex", "OpenAlex publication date", publication.publication_date),
        ("crossref", "Crossref published date", crossref.published),
        ("crossref", "Crossref online publication date", crossref.published_online),
        ("crossref", "Crossref print publication date", crossref.published_print),
        ("crossref", "Crossref issued date", crossref.issued),
    )
    return [
        Evidence(source=source, description=description, value=str(date))
        for source, description, date in dates
        if date is not None
    ]
