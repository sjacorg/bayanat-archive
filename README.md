# Bayanat Document Archive

Public searchable archive for human rights documents exported from Bayanat.

A lightweight, read-only portal for browsing and searching documents exported from [Bayanat](https://bayanat.org).

## Stack

Flask, SQLite (FTS5), HTMX, Alpine.js, Tailwind 4, DaisyUI 5, Caddy.

## Quick Start

```bash
git clone git@github.com:sjacorg/bayanat-archive.git && cd bayanat-archive
cp .env.example .env
uv sync
uv run flask run
```

Open http://localhost:5000. The archive will be empty until you import documents.

## Import Documents

Export from Bayanat, then import:

```bash
# In your Bayanat installation:
flask export public --label "Meta, Published" --output ./export/ \
  --exclude-label "Project-Name" \
  --exclude-label "Project-Document"

# In this repo:
uv run flask import-archive /path/to/export/
```

`--label` is the label that marks a bulletin as published, which on SJAC's
install is `Meta, Published`. Project and funder tags name the grant a
document was worked under rather than the document itself, and they sit under
no internal family, so they need excluding by name every time. The optional
`--exclude-label` leaves a label out of the exported tags, matching the full
path exactly, so it needs one flag per label. Use it for anything recording how the team works rather than what a
document says: review states, priorities, project and funder tags.

The archive refuses to show a label under `Meta`, `Priority`, `Peer Review` or
`Workflow` even if one reaches it (`app/labels.py`), because a tag like "Low
Quality" or "Needs Review" on a piece of evidence is not a mistake worth
resting on a command-line flag. Excluding them at the export is still better:
they then never leave Bayanat at all.

Dates come from the "Document Issued" event, not from `publish_date`. In Bayanat
`publish_date` is when SJAC filed the bulletin: where a document has both, the
two never agree, the filing dates cluster in 2014 and 2015 down to the minute
while the issue dates run 2011 to 2019. The import stores whichever it used in
`document_date_source`, and the archive labels the date "Issued" or "Recorded"
so a filing date is never shown as the document's own.

A result card shows one tag and counts the rest, picked by family
(`app/labels.py`) so it is the document's kind or the violation rather than
whichever sorted first alphabetically. The whole list is on the document page.

An English translation attached to the bulletin in Bayanat arrives as the
document's `translation` field, not as a page, and the document page shows it
above the scans. The media title carries the provenance: "Translation EN" for
one SJAC supplied, "Translation EN (machine)" for a machine translated one,
which is what puts the machine translation disclaimer on that document and only
that one.

The import is destructive: it rebuilds `data/archive.db` and copies media into `app/static/media/`. See `EXPORT_SCHEMA.md` for the JSON contract.

To watermark public copies, set `WATERMARK_IMAGE` (a transparent PNG). The mark runs along each page's diagonal on images and PDFs alike, and copies are written without their source metadata. Each page is solved for a consistent contrast against its own paper rather than a fixed opacity, so a white scan and a photograph end up equally legible; the mark stays SJAC white wherever that reads and flips dark only on bright scans where white cannot be seen. It also fades over ink so handwriting and stamps stay clear. `WATERMARK_OPACITY` is an optional ceiling on the solved alpha. Media already in `app/static/media/` is not reprocessed, so clear it after changing the watermark.

## Docker

```bash
docker compose up --build
```

## Project Structure

```
app/
  __init__.py              # Flask factory, SQLite (WAL), blueprint wiring
  database.py              # Schema DDL + init/build_fts helpers
  commands.py              # `flask import-archive` CLI
  labels.py                # Tag display names, internal families, card ordering
  i18n.py                  # English and Arabic strings
  watermark.py             # SJAC mark burned into published copies
  routes/
    pages.py               # /about, /feedback, /components, /health, /robots.txt, /sitemap.xml
    search.py              # / (home) + /search (FTS5, facets, pagination)
    documents.py           # /documents/<id>/<slug>
  templates/
    base.html              # Layout: header, footer, CDN includes
    search.html, about.html, document_scroll_proto.html, components.html, 404.html
    partials/              # HTMX fragments (search results, feedback, timeline)
  static/
    css/                   # archive.css (DaisyUI overrides), print.css
    js/                    # search-page.js, document-scroll-proto.js
    assets/                # logos, favicons, OG image
    media/                 # document files (populated by import)
data/
  archive.db               # SQLite database (populated by import)
Caddyfile                  # Reverse proxy + static files
Dockerfile
docker-compose.yml
EXPORT_SCHEMA.md           # JSON contract between Bayanat and this portal
```

## License

MIT
