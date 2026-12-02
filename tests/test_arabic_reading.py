"""What an Arabic page prints: its own titles, its own tag and place names.

Searching the Arabic site returned a page of Arabic documents titled and
summarised in English, because the snippet always came from the English columns
and the names came from the English paths. The filter value stays English in
both languages, since it is what a shared search URL carries.
"""

import json

import pytest

from app import create_app, get_db
from app.commands import import_archive
from app.labels import display_titles_ar
from app.routes.search import _facet_options, _get_document_labels, _get_facets

ADMIN = "Administrative Location"


@pytest.fixture
def archive(tmp_path, monkeypatch):
    export = tmp_path / "export"
    (export / "media").mkdir(parents=True)
    docs = [
        {
            "id": 31188602,
            "title": "Security report on a detainee",
            "title_ar": "تقرير أمني عن محتجز",
            "public_description": "A security report filed in Idleb.",
            "public_description_ar": "تقرير أمني مودع في إدلب.",
            "labels": [
                {
                    "id": 1,
                    "title": "Content, Document, Security Report",
                    "title_ar": "المحتوى، وثيقة، تقرير أمني",
                }
            ],
            "verified_labels": [
                {
                    "id": 2,
                    "title": "Alleged Perpetrator, Affiliation, Armed Forces",
                    "title_ar": "الفاعل المزعوم، الانتماء، القوات المسلحة",
                }
            ],
            "locations": [
                {
                    "id": 10,
                    "title": "Idleb City",
                    "title_ar": "مدينة إدلب",
                    "location_type": ADMIN,
                    "full_location": "Idleb, Idleb, Idleb City",
                    "full_location_ar": "إدلب, إدلب, مدينة إدلب",
                },
                {
                    "id": 11,
                    "title": "Sidnaya Prison",
                    "title_ar": "سجن صيدنايا",
                    "location_type": "Point of Interest, Detention Facility",
                    "full_location": "Sidnaya Prison",
                },
            ],
        }
    ]
    (export / "documents.json").write_text(json.dumps(docs))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "a.db"))
    monkeypatch.setenv("WATERMARK", "")
    app = create_app()
    assert app.test_cli_runner().invoke(import_archive, [str(export)]).exit_code == 0
    return app


def test_a_search_in_arabic_is_answered_in_arabic(archive):
    body = (
        archive.test_client()
        .get("/search?q=%D8%AA%D9%82%D8%B1%D9%8A%D8%B1&lang=ar", headers={"HX-Request": "true"})
        .get_data(as_text=True)
    )
    # The matched word comes back wrapped in a highlight, so the assertion is
    # on the rest of the title.
    assert "عن محتجز" in body
    assert "report on a detainee" not in body


def test_the_same_search_in_english_is_still_answered_in_english(archive):
    body = (
        archive.test_client()
        .get("/search?q=security", headers={"HX-Request": "true"})
        .get_data(as_text=True)
    )
    assert "report on a detainee" in body
    assert "عن محتجز" not in body


def test_a_document_is_found_by_its_reference_number(archive):
    # The reference is what the document page prints and what a citation
    # carries, so it is what someone types back into the search box.
    body = (
        archive.test_client()
        .get("/search?q=31188602", headers={"HX-Request": "true"})
        .get_data(as_text=True)
    )
    assert "report on a detainee" in body


def test_tags_and_places_read_in_arabic_while_the_filter_value_stays_english(archive):
    with archive.test_request_context("/search?lang=ar"):
        archive.preprocess_request()
        options = _facet_options(_get_facets(get_db(), None, [], [], None, None))

    assert "Security Report" in options["all_labels"]
    assert options["facet_names"]["Security Report"] == "تقرير أمني"
    assert options["facet_names"]["Idleb"] == "إدلب"
    assert options["facet_names"]["Sidnaya Prison"] == "سجن صيدنايا"


def test_the_english_page_carries_no_translated_names(archive):
    with archive.test_request_context("/search"):
        archive.preprocess_request()
        options = _facet_options(_get_facets(get_db(), None, [], [], None, None))
    assert options["facet_names"] == {}


def test_a_card_tag_reads_in_arabic(archive):
    with archive.test_request_context("/search?lang=ar"):
        archive.preprocess_request()
        labels = _get_document_labels(get_db(), [31188602])
    assert "تقرير أمني" in [label["title"] for label in labels[31188602]]


def test_a_tag_with_no_arabic_title_keeps_its_english_name():
    # Half a translated name would read worse than the English one.
    names = display_titles_ar(
        {
            "Content, Document, Security Report": "المحتوى، وثيقة، تقرير أمني",
            "Content, Document, Medical Report": None,
            # Translated to a different shape, so the segments no longer line up.
            "Content, Document, Arrest Order": "أمر توقيف",
        }
    )
    assert names["Content, Document, Security Report"] == "تقرير أمني"
    assert names["Content, Document, Medical Report"] is None
    assert names["Content, Document, Arrest Order"] is None


def test_a_party_tag_keeps_its_family_in_arabic_too():
    names = display_titles_ar(
        {
            "Alleged Perpetrator, Affiliation, Armed Forces": (
                "الفاعل المزعوم، الانتماء، القوات المسلحة"
            ),
            "Injured Party, Affiliation, Armed Forces": (
                "الطرف المتضرر، الانتماء، القوات المسلحة"
            ),
        }
    )
    assert names["Alleged Perpetrator, Affiliation, Armed Forces"] == (
        "الفاعل المزعوم: القوات المسلحة"
    )
    assert names["Injured Party, Affiliation, Armed Forces"] == (
        "الطرف المتضرر: القوات المسلحة"
    )
