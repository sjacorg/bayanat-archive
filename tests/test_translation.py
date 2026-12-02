"""The attached English translation, and the disclaimer only where it is earned."""

import json

import pytest

from app import create_app, get_db
from app.commands import import_archive

PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6300010000050001"
    "0d0a2db40000000049454e44ae426082"
)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    export = tmp_path / "export"
    media = export / "media"
    media.mkdir(parents=True)
    for name in ("reviewed.pdf", "machine.pdf", "scan.jpg"):
        (media / name).write_bytes(PDF)
    (media / "scanned-translation.png").write_bytes(PNG)
    docs = [
        {
            "id": 1,
            "title": "Reviewed translation",
            "translation": {
                "filename": "reviewed.pdf",
                "type": "application/pdf",
                "machine": False,
            },
        },
        {
            "id": 2,
            "title": "Machine translation",
            "translation": {
                "filename": "machine.pdf",
                "type": "application/pdf",
                "machine": True,
            },
        },
        {"id": 3, "title": "No translation"},
        {
            "id": 5,
            "title": "Scanned translation",
            "translation": {
                "filename": "scanned-translation.png",
                "type": "image/png",
                "machine": False,
            },
        },
        {
            "id": 4,
            "title": "Translation file went missing",
            "translation": {
                "filename": "absent.pdf",
                "type": "application/pdf",
                "machine": True,
            },
        },
    ]
    (export / "documents.json").write_text(json.dumps(docs))
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "a.db"))
    monkeypatch.setenv("WATERMARK", "")
    app = create_app()
    assert app.test_cli_runner().invoke(import_archive, [str(export)]).exit_code == 0
    return app


def test_the_import_records_the_file_and_whether_it_is_machine_translated(archive):
    with archive.test_request_context("/"):
        rows = {
            row["id"]: (row["translation_file"], row["translation_machine"])
            for row in get_db().execute(
                "SELECT id, translation_file, translation_machine FROM documents"
            )
        }
    assert rows[1] == ("reviewed.pdf", 0)
    assert rows[2] == ("machine.pdf", 1)
    assert rows[3] == (None, 0)


def test_a_translation_whose_file_is_missing_is_not_offered(archive):
    # Better no translation than a panel that renders an empty frame.
    with archive.test_request_context("/"):
        row = get_db().execute(
            "SELECT translation_file FROM documents WHERE id = 4"
        ).fetchone()
    assert row["translation_file"] is None


def test_the_disclaimer_shows_only_on_the_machine_translated_document(archive):
    client = archive.test_client()
    machine = client.get("/documents/2/machine-translation").get_data(as_text=True)
    reviewed = client.get("/documents/1/reviewed-translation").get_data(as_text=True)
    assert "machine translated and not reviewed" in machine
    assert "machine translated and not reviewed" not in reviewed


def test_the_translation_panel_appears_only_where_there_is_one(archive):
    client = archive.test_client()
    with_one = client.get("/documents/1/reviewed-translation").get_data(as_text=True)
    without = client.get("/documents/3/no-translation").get_data(as_text=True)
    assert 'id="translation"' in with_one
    assert "media/reviewed.pdf" in with_one
    assert 'id="translation"' not in without


def test_the_translation_is_not_counted_as_a_page(archive):
    # It is not a page of the document, so it must stay out of the page rail
    # and out of the page counter.
    body = archive.test_client().get("/documents/2/machine-translation").get_data(
        as_text=True
    )
    assert "machine.pdf" in body
    assert 'data-page="1"' not in body


def test_a_scanned_translation_renders_as_an_image_not_a_pdf(archive):
    # Some of SJAC's own translations are scans, and handing a PNG to the PDF
    # viewer produced "Could not render this PDF inline."
    body = archive.test_client().get("/documents/5/scanned-translation").get_data(
        as_text=True
    )
    assert "media/scanned-translation.png" in body
    assert "data-pdf-src=\"/static/media/scanned-translation.png" not in body
    assert "<img src=\"/static/media/scanned-translation.png" in body
