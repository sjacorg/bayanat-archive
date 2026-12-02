from urllib.parse import urlencode

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from app import get_db

bp = Blueprint("documents", __name__)


def _reading_arabic():
    return getattr(g, "lang", "en") == "ar"


def _get_document_labels(db, document_id):
    rows = db.execute(
        """
        SELECT DISTINCT display_title AS title, display_title_ar
        FROM document_labels
        WHERE document_id = ?
          AND display_title IS NOT NULL
          AND trim(display_title) != ''
        ORDER BY title COLLATE NOCASE
        """,
        [document_id],
    ).fetchall()
    arabic = _reading_arabic()
    return [
        row["display_title_ar"] if arabic and row["display_title_ar"] else row["title"]
        for row in rows
    ]


def _get_document_locations(db, document_id):
    # The Arabic path is the same path, so it is read instead of the English one
    # rather than beside it; a row without one keeps the English path.
    column = "full_location_ar" if _reading_arabic() else "full_location"
    rows = db.execute(
        f"""
        SELECT DISTINCT coalesce(nullif(trim({column}), ''), full_location)
               AS full_location
        FROM document_locations
        WHERE document_id = ?
          AND full_location IS NOT NULL
          AND trim(full_location) != ''
        ORDER BY full_location COLLATE NOCASE
        """,
        [document_id],
    ).fetchall()
    # Location paths repeat a name per admin level ("Deir-ez-Zor, Deir-ez-Zor, Deir-ez-Zor City").
    return [
        ", ".join(
            dict.fromkeys(part.strip() for part in row["full_location"].split(","))
        )
        for row in rows
    ]


def _get_document_publications(db, document_id):
    rows = db.execute(
        "SELECT url FROM document_publications WHERE document_id = ? ORDER BY id",
        [document_id],
    ).fetchall()
    return [
        row["url"]
        for row in rows
        if row["url"].lower().startswith(("https://", "http://"))
    ]


def _get_document_sources(db, document_id):
    rows = db.execute(
        """
        SELECT DISTINCT title
        FROM document_sources
        WHERE document_id = ?
          AND title IS NOT NULL
          AND trim(title) != ''
        ORDER BY title COLLATE NOCASE
        """,
        [document_id],
    ).fetchall()
    return [row["title"] for row in rows]


def _get_document_events(db, document_id):
    return db.execute(
        """
        SELECT title, event_type, from_date, to_date, location
        FROM document_events
        WHERE document_id = ?
        ORDER BY
          CASE WHEN from_date IS NULL OR trim(from_date) = '' THEN 1 ELSE 0 END,
          from_date,
          id
        """,
        [document_id],
    ).fetchall()


def _media_summary(media_rows):
    summary = {
        "total": len(media_rows),
        "images": 0,
        "pdfs": 0,
        "videos": 0,
        "audios": 0,
        "docx": 0,
        "other": 0,
    }
    for row in media_rows:
        media_type = (row["media_type"] or "").lower()
        if media_type.startswith("image/"):
            summary["images"] += 1
        elif media_type == "application/pdf":
            summary["pdfs"] += 1
        elif media_type.startswith("video/"):
            summary["videos"] += 1
        elif media_type.startswith("audio/"):
            summary["audios"] += 1
        elif media_type in {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/msword",
        }:
            summary["docx"] += 1
        else:
            summary["other"] += 1
    return summary


def _related_count(db, document_id):
    row = db.execute(
        """
        SELECT COUNT(*) AS count
        FROM document_relations
        WHERE document_id = ?
        """,
        [document_id],
    ).fetchone()
    return row["count"] if row else 0


def _get_related_documents(db, document_id, limit=4):
    rows = db.execute(
        """
        SELECT
          d.id AS related_document_id,
          d.slug,
          d.title AS display_title,
          d.document_date,
          m.filename AS related_filename,
          m.media_type AS related_media_type
        FROM documents d
        LEFT JOIN media m
          ON m.id = (
            SELECT m2.id
            FROM media m2
            WHERE m2.document_id = d.id
            ORDER BY
              CASE WHEN lower(coalesce(m2.media_type, '')) LIKE 'image/%' THEN 0 ELSE 1 END,
              m2.id
            LIMIT 1
          )
        WHERE d.id != ?
        ORDER BY
          CASE
            WHEN d.document_date IS NULL OR trim(d.document_date) = '' THEN 1
            ELSE 0
          END,
          d.document_date DESC,
          d.id DESC
        LIMIT ?
        """,
        [document_id, limit],
    ).fetchall()

    return rows


def _get_related_records(db, document_id):
    """Documents linked to this one in Bayanat, in either direction."""
    return db.execute(
        """
        SELECT DISTINCT d.id, d.slug, d.title, d.title_ar
        FROM document_relations r
        JOIN documents d
          ON d.id = CASE WHEN r.document_id = :id THEN r.related_id ELSE r.document_id END
        WHERE :id IN (r.document_id, r.related_id)
          AND r.related_type = 'bulletin'
          AND d.id != :id
        ORDER BY d.title COLLATE NOCASE
        """,
        {"id": document_id},
    ).fetchall()


def _get_search_back_url():
    back_url = request.args.get("back", "")
    if back_url == "/search" or back_url.startswith("/search?"):
        return back_url
    return url_for("search.index")


@bp.route("/documents/<int:document_id>/<slug>")
def detail(document_id, slug):
    db = get_db()

    document = db.execute(
        """
        SELECT d.*
        FROM documents d
        WHERE d.id = ?
        """,
        [document_id],
    ).fetchone()

    if not document:
        abort(404)

    if slug != document["slug"]:
        # Keep lang: browsers cache the 301, so the cookie set on it cannot be relied on.
        params = {"lang": g.lang} if request.args.get("lang") else {}
        back_url = _get_search_back_url()
        if back_url:
            params["back"] = back_url
        query = f"?{urlencode(params)}" if params else ""
        return redirect(
            f"/documents/{document['id']}/{document['slug']}{query}",
            code=301,
        )

    media_rows = db.execute(
        """
        SELECT id, media_id, filename, media_type, title, title_ar, language, ocr_text, original_text, confidence
        FROM media
        WHERE document_id = ?
        ORDER BY id
        """,
        [document_id],
    ).fetchall()
    document_labels = _get_document_labels(db, document_id)
    document_locations = _get_document_locations(db, document_id)
    document_sources = _get_document_sources(db, document_id)
    document_publications = _get_document_publications(db, document_id)
    document_events = _get_document_events(db, document_id)
    media_summary = _media_summary(media_rows)
    related_count = _related_count(db, document_id)
    relations = _get_related_documents(db, document_id)

    metadata = {
        "date": document["document_date"],
        "department": None,
        "rights": None,
        "location": None,
    }

    return render_template(
        "document_scroll_proto.html",
        document=document,
        media_rows=media_rows,
        document_labels=document_labels,
        document_locations=document_locations,
        document_sources=document_sources,
        document_publications=document_publications,
        document_events=document_events,
        media_summary=media_summary,
        related_count=related_count,
        metadata=metadata,
        relations=relations,
        related_records=_get_related_records(db, document_id),
        back_url=_get_search_back_url(),
        canonical_url=request.url_root.rstrip("/")
        + f"/documents/{document['id']}/{document['slug']}",
    )


@bp.route("/documents/<int:document_id>/<slug>/scroll")
def detail_scroll(document_id, slug):
    """Legacy route: the scroll viewer is now the default detail view."""
    query = f"?{request.query_string.decode()}" if request.query_string else ""
    return redirect(f"/documents/{document_id}/{slug}{query}", code=301)
