"""Field-level classification rules, with hand-written expected outcomes."""

from collections.abc import Callable

import pytest

from researchlens_backend.models import (
    CrossrefMetadata,
    DataIssue,
    ExternalEvidence,
    PartialDate,
    Publication,
)
from researchlens_backend.normalization import normalize_crossref, normalize_openalex
from researchlens_backend.reconciliation import (
    compare_doi,
    compare_title,
    compare_year,
)
from researchlens_backend.reconciliation.fields import title_key

MakePublication = Callable[..., Publication]
MakeCrossref = Callable[..., CrossrefMetadata]


def external(**fields: object) -> ExternalEvidence:
    return ExternalEvidence.model_validate(
        {"doi": "10.5555/abc", "source": "pubmed", **fields}
    )


# --- DOI -------------------------------------------------------------------


def test_identical_doi_strings_match() -> None:
    publication = normalize_openalex({"id": "W1", "doi": "10.5555/abc"})
    crossref = normalize_crossref({"DOI": "10.5555/abc"})

    result = compare_doi(publication, crossref)

    assert result.classification == "match"
    assert result.needs_review is False


@pytest.mark.parametrize(
    ("openalex_doi", "crossref_doi"),
    [
        ("https://doi.org/10.5555/abc", "10.5555/abc"),
        ("HTTPS://DOI.ORG/10.5555/ABC", "10.5555/abc"),
        ("http://dx.doi.org/10.5555/abc", "10.5555/abc"),
        ("doi:10.5555/abc", "10.5555/ABC"),
        ("  10.5555/abc  ", "10.5555/abc"),
        ("10.5555/abc", "https://doi.org/10.5555/abc"),
    ],
)
def test_equivalent_doi_formats(openalex_doi: str, crossref_doi: str) -> None:
    publication = normalize_openalex({"id": "W1", "doi": openalex_doi})
    crossref = normalize_crossref({"DOI": crossref_doi})

    result = compare_doi(publication, crossref)

    assert result.classification == "equivalent"
    assert result.needs_review is False
    # Originals are preserved; the normalized forms are what agree.
    assert result.openalex_value == openalex_doi
    assert result.crossref_value == crossref_doi
    assert result.openalex_normalized == "10.5555/abc"
    assert result.crossref_normalized == "10.5555/abc"


@pytest.mark.parametrize("crossref_doi", ["10.5555/abd", "10.5556/abc", "10.5555/abc2"])
def test_different_dois_conflict(crossref_doi: str) -> None:
    publication = normalize_openalex({"id": "W1", "doi": "https://doi.org/10.5555/abc"})
    crossref = normalize_crossref({"DOI": crossref_doi})

    result = compare_doi(publication, crossref)

    assert result.classification == "conflict"
    assert result.needs_review is True
    assert "different publications" in result.reason


def test_missing_and_malformed_dois_are_distinguished() -> None:
    crossref = normalize_crossref({"DOI": "10.5555/abc"})
    missing = compare_doi(normalize_openalex({"id": "W1", "doi": None}), crossref)
    malformed = compare_doi(normalize_openalex({"id": "W1", "doi": "abc"}), crossref)

    assert (missing.classification, missing.needs_review) == ("missing", False)
    assert (malformed.classification, malformed.needs_review) == ("invalid", True)
    assert malformed.openalex_value == "abc"
    assert malformed.openalex_normalized is None


# --- Title -----------------------------------------------------------------

MAIN = "Drug-coated balloons in coronary intervention"
SUB = "A position statement"

