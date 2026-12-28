# Plan: anonymized copy in the original format

**Goal:** for every document, besides `documento_NN.txt`, write `documento_NN.<same extension>`: the same file, looking the same, with every personal data item replaced by its label (`[PERSONA_7]`, `[DNI_3]`…). A person can then open the original and the copy side by side and check the work.

**What stays the same:** the `.txt` files and `caso_completo.txt`, which are what gets pasted into the AI, the labels table, the restore step, and the detection itself (rules + GLiNER + Qwen).

Status: proposal, nothing built yet.

---

## 1. Feasibility, by format

| Format | Layout kept? | Difficulty | Main risk |
|---|---|---|---|
| PDF with a text layer (payslips, work history reports, AEAT forms) | Yes, it looks identical | Medium | Text whose font gives garbled characters when extracted. Scans with a hidden OCR text layer. |
| Excel `.xlsx/.xlsm` | Yes, fully | Low–medium | Personal data in places other than cells (comments, pivot caches, sheet names…). |
| Word `.docx` | Yes | Medium | Names split across formatting runs; deleted text kept by tracked changes. |
| Scanned PDF pages, photos | Partly | High | The OCR we use (Qwen) does not say *where* each word is. Handwriting. |
| `.txt/.csv/.md` | Already works | – | – |

## 2. The piece every format shares

### 2.1 `Registry.spans(text)` (core.py)

Today `Registry.apply(text)` finds the matches and builds the new string in one step. Split it in two:

- `spans(text) -> [(start, end, placeholder)]`, with the overlaps already resolved exactly as now.
- `apply(text)`, rebuilt on top of `spans`, behaving exactly as today. The existing tests prove it.

`fold()` keeps the length (one character in, one character out), so positions in the folded text are the same as in the original. That is what lets each format map a match back to "this run in this paragraph" or "these characters at these coordinates on page 3".

### 2.2 Replacing text across runs (shared by Word and Excel)

In both formats one visible text is often split into pieces with their own formatting: `<r><t>PEREZ</t></r><r><t> GARCIA</t></r>`. The shared helper works on one logical unit (a paragraph, a cell, a comment):

