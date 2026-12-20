# Manifold Design Studio cavity library, version 1

Libraries are UTF-8 JSON documents with an original, explicit geometry format.
No external database, installer, or vendor runtime is required. A file can be
loaded in the cavity-library dialog, edited through **New definition**, and
exported to a separate file without modifying the bundled starter library.

The stable serialized format identifier remains `manifold-studio.cavity-library` across changes to the application's display name.

```json
{
  "format": "manifold-studio.cavity-library",
  "version": 1,
  "name": "My workshop definitions",
  "entries": [
    {
      "id": "my-workshop:example",
      "name": "Original stepped example",
      "manufacturer": "My workshop",
      "category": "Custom Cavity",
      "units": "mm",
      "geometry": {
        "kind": "parametric",
        "segments": [
          {"diameter": 16, "length": 5},
          {"diameter": 10, "length": 12},
          {"diameter": 10, "end_diameter": 0, "length": 3}
        ]
      },
      "datum": {"origin": "mouth", "inward_axis": "+Z", "u_axis": "+X", "status": "defined"},
      "ports": [],
      "sources": [
        {"id": "author:user", "title": "User-authored definition", "publisher": "User", "redistribution": "original"}
      ]
    }
  ]
}
```

Each parametric segment starts where the preceding segment ends. `length` is its
own axial length, not an accumulated depth. A segment is cylindrical when
`end_diameter` is absent or null; otherwise it is a straight-sided frustum, with
zero end diameter allowed for a tip. Shoulder diameter changes between segments
are explicit. No drill angle, implied tip length, hidden shoulder offset, unit
expression, or formula is inferred. All segment values use the entry's `units`,
either `mm` or `inch`; inch geometry converts to project millimetres once using
exactly 25.4 mm per inch.

The canonical local frame has its origin at the entry mouth, +Z into the block,
and +X across the selected face. The placement workflow maps this frame onto the
chosen block face. A datum's `status` can be `defined` or `review-required`.
Parametric entries marked for review cannot be placed automatically.

## External Sun model references

The starter file references Sun T-10A and T-11A using this geometry form:

```json
{
  "kind": "step_download",
  "provider": "sun-hydraulics",
  "code": "T-10A",
  "download_url": "https://cmsimages.sunhydraulics.com/CavityDownloads/CavityFiles/T-10A.stp",
  "source_page": "https://www.sunhydraulics.com/cavity/T-10A",
  "storage": "user-local"
}
```

These entries require a `review-required` datum. Their public source references
are not embedded STEP files or parametric approximations. Selecting one follows
the existing download and model-review workflow; the source model's units and
entry frame are inspected there. Download URLs must match the official provider
and designation. Other download providers are not supported in version 1.

The starter's published port counts are reference facts from Sun material. Port
positions and dimensions have not been transcribed, so its `ports` arrays are
empty. A count alone never creates hydraulic port regions.

## Identity, provenance, and optional ports

Entry IDs are stable, unique strings of up to 128 characters using letters,
digits, `.`, `_`, `:`, `/`, or `-`. Names, categories and manufacturer names are
display text, not identifiers. Optional `description` and finite JSON `metadata`
retain author notes without being evaluated as code.

Each source has `id`, `title`, `publisher`, and `redistribution`. The last field
is `original`, `reference-only`, `redistributable`, or `private`. Optional `url`
must be HTTPS; `accessed` and `notes` record retrieval context. `reference-only`
does not assert permission to bundle the referenced material. The starter Sun
sources carry source URLs and a 2026-11-28 access date, with partial-document
access noted explicitly. Manufacturer CAD bytes stay in the user's library.

Optional port records have a unique integer `number` from 1 to 64, `kind` equal
to `side` or `bottom`, `reference` equal to `mouth`, and axial `start`/`end` values
in the entry's units. A side port needs `end > start`; a bottom port can have a
null end. Optional fields are `name`, Boolean `verified`, and `source_id` pointing
to a source in that definition. Port metadata is currently retained for reference;
it does not by itself enable hydraulic design-rule checks or create cutter geometry.

Placed parametric features retain a detached definition snapshot and a SHA-256
of its canonical JSON in project provenance. Editing a library therefore does
not silently change geometry already placed in a project.

## Validation and writing

`CavityLibrary(path)` loads a file. `CavityLibrary.from_document(document)` creates
an in-memory library, and its `document` property returns a detached copy.
`save_library(path, document)` and `library.write(path)` validate before saving
through a temporary file and an atomic replacement. Invalid content and write
failures preserve any existing destination.

Version 1 rejects unknown structural fields, duplicate entry IDs, invalid URLs,
nonfinite values, Boolean dimensions, executable expressions, more than 50 geometry
segments, more than 64 ports, and geometry extending beyond the application's
2000 mm size/depth limit. Libraries are limited to 10,000 definitions and 8 MB;
individual definitions are limited to 128 KB. The Python validator is authoritative.
