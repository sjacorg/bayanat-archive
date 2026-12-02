import json
import os
import shutil

import click
import pymupdf
from flask import current_app
from flask.cli import with_appcontext
from slugify import slugify

from app.database import build_fts, init_db
from app.labels import (
    AmbiguousLabels,
    assert_unique,
    display_titles,
    display_titles_ar,
)
from app.watermark import load_watermark, watermark_file

# Child tables keyed by document_id, cleared before re-inserting a document in append mode.
CHILD_TABLES = (
    "document_labels",
    "document_locations",
    "document_sources",
    "document_publications",
    "document_events",
    "document_geo_locations",
    "media",
    "document_relations",
)


THUMBNAIL_WIDTH = 720  # search card is ~330px wide; 2x for dense screens

# The event Bayanat records for when a document was written.
ISSUE_EVENT_TYPE = "Document Issued"


def document_date(doc):
    """The date a document carries, and which field it was read from.

    Bayanat's `publish_date` is when SJAC filed the bulletin, not when the
    document was written. Where a document has both, the two never agree:
    filing dates cluster in 2014 and 2015 down to the minute, while the issue
    dates run 2011 to 2014 and match the documents' own numbering. So the
    "Document Issued" event is the document's date, and `publish_date` is a
    fallback shown as what it is, a filing date, rather than passed off as the
    document's own.
    """
    for event in doc.get("events") or []:
        if (event.get("type") or "").strip() == ISSUE_EVENT_TYPE:
            issued = event.get("from_date") or event.get("to_date")
            if issued:
                return issued, "issued"
    filed = doc.get("publish_date")
    return (filed, "recorded") if filed else (None, None)


def _pdf_thumbnail(pdf_path, thumb_path):
    """Render page one of a PDF as the JPEG shown on search cards."""
    try:
        with pymupdf.open(pdf_path) as pdf:
            page = pdf[0]
            zoom = THUMBNAIL_WIDTH / page.rect.width
            page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(
                thumb_path, jpg_quality=80
            )
    except (pymupdf.FileDataError, pymupdf.EmptyFileError, IndexError) as error:
        click.echo(f"  Warning: no thumbnail for {os.path.basename(pdf_path)}: {error}")
        return False
    return True


def _purge_document(conn, doc_id):
    """Remove a document and its child rows so it can be re-inserted cleanly."""
    for table in CHILD_TABLES:
        conn.execute(f"DELETE FROM {table} WHERE document_id = ?", (doc_id,))
    conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))