TITLE_CASES = [
    # id, OpenAlex title, Crossref title, Crossref subtitle, external title,
    # expected classification, manual review
    ("identical", MAIN, MAIN, None, None, "match", False),
    (
        "whitespace",
        f"  {MAIN.replace(' ', '  ')}\n",
        MAIN,
        None,
        None,
        "equivalent",
        False,
    ),
    ("letter case", MAIN.upper(), MAIN, None, None, "equivalent", False),
    (
        "unicode decomposed",
        "Schro\u0308dinger bridges",
        "Schr\u00f6dinger bridges",
        None,
        None,
        "equivalent",
        False,
    ),
    (
        "unicode ligature",
        "A study of \ufb01elds",
        "A study of fields",
        None,
        None,
        "equivalent",
        False,
    ),
    ("non-breaking space", "A\u00a0study", "A study", None, None, "equivalent", False),
    ("subtitle with colon", f"{MAIN}: {SUB}", MAIN, SUB, None, "equivalent", False),
    (
        "subtitle with dash",
        f"{MAIN} \u2014 {SUB}",
        MAIN,
        SUB,
        None,
        "equivalent",
        False,
    ),
    ("subtitle with full stop", f"{MAIN}. {SUB}", MAIN, SUB, None, "equivalent", False),
    (
        "subtitle other case",
        f"{MAIN}: {SUB}".lower(),
        MAIN,
        SUB,
        None,
        "equivalent",
        False,
    ),
    ("subtitle only in crossref", MAIN, MAIN, SUB, None, "explained_difference", False),
    ("subtitle unverified", f"{MAIN}: {SUB}", MAIN, None, None, "conflict", True),
    (
        "subtitle verified externally",
        f"{MAIN}: {SUB}",
        MAIN,
        None,
        f"{MAIN}: {SUB}",
        "explained_difference",
        False,
    ),
    (
        "subtitle contradicted externally",
        f"{MAIN}: {SUB}",
        MAIN,
        None,
        MAIN,
        "conflict",
        True,
    ),
    (
        "subtitle external differs",
        f"{MAIN}: {SUB}",
        MAIN,
        None,
        f"{MAIN}: Another",
        "conflict",
        True,
    ),
    (
        "openalex lacks subtitle, verified",
        MAIN,
        f"{MAIN}: {SUB}",
        None,
        f"{MAIN}: {SUB}",
        "explained_difference",
        False,
    ),
    (
        "openalex lacks subtitle, unverified",
        MAIN,
        f"{MAIN}: {SUB}",
        None,
        None,
        "conflict",
        True,
    ),
    ("wrong subtitle", f"{MAIN}: Something else", MAIN, SUB, None, "conflict", True),
    ("subtitle without separator", f"{MAIN}{SUB}", MAIN, SUB, None, "conflict", True),
    (
        "shared prefix",
        "Deep learning for vision",
        "Deep learning",
        None,
        None,
        "conflict",
        True,
    ),
    (
        "shared prefix, external agrees",
        "Deep learning for vision",
        "Deep learning",
        None,
        "Deep learning for vision",
        "conflict",
        True,
    ),
    (
        "shared prefix reversed",
        "Deep learning",
        "Deep learning for vision",
        None,
        None,
        "conflict",
        True,
    ),
    (
        "one letter differs",
        "A study of things",
        "A study of thinks",
        None,
        None,
        "conflict",
        True,
    ),
    (
        "unrelated",
        "Quantum complexity in gravity",
        "Trust in scientists",
        None,
        None,
        "conflict",
        True,
    ),
    (
        "typographic apostrophe",
        "Alzheimer\u2019s disease",
        "Alzheimer's disease",
        None,
        None,
        "equivalent",
        False,
    ),
    (
        "typographic dash",
        "Charit\u00e9 \u2013 Berlin",
        "Charit\u00e9 - Berlin",
        None,
        None,
        "equivalent",
        False,
    ),
    (
        "punctuation removed",
        "Alzheimer\u2019s disease",
        "Alzheimers disease",
        None,
        None,
        "conflict",
        True,
    ),
]


@pytest.mark.parametrize(
    (
        "openalex_title",
        "main",
        "subtitle",
        "external_title",
        "classification",
        "review",
    ),
    [case[1:] for case in TITLE_CASES],
    ids=[case[0] for case in TITLE_CASES],
)
def test_title_classification(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    openalex_title: str,
    main: str,
    subtitle: str | None,
    external_title: str | None,
    classification: str,
    review: bool,
) -> None:
    result = compare_title(
        make_publication(title=openalex_title),
        make_crossref(title=main, subtitle=subtitle),
        external(title=external_title) if external_title else None,
    )

    assert result.classification == classification
    assert result.needs_review is review
    assert result.field == "title"
    assert result.openalex_value == openalex_title
    assert result.crossref_value == main
    assert result.reason


