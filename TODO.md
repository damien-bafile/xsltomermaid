# TODO

Follow-ups from the diagram render/export review (post-v0.9.2). Ordered by
recommended priority. Check items off as we go.

---

## 1. Add CI that runs the test suite  ·  high value / low effort
- [x] Done — `.github/workflows/test.yml` runs the full suite (incl. WebEngine
  render tests) on ubuntu-22.04 for push/PR. Merged in #36.

**Why:** GitHub Actions only builds the Windows exe and releases
(`.github/workflows/build-windows.yml`, `release.yml`) — nothing runs `pytest`.
The 67 tests run only locally, so a PR could merge with broken tests unnoticed.

**Do:** add `.github/workflows/test.yml` that runs `uv run pytest` on push/PR,
headless (`QT_QPA_PLATFORM=offscreen`) with the WebEngine/Qt system deps the
render tests need. Gate merges on it.

---

## 2. Replace QtSvg rasterisation with QWebEngine native PDF/PNG  ·  DEFERRED
- [ ] Done — **deferred** (revisit only if a new QtSvg quirk bites)

**Why (original):** we've patched three QtSvg-vs-CSS bugs (`hsl()` label-box
fill, `dominant-baseline`, `width="100%"`) with JS workarounds in
`diagram_view.py::current_svg`. QWebEngine already renders the page correctly.

**Spike outcome (2026-09):** `QWebEnginePage.printToPdf()` + `QtPdf.QPdfDocument`
raster **works** — a spike produced a single, correctly-sized page rendering
identically to the live view (correct colours, centred text, no workarounds).
But it surfaced real costs that made it net-negative for now:
  - **Transparent-background PNG would regress** — a PDF page has no alpha, so
    output is always opaque. The QtSvg path supports the export's transparent
    background option.
  - **Pagination must be forced** — even a 4-table diagram paginated into 2
    pages and ignored the custom page size until an injected
    `@page{size…;margin:0}` fixed it; needs per-size testing (diagrams reach
    6500px+ tall).
  - **DOM-mutation hazard** — `current_svg()` mutates the live DOM, so a
    `printToPdf` path would need a fresh re-render / cleanup to avoid printing
    already-mutated markup.

**Decision:** keep the QtSvg path (works, tested, CI-gated, supports transparent
bg, scales to 200 tables). **Switch to this QWebEngine approach if more QtSvg
rendering problems appear** — the spike above is the proven starting point
(`printToPdf(callback, QPageLayout)` with an injected exact-size `@page`, then
`QPdfDocument.render`).

---

## 3. Give `.drawio` a dark variant  ·  medium
- [x] Done — `schema_to_drawio(dark=...)` emits dark box fill, light font/stroke,
  and a dark page background; wired to the render theme in `export_diagram`.

**Why:** `schema_to_drawio` hardcodes `fillColor=#ffffff`, so on draw.io's dark
canvas the boxes are glaringly bright / inconsistent.

**Do:** add a `dark` parameter mirroring `schema_to_excalidraw(dark=...)` — dark
fill/stroke/text when exporting from a dark session
(`self._options_bar.render_style().theme == "dark"`).

---

## 4. Fix `current_svg` render-timeout accounting  ·  low
- [x] Done — the poll loop now measures a wall-clock deadline
  (`time.monotonic()`), so `timeout_ms` is a true cap.

**Why:** the poll loop in `diagram_view.py::current_svg` adds 150 to `elapsed`
per iteration, but each poll can block up to 2s, so the "60s" cap is really
several minutes when a render stalls.

**Do:** measure wall-clock (`time.monotonic()`) against the deadline instead of
a fixed per-iteration increment.

---

## 5. Harden the spreadsheet import  ·  medium
- [x] Done — a file that parses but yields no tables now reports *why* (each row
  needs TableName + ColumnName) instead of a bland "0 tables"; and foreign keys
  pointing at tables not in the sheet are counted and noted in the status
  (`unresolved_foreign_keys`).

**Why:** for the "someone handed me a schema" audience, malformed headers, odd
types, empty sheets, and duplicate table names should fail with clear, specific
messages rather than confusing errors or silent wrong output.

**Do:** review the import path (`excel_to_mermaid.py` read/build + `main.py`
load), add targeted validation and friendly messages. Candidate for
`/impeccable harden`.

---

## 6. Refresh PRODUCT.md  ·  low
- [ ] Done

**Why:** it still says "Current version: 0.5.1" and predates Excalidraw, the
selection tools (path tracer, add-related), and the export fixes.

**Do:** update the version and capabilities, or run `/impeccable doctor`.

---

## 7. Verify the `.svg` export live in a browser  ·  low (confidence)
- [ ] Done

**Why:** the PNG/PDF fixes were verified by rendering; the `.svg` was checked by
source/coordinates only, because external browser navigation was blocked this
session.

**Do:** open an exported `.svg` in Chrome and confirm label boxes, text
centering, and colours render correctly in a real browser.

---

## 8. More graphical features for the Mermaid chart  ·  backlog

Ideas from the December 2026 review. Ordered by recommended value; the first
three are the suggested next step.

### High value

- [ ] **Colour tables by schema / prefix / cluster, with a legend**
  Give each table header or border an accent colour by `msdyn_`, `hsl_`, `adx_`
  or map cluster. Add a small legend. Use Mermaid ER `style`/`classDef` or page
  CSS, and make sure exported SVG/PNG/PDF keeps the colours.

- [ ] **Focus mode**
  When a table is selected, dim everything outside its 1-hop (or configurable
  2-hop) neighbourhood; add a depth control and a search spotlight that calls
  out matching tables. Keeps context without hiding it.

- [ ] **More layout control**
  Add an ELK/Dagre layout-engine choice and separate `nodeSpacing` /
  `rankSpacing` controls, beyond the current compact/normal/spacious presets.
  These map onto Mermaid's ER config.

- [ ] **Relationship semantics**
  Dash nullable/optional foreign keys, mute audit/system links, offer optional
  cardinality text (`1 → many`) alongside the crow's feet, and style
  self-references differently.

- [ ] **Documentation chrome**
  Optional diagram title, subtitle and a “Source: <file> · N tables · date”
  footer; optionally a Monadelphous footer/watermark on exports. Useful when
  the diagram goes straight into a report.

### Good next tier

- [ ] **Group entities in schema/cluster boxes**
  Use Mermaid ER subgraphs to frame schema or map-cluster groups. Keep it
  optional because large groups get cramped.

- [ ] **Row display modes**
  Tint PK/FK rows, toggle zebra striping, and hide data types or notes
  independently of Keys only.

- [ ] **Legend and minimap**
  A PK/FK/UK and cardinality legend, plus a small overview for very large
  selections.

- [ ] **Collapsible tables**
  Click a table header to collapse its rows in the live view; exports stay
  expanded.

### Advanced

- [ ] **Collapse join tables**
  Turn a representable many-to-many bridge into a direct `many ↔ many`
  relationship to remove clutter.

- [ ] **Annotations**
  Sticky notes or callouts anchored to tables, saved with presets and included
  in exports.

**Mermaid limits:** ER diagrams do not support manual node dragging/pinning;
that would need a different renderer or the existing Map/Query views. ER edge
routing is also less configurable than flowcharts — spacing, colour, width and
dash can be controlled, but not full orthogonal/curved routing.

**Recommended next three:** colour by schema + legend, focus mode, and
layout/spacing controls.