@click.command("import-archive")
@click.argument("export_dir", type=click.Path(exists=True))
@click.option(
    "--append",
    is_flag=True,
    help="Add or update documents in place instead of rebuilding. "
    "Does not remove documents that are absent from this export.",
)
@with_appcontext
def import_archive(export_dir, append):
    """Import documents from a Bayanat export directory.

    Default mode rebuilds the archive from scratch, so removals in the source are
    reflected. Use --append to add/update without wiping existing documents.
    """
    json_path = os.path.join(export_dir, "documents.json")
    media_src = os.path.join(export_dir, "media")

    if not os.path.exists(json_path):
        raise click.ClickException(f"documents.json not found in {export_dir}")

    with open(json_path) as f:
        documents = json.load(f)

    if not isinstance(documents, list):
        raise click.ClickException("documents.json must be a JSON array")

    # Load before the rebuild drops the DB, so a bad watermark config fails safely.
    mark = load_watermark()

    db_path = os.environ.get("DATABASE_PATH", "data/archive.db")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)

    # Rebuild mode drops the DB first; append keeps it and upserts per document.
    if not append and os.path.exists(db_path):
        os.remove(db_path)

    conn = init_db(db_path)
    media_dest = os.path.join(current_app.root_path, "static", "media")
    os.makedirs(os.path.join(media_dest, "thumbs"), exist_ok=True)

    media_count = 0
    relation_count = 0

    # Resolved once over the whole export, since a shared leaf is only visible
    # with every label in hand. The name is the filter value in the URL, so a
    # clash fails the import rather than quietly merging two tags.
    label_display = display_titles(
        label["title"]
        for doc in documents
        for key in ("labels", "verified_labels")
        for label in doc.get(key, [])
    )
    try:
        assert_unique(label_display)
    except AmbiguousLabels as clash:
        raise click.ClickException(str(clash)) from clash

    # Arabic names are a second rendering of the same decisions, so they are
    # resolved from the same full set of paths rather than per document.
    label_display_ar = display_titles_ar(
        {
            (label["title"] or "").strip(): label.get("title_ar")
            for doc in documents
            for key in ("labels", "verified_labels")
            for label in doc.get(key, [])
        }
    )

    for doc in documents:
        doc_id = doc["id"]

        # In append mode, replace any existing copy of this document before inserting.
        if append:
            _purge_document(conn, doc_id)

        title = doc.get("title", "")
        slug = slugify(title) or f"document-{doc_id}"

        # Aggregate OCR text and translations from media
        ocr_parts = []
        translation_parts = []
        for m in doc.get("media", []):
            ext = m.get("extraction")
            if ext:
                if ext.get("original_text"):
                    ocr_parts.append(ext["original_text"])
                if ext.get("text"):
                    translation_parts.append(ext["text"])

        ocr_text = "\n".join(ocr_parts) if ocr_parts else None
        translation_text = "\n".join(translation_parts) if translation_parts else None

        translation = doc.get("translation") or {}

        conn.execute(
            """INSERT INTO documents
               (id, title, title_ar, slug, description, public_description,
                public_description_ar, source_link,
                publish_date, documentation_date, document_date,
                document_date_source, ocr_text, translation,
                translation_file, translation_type, translation_machine, ref)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                doc_id,
                title,
                doc.get("title_ar"),
                slug,
                None,  # internal description is never published
                doc.get("public_description"),
                doc.get("public_description_ar"),
                doc.get("source_link"),
                doc.get("publish_date"),
                doc.get("documentation_date"),
                *document_date(doc),
                ocr_text,
                translation_text,
                translation.get("filename"),
                translation.get("type"),
                1 if translation.get("machine") else 0,
                str(doc_id),
            ),
        )

        # Labels (both regular and verified)
        for label in doc.get("labels", []):
            conn.execute(
                """INSERT INTO document_labels
                   (document_id, label_id, title, title_ar, display_title,
                    display_title_ar, verified)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    label["id"],
                    label["title"],
                    label.get("title_ar"),
                    label_display.get((label["title"] or "").strip()),
                    label_display_ar.get((label["title"] or "").strip()),
                    0,
                ),
            )
        for label in doc.get("verified_labels", []):
            conn.execute(
                """INSERT INTO document_labels
                   (document_id, label_id, title, title_ar, display_title,
                    display_title_ar, verified)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    label["id"],
                    label["title"],
                    label.get("title_ar"),
                    label_display.get((label["title"] or "").strip()),
                    label_display_ar.get((label["title"] or "").strip()),
                    1,
                ),
            )

        # Locations
        for loc in doc.get("locations", []):
            conn.execute(
                """INSERT INTO document_locations
                   (document_id, location_id, title, title_ar, lat, lng,
                    location_type, country, full_location, full_location_ar)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    loc["id"],
                    loc["title"],
                    loc.get("title_ar"),
                    loc.get("lat"),
                    loc.get("lng"),
                    loc.get("location_type"),
                    loc.get("country"),
                    loc.get("full_location"),
                    loc.get("full_location_ar"),
                ),
            )

        # Geo locations
        for geo in doc.get("geo_locations", []):
            conn.execute(
                """INSERT INTO document_geo_locations
                   (document_id, geo_location_id, title, lat, lng, type)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    geo["id"],
                    geo.get("title"),
                    geo.get("lat"),
                    geo.get("lng"),
                    geo.get("type"),
                ),
            )

        # Sources
        for src in doc.get("sources", []):
            conn.execute(
                """INSERT INTO document_sources
                   (document_id, source_id, title, title_ar)
                   VALUES (?, ?, ?, ?)""",
                (doc_id, src["id"], src["title"], src.get("title_ar")),
            )

        # SJAC publications that use this document
        for url in doc.get("publication_links") or []:
            conn.execute(
                "INSERT INTO document_publications (document_id, url) VALUES (?, ?)",
                (doc_id, url),
            )

        # Events
        for evt in doc.get("events", []):
            conn.execute(
                """INSERT INTO document_events
                   (document_id, event_id, title, title_ar, event_type,
                    from_date, to_date, location)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    evt["id"],
                    evt["title"],
                    evt.get("title_ar"),
                    evt.get("type"),
                    evt.get("from_date"),
                    evt.get("to_date"),
                    evt.get("location"),
                ),
            )

        # Media
        for m in doc.get("media", []):
            ext = m.get("extraction")
            media_row = conn.execute(
                """INSERT INTO media
                   (document_id, media_id, filename, media_type, title, title_ar,
                    ocr_text, original_text, confidence, language)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    m["id"],
                    m["filename"],
                    m.get("type"),
                    m.get("title"),
                    m.get("title_ar"),
                    ext.get("text") if ext else None,
                    ext.get("original_text") if ext else None,
                    ext.get("confidence") if ext else None,
                    ext.get("language") if ext else None,
                ),
            )

            # Copy media file, skipping files already present (avoids S3 re-downloads).
            # ponytail: a changed watermark only applies after static/media is cleared
            src_file = os.path.join(media_src, m["filename"])
            dest_file = os.path.join(media_dest, m["filename"])
            if os.path.exists(dest_file):
                pass
            elif os.path.exists(src_file):
                if mark is None or not watermark_file(src_file, dest_file, mark):
                    shutil.copy2(src_file, dest_file)
                media_count += 1
            else:
                click.echo(f"  Warning: media file not found: {m['filename']}")

            # Rendered from the published copy, so the thumbnail carries the watermark.
            if m.get("type") == "application/pdf" and os.path.exists(dest_file):
                thumbnail = f"thumbs/{m['filename']}.jpg"
                thumb_file = os.path.join(media_dest, thumbnail)
                if os.path.exists(thumb_file) or _pdf_thumbnail(dest_file, thumb_file):
                    conn.execute(
                        "UPDATE media SET thumbnail = ? WHERE id = ?",
                        (thumbnail, media_row.lastrowid),
                    )

        # The translation is published like any other page, so it carries the
        # watermark too. It is not part of the page sequence, so it has no
        # media row and no thumbnail.
        if translation.get("filename"):
            src_file = os.path.join(media_src, translation["filename"])
            dest_file = os.path.join(media_dest, translation["filename"])
            if os.path.exists(dest_file):
                pass
            elif os.path.exists(src_file):
                if mark is None or not watermark_file(src_file, dest_file, mark):
                    shutil.copy2(src_file, dest_file)
                media_count += 1
            else:
                click.echo(f"  Warning: translation file not found: {translation['filename']}")
                conn.execute(
                    "UPDATE documents SET translation_file = NULL WHERE id = ?", (doc_id,)
                )

        # Relations
        for rel in doc.get("related_bulletins", []):
            related_as = rel.get("related_as")
            if isinstance(related_as, list):
                related_as = ",".join(str(x) for x in related_as)
            conn.execute(
                """INSERT INTO document_relations
                   (document_id, related_id, related_type, title, title_ar, related_as)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    rel["id"],
                    "bulletin",
                    rel.get("title"),
                    rel.get("title_ar"),
                    str(related_as) if related_as is not None else None,
                ),
            )
            relation_count += 1

        for rel in doc.get("related_actors", []):
            related_as = rel.get("related_as")
            if isinstance(related_as, list):
                related_as = ",".join(str(x) for x in related_as)
            conn.execute(
                """INSERT INTO document_relations
                   (document_id, related_id, related_type, title, name, related_as)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    rel["id"],
                    "actor",
                    rel.get("type"),
                    rel.get("name"),
                    str(related_as) if related_as is not None else None,
                ),
            )
            relation_count += 1

        for rel in doc.get("related_incidents", []):
            related_as = rel.get("related_as")
            if isinstance(related_as, list):
                related_as = ",".join(str(x) for x in related_as)
            conn.execute(
                """INSERT INTO document_relations
                   (document_id, related_id, related_type, title, title_ar, related_as)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    rel["id"],
                    "incident",
                    rel.get("title"),
                    rel.get("title_ar"),
                    str(related_as) if related_as is not None else None,
                ),
            )
            relation_count += 1

    conn.commit()

    # Build FTS index
    build_fts(conn)

    # Summary
    fts_count = conn.execute("SELECT COUNT(*) FROM documents_fts").fetchone()[0]
    conn.close()

    click.echo(
        f"Imported {len(documents)} documents ({'append' if append else 'rebuild'} mode)"
    )
    click.echo(f"  Media files copied: {media_count}")
    click.echo(f"  Relations: {relation_count}")
    click.echo(f"  FTS index rows: {fts_count}")