def test_subtitle_reconstruction_cites_the_crossref_subtitle(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> None:
    result = compare_title(
        make_publication(title=f"{MAIN}: {SUB}"),
        make_crossref(title=MAIN, subtitle=SUB),
    )

    assert [(e.source, e.value) for e in result.evidence] == [("crossref", SUB)]
    assert result.openalex_normalized == result.crossref_normalized
    assert result.crossref_normalized == f"{MAIN}: {SUB}".casefold()


def test_externally_verified_subtitle_cites_the_external_title(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> None:
    result = compare_title(
        make_publication(title=f"{MAIN}: {SUB}"),
        make_crossref(title=MAIN),
        external(title=f"{MAIN}: {SUB}"),
    )

    assert ("pubmed", f"{MAIN}: {SUB}") in [
        (e.source, e.value) for e in result.evidence
    ]
    assert "Crossref title lacks a subtitle" in result.reason


def test_similarity_is_reported_but_never_decides(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> None:
    near = compare_title(
        make_publication(title="A study of things"),
        make_crossref(title="A study of thinks"),
    )
    far = compare_title(
        make_publication(title="A study of things"),
        make_crossref(title="Zebra crossings"),
    )

    def similarity(evidence_source: str = "derived") -> list[float]:
        return [
            float(e.value or "nan")
            for result in (near, far)
            for e in result.evidence
            if e.source == evidence_source
        ]

    near_score, far_score = similarity()
    assert near_score > 0.9 > 0.5 > far_score
    # A 94%-similar title is still a conflict needing review.
    assert near.classification == far.classification == "conflict"
    assert near.needs_review is True
    assert "Supplementary" in near.evidence[0].description


@pytest.mark.parametrize(
    ("openalex_title", "crossref_title", "reason"),
    [
        (None, MAIN, "OpenAlex supplied no title."),
        (MAIN, None, "Crossref supplied no title."),
        (None, None, "OpenAlex and Crossref supplied no title."),
    ],
)
def test_missing_titles(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    openalex_title: str | None,
    crossref_title: str | None,
    reason: str,
) -> None:
    result = compare_title(
        make_publication(title=openalex_title), make_crossref(title=crossref_title)
    )

    assert result.classification == "missing"
    assert result.reason == reason
    assert result.needs_review is False
    assert result.evidence == ()


def test_unusable_title_is_invalid_not_missing(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> None:
    bad_openalex = make_publication(
        title=None,
        issues=(DataIssue(field="display_name", problem="expected a string"),),
    )
    bad_crossref = make_crossref(
        title=None,
        issues=(DataIssue(field="title", problem="expected a list of strings"),),
    )

    from_openalex = compare_title(bad_openalex, make_crossref())
    from_crossref = compare_title(make_publication(), bad_crossref)

    assert from_openalex.classification == from_crossref.classification == "invalid"
    assert from_openalex.needs_review is from_crossref.needs_review is True
    assert from_openalex.reason == "OpenAlex supplied an unusable title."
    assert from_crossref.reason == "Crossref supplied an unusable title."


def test_title_key_preserves_content() -> None:
    assert title_key("  The  QUICK\tbrown\u00a0fox ") == "the quick brown fox"
    assert title_key("Stra\u00dfe") == title_key("STRASSE")
    assert title_key("Alzheimer\u2019s") == title_key("Alzheimer's")
    assert title_key("Alzheimer\u2019s") != title_key("Alzheimers")


# --- Publication year ------------------------------------------------------


def day(year: int, month: int = 6, day_of_month: int = 15) -> PartialDate:
    return PartialDate(year=year, month=month, day=day_of_month)


YEAR_CASES = [
    # id, OpenAlex year, Crossref dates, external dates, classification, review
    ("same year", 2025, {"published": day(2025)}, None, "match", False),
    (
        "same year, different day",
        2025,
        {"published": day(2025, 1, 2), "published_print": day(2025, 11, 30)},
        None,
        "match",
        False,
    ),
    (
        "one year apart, print date only",
        2025,
        {"published": day(2026), "published_print": day(2026), "issued": day(2026)},
        None,
        "conflict",
        True,
    ),
    (
        "one year apart, DOI registered in the OpenAlex year",
        2025,
        {"published": day(2026), "published_print": day(2026), "created": day(2025)},
        None,
        "conflict",
        True,
    ),
    (
        "openalex reports the Crossref print year",
        2026,
        {
            "published": day(2025),
            "published_online": day(2025),
            "published_print": day(2026),
            "issued": day(2025),
        },
        None,
        "explained_difference",
        False,
    ),
    (
        "openalex reports the Crossref online year",
        2025,
        {
            "published": day(2026),
            "published_online": day(2025),
            "published_print": day(2026),
        },
        None,
        "explained_difference",
        False,
    ),
    (
        "online-first confirmed externally",
        2025,
        {"published": day(2026), "published_print": day(2026)},
        {"electronic_date": day(2025, 12, 6), "issue_date": day(2026, 3, 12)},
        "explained_difference",
        False,
    ),
    (
        "external evidence reversed",
        2026,
        {"published": day(2025), "published_online": day(2025)},
        {"electronic_date": day(2025), "issue_date": day(2026)},
        "explained_difference",
        False,
    ),
    (
        "external has only an issue date",
        2025,
        {"published": day(2026), "published_print": day(2026)},
        {"issue_date": day(2026)},
        "conflict",
        True,
    ),
    (
        "external dates are both in the Crossref year",
        2025,
        {"published": day(2026), "published_print": day(2026)},
        {"electronic_date": day(2026), "issue_date": day(2026)},
        "conflict",
        True,
    ),
    (
        "external dates explain a different pair of years",
        2025,
        {"published": day(2026), "published_print": day(2026)},
        {"electronic_date": day(2024), "issue_date": day(2026)},
        "conflict",
        True,
    ),
    (
        "two years apart",
        2023,
        {"published": day(2025), "published_print": day(2025)},
        None,
        "conflict",
        True,
    ),
    (
        "openalex later with no evidence",
        2026,
        {"published": day(2025), "published_online": day(2025)},
        None,
        "conflict",
        True,
    ),
]


@pytest.mark.parametrize(
    ("openalex_year", "crossref_dates", "external_dates", "classification", "review"),
    [case[1:] for case in YEAR_CASES],
    ids=[case[0] for case in YEAR_CASES],
)
def test_year_classification(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    openalex_year: int,
    crossref_dates: dict[str, PartialDate],
    external_dates: dict[str, PartialDate] | None,
    classification: str,
    review: bool,
) -> None:
    blank = {"published": None, "published_print": None, "issued": None}

    result = compare_year(
        make_publication(
            publication_year=openalex_year, publication_date=day(openalex_year)
        ),
        make_crossref(**{**blank, **crossref_dates}),
        external(**external_dates) if external_dates is not None else None,
    )

    assert result.classification == classification
    assert result.needs_review is review
    assert result.field == "publication_year"
    assert result.openalex_value == openalex_year
    assert result.crossref_value == crossref_dates["published"].year


def test_year_evidence_lists_every_available_date_at_its_precision(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> None:
    result = compare_year(
        make_publication(publication_year=2025, publication_date=day(2025, 11, 14)),
        make_crossref(
            published=PartialDate(year=2026, month=2),
            published_print=PartialDate(year=2026, month=2),
            issued=PartialDate(year=2026),
            created=day(2025, 11, 14),
        ),
    )

    assert [(e.source, e.value) for e in result.evidence] == [
        ("openalex", "2025-11-14"),
        ("crossref", "2026-02"),
        ("crossref", "2026-02"),
        ("crossref", "2026"),
        ("crossref", "2025-11-14"),
    ]
    # The registration date is context, and says so; it does not explain anything.
    assert result.classification == "conflict"
    assert "proves nothing" in result.evidence[-1].description


def test_external_dates_are_cited_when_they_explain_the_difference(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> None:
    result = compare_year(
        make_publication(publication_year=2025),
        make_crossref(published=day(2026), published_print=day(2026), issued=None),
        external(electronic_date=day(2025, 12, 6), issue_date=day(2026, 3, 12)),
    )

    assert [(e.source, e.value) for e in result.evidence[-2:]] == [
        ("pubmed", "2025-12-06"),
        ("pubmed", "2026-03-12"),
    ]
    assert "pubmed records electronic publication in 2025" in result.reason


@pytest.mark.parametrize(
    ("openalex_year", "published", "reason"),
    [
        (None, day(2025), "OpenAlex supplied no publication year."),
        (2025, None, "Crossref supplied no publication year."),
        (None, None, "OpenAlex and Crossref supplied no publication year."),
    ],
)
def test_missing_years(
    make_publication: MakePublication,
    make_crossref: MakeCrossref,
    openalex_year: int | None,
    published: PartialDate | None,
    reason: str,
) -> None:
    result = compare_year(
        make_publication(publication_year=openalex_year),
        make_crossref(published=published),
    )

    assert result.classification == "missing"
    assert result.reason == reason
    assert result.needs_review is False


def test_unusable_year_is_invalid_not_missing(
    make_publication: MakePublication, make_crossref: MakeCrossref
) -> None:
    bad_openalex = make_publication(
        publication_year=None,
        issues=(DataIssue(field="publication_year", problem="expected an integer"),),
    )
    bad_crossref = make_crossref(
        published=None,
        issues=(DataIssue(field="published", problem="not a valid date-parts value"),),
    )

    from_openalex = compare_year(bad_openalex, make_crossref())
    from_crossref = compare_year(make_publication(), bad_crossref)

    assert from_openalex.classification == from_crossref.classification == "invalid"
    assert from_openalex.needs_review is from_crossref.needs_review is True