1. Join the text nodes, keeping where each one starts.
2. `spans()` on the joined text.
3. For each span, put the label in the node where the span starts (so it keeps that node's formatting) and remove the rest of the span's characters from that node and the following ones.

### 2.3 Detection must see everything the copy will contain

Today extraction ignores parts of Word and Excel files: headers and footers, comments, text boxes, footnotes. That was harmless while only the `.txt` was shared, because what the extractor didn't read wasn't in the output either. With a native copy, anything detection didn't see stays in the file. So extraction must read **the same parts the writer will touch**, and both must come from one list per format (a single function lists the parts, used by reading, writing and checking).

Side effect: the `.txt` gets more complete (for example a Word header with the company name now appears and gets anonymized). Rerun `tools/evaluate.py` against the private answer key to confirm detection doesn't get worse.

### 2.4 The final check (most important)

After writing each native copy, a **separate** function (it must not reuse the writer's code) opens the result and:

1. Reads all its text, including metadata and the hidden parts listed for each format below.
2. Runs the registry's patterns on it: there must be **zero** matches.
3. Looks for each original value from the table (after `fold`/`alnum`), the same way `evaluate.py` does: there must be **zero**.
4. Runs `detect_regex` (DNI, NIE, CIF, IBAN, email) as `check_output` already does, and turns any hit into a warning.
5. Checks the structure: same number of pages or sheets as the original.

**If check 2 or 3 fails, the copy is not saved in `salida/`.** `salida/` is what can be shared, and a file that failed must never be there. `REVISAR.txt` explains which document has no copy and why. The `.txt` is still saved as it is today.

## 3. PDF (phase 1)

**Text pages:**

1. `page.get_text("rawdict")` gives each character with its box. Build the page text with an index from each character to its box. Spaces go between words, `\n` between lines.
2. `reg.spans()` on that text. For each span, join the boxes of its characters **line by line** (a name split over two lines becomes two rectangles).
3. `page.add_redact_annot(rect, text=label, fill=…)`, with the font size reduced so the label fits in the rectangle (minimum about 5 pt).
4. `page.apply_redactions(images=PIXELS, graphics=NONE)`: removes the text **for real**, blanks any image pixels under it, and keeps the table lines.
5. Before redacting: `doc.bake()`, so form fields and annotations become part of the page and get redacted too. After: `doc.scrub()` (metadata, XMP, attached files, links, JavaScript, thumbnails), clear the table of contents, and save with `garbage=4, clean=True, deflate=True`. **Never an incremental save**, which would keep the old text inside the file.

**Special cases:**

- **Scans with a hidden text layer** (a "searchable" PDF: one full-page image plus invisible text): the redaction blanks the image pixels under the rectangle, which works if the text layer lines up with the image. The tool can't confirm that it does, so these pages get a warning in `REVISAR.txt`: "scanned page with a text layer: check it visually".
- **Garbled text** (fonts without a proper character map): extraction returns nonsense, the name isn't found, and the check also passes because it reads the same nonsense. Detect it with the share of letters versus odd characters and Unicode private-use characters. If the page looks garbled, treat it as a scan.
- **Scanned pages without text** (until phase 5): in the copy, cover the whole page with a grey box saying "Página escaneada: no anonimizada en este formato, ver documento_NN.txt", so the page count still matches.
- **Pictures inside a text page** (logos, a photo of an ID card): no text to detect. Warn when a page contains pictures larger than a minimum size.

## 4. Excel (phase 2)

Edit the XML inside the zip directly, not with `openpyxl`: `openpyxl` drops charts, images and some other parts when it saves. Every other part is copied byte for byte.

Parts to process:

- `xl/sharedStrings.xml` (including rich-text runs, via 2.2) and inline strings `<is>` in `xl/worksheets/sheet*.xml`.
- Cached formula values `<v>` with `t="str"`: anonymize them. Also set the file to recalculate when opened (`fullCalcOnLoad`).
- Formulas with literal text (`="PEREZ GARCIA"`): anonymize the text in quotes.
- `headerFooter` in each sheet, `xl/comments*.xml`, `xl/threadedComments/*`, `xl/persons/*` (comment authors).
- `xl/pivotCache/pivotCacheRecords*.xml` and `pivotCacheDefinition` (they hold **a copy of the data**).
- `xl/drawings/*` (text in shapes), `definedNames`, data validations with lists, hyperlinks (`mailto:` in `_rels`).
- `docProps/core.xml`, `app.xml`, `custom.xml`: clear the author, last modified by, company and title.
- **Sheet names:** renaming a sheet breaks the formulas that point to it. If a sheet name has personal data, the copy is not saved and a warning explains why (rare).
- Hidden sheets, rows and columns: processed like the rest, and the check reads them too.
- External links (`externalLinks/`): remove them.

Old `.xls` files aren't supported today and stay unsupported.

## 5. Word (phase 3)

Also at XML level:

- `word/document.xml`, `header*.xml`, `footer*.xml`, `footnotes.xml`, `endnotes.xml`, `comments*.xml`, text boxes (`w:txbxContent`, which are nested paragraphs), `glossary/`.
- **Tracked changes:** accept them all. Remove `w:del` together with its `w:delText` (deleted text is still stored in the file), and unwrap `w:ins`.
- Fields: `w:instrText` (MERGEFIELD, HYPERLINK) and links in `_rels` (`mailto:`).
- `customXml/` (data bound to content controls) and `docProps/*`.
- Embedded pictures and OLE objects: warn about them, as in PDF.

## 6. Scans and photos (phase 5, needs a test first)

We need an OCR that gives **word positions**, used only to *find where* things are. The text still comes from Qwen, which reads better. Options to compare on the real test scans:

| Option | Pros | Cons |
|---|---|---|
| Windows built-in OCR (`Windows.Media.Ocr`) | Nothing to install on the target laptop, gives word boxes | Windows only (can't test it on the Mac), weak on handwriting |
| RapidOCR (ONNX, latin model) | `pip install`, works on Windows and Mac | One more model to download, needs its Spanish quality checked |
| Tesseract | Well known | Separate install on Windows, weak on handwriting |
| Qwen asked for coordinates (grounding) | No new tool | Not confirmed that qwen3.5:9b does it reliably through Ollama |

Matching: compare the box-OCR text with the table's original values using fuzzy matching (`rapidfuzz`, already used by `evaluate.py`), because the two OCRs make different mistakes. Covered areas get an opaque box with the label.

**Bar to ship it:** coverage of at least 99 % of the scanned items in the private answer key. Below that, scans keep the grey box from phase 1. Handwritten pages will always carry a "check by hand" warning.

## 7. App and command (phase 4)

- `Settings.copia_formato: bool = True`, with an option in the app: "Crear también una copia con el formato original".
- In the case view: one row per document, with "Ver texto" and "Abrir copia" buttons. Also an "Abrir original" button so both can be compared side by side. The app is local, so it can open the original without it leaving the computer.
- `--json` in the command: add `copias: [...]` and `sin_copia: [...]` with the reason. Update `--help` and `SKILL.md`: the copies in `salida/` can be read; the originals still cannot.
- Downloading the case (`descargar`) includes the copies.
- README: explain the copy and its limits (scans, pictures).

## 8. Tests

- **Automatic** (`tests/`), with synthetic documents generated by the test itself and only invented data (PEREZ GARCIA, LUCIA / 12345678Z):
  - PDF: a table, a name split over two lines, a DNI inside a longer word (`DNI:12345678Z`), a filled form field, an author in the metadata, a scanned page.
  - Excel: rich text, a comment, a header, a pivot cache, a formula with literal text, bold and column widths that must stay the same.
  - Word: a name split across runs, a header, tracked changes with the name deleted, a comment, a `mailto:`, a text box.
  - Each one asserts: the check passes, the labels are present, the formatting is kept, and the original values appear **in no byte of the file** (unzip it and search it).
- **With the real documents** (never in the repo): extend `tools/evaluate.py` with `--copias` to measure leaks in the native copies against `gold.json`, the same way it does for the `.txt`. The bar is no worse than the `.txt`.
- **By hand:** open some of the generated copies to look at them, especially payslips (several columns) and AEAT forms.

## 9. Order and size

| Phase | What | Estimate |
|---|---|---|
| 0 | `Registry.spans`, part lists for each format, extraction of all parts, rerun the evaluation | ½ day |
| 1 | Native PDF + the check + grey box for scans | 1–1½ days |
| 2 | Excel | 1 day |
| 3 | Word | 1–1½ days |
| 4 | App, command, README | ½ day |
| 5 | Scans: test the options (½–1 day), then build if it meets the bar (1–2 days) | 1½–3 days |

Phases 0–1 alone already fix the payslip case.

## 10. Decisions for you

1. **What the replaced text looks like:** a light yellow background behind the label (easy to spot when checking; recommended) or white, as if the label had always been there?
2. **Scanned pages in phase 1:** a grey box with a notice (recommended), or no copy at all for documents that have any scanned page?
3. **Word tracked changes:** accept them all in the copy (recommended), or skip the copy when there are any?
4. **A copy that fails the check:** skip it and warn (recommended), or keep it in `privado/` so you can look at why it failed?
