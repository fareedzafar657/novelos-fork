# Source inbox

Open **Source inbox** in the workspace. Pick a use and a destination before selecting a file. For an ordinary manuscript, use **Import a manuscript** in the library and confirm **Preview as manuscript**. A ZIP dropped there cannot restore a book. Use the separate restore control for backups.

| Use | Owner | Boundary |
| --- | --- | --- |
| Library candidate | Universe | Pending review. No release, facts or book links change. |
| Book research | Book | Includes fan compilations. No automatic knowledge or style updates. |
| [Private reading](PRIVATE-REFERENCES.md) | Book | The only destination for fanfiction. No extraction, quotes, embedding or style grants. |
| Voice sample | Book | Identify the author and selected spans of original work. Style use needs separate permission. |

Register an individual item or use **Register multiple files** for a group with a common edition and revision. Enter an edition, revision and locator, including page order where relevant. Use an explicit unknown value when necessary. For a new revision, choose the earlier receipt in the same destination. Each revision has its own permissions and remains registered until removed. An earlier receipt ID can remain in history after its removal.

## Storage choices

- **Reference only** stores your citation. Add one HTTP(S) URL without credentials if useful. Avoid private tokens in URLs. No site is contacted. No work, content permissions or file bytes are needed.
- **Managed copy** requires permission to retain the file. The browser computes SHA-256 locally on localhost or HTTPS. Preview sends metadata and the fingerprint. Confirmation checks the selected file and stores its exact bytes in the workspace database. The limit is 25 MiB per file.
- **External file** requires inspection permission. Set `NOVEL_OS_SOURCE_ROOT` on the server to a dedicated, trusted source folder outside the studio data directory. Leave it unset to disable external files. Enter a relative path such as `guides/edition-2.pdf`. Use forward slashes and regular files without links. Preview and confirmation read at most 25 MiB plus one byte to verify the file. **Check location** reports available, missing or changed. For a moved file, supply its new relative path and use **Verify and relink**. Only an exact match relinks. Register changed content separately.

Preview checks for the same content, URL or manual citation within that purpose and owner. Cancel discards the proposed registration. A changed preview requires fresh review. Confirmation returns a receipt. Repeating the same registration after a fresh preview returns the existing receipt when the owner, content, metadata and permissions match exactly. A different edition, revision or grant gets its own receipt. Permission flags record permitted operations only. Registration never fetches, parses, indexes, sends to a provider or approves claims.

## Process selected sources

Registration and extraction are separate actions. Use **Library candidate** or **Book research** and grant extraction rights before registration. Review the rights on older receipts and register a separate authorized use if necessary. A reference-only item previews the recorded citation. Private reading and voice permissions cannot authorize extraction.

**Register multiple files** accepts up to 20 files with the same owner, purpose, edition, revision and retention and extraction rights. Each filename supplies the title and locator. These are classified as Other. Use individual registration for different permissions, precise family labels, authorship or page references. Review possible duplicates before uploading. Repeated bytes within the selection are skipped. Finish registration with **Done**, then select the receipts to process.

**Process selected** works through up to 20 receipts in order. You can stop after the current item. **Retry failed** leaves successful previews alone. Leaving the screen stops the queue after the current request. Reopen the inbox to select unfinished items. Managed and approved wiki previews survive reload and are unique per receipt. External previews are transient and recheck the original fingerprint every time. Removing the receipt also removes its saved preview.

| Input | Review behavior |
| --- | --- |
| TXT, Markdown, DOCX, EPUB | Existing chapter readers return titles, text and warnings without creating a book. |
| PDF | Page order, page thumbnails and available text. Pages without text are flagged for OCR. Check mixed pages visually. |
| PNG, JPEG, WebP, BMP, single-frame TIFF | Image preview with a visual review flag. |
| CBZ, CBR | Natural filename order and individual page thumbnails. On Windows the decoder also looks for UnRAR in the standard WinRAR installation folders. Otherwise provide UnRAR, 7-Zip or bsdtar on the server PATH. Some versions of Windows tar list compressed pages but cannot read them. Use single-volume unencrypted archives. |
| UTF-8 CSV and TSV, XLSX | Row and cell coordinates, header and footnote rows, units and number formats. Formulas remain text. No macros, formula calculation, spreadsheet comments or layout reproduction. |
| Wiki revision | Choose Wiki and Wiki revision storage, grant fetch, retention and extraction, and specify a numeric revision with a matching permanent HTTPS link such as `https://example.org/wiki/Guide?oldid=42`. An optional title query parameter is supported. Confirm the host before capture. |

Wiki capture checks robots rules and public addresses, requests one static HTML page without following redirects, and checks its permanent revision marker. It stores readable text and a content fingerprint. A missing or mismatched marker, access failure, response over 2 MiB or more than 500,000 extracted characters blocks capture. Ordinary URL registration makes no requests. No crawling, scripting, translation, OCR, AI interpretation, indexing or canon approval occurs.

Install the updated server requirements in the target environment before rollout. File decoders run in separate processes with a 30-second timeout, a 512 MiB resident memory watchdog and a 3 MiB preview ceiling. Archives allow 1,500 entries and 96 MiB declared decompressed size. PDFs and comics support up to 300 pages. Split large tables at 2,000 rows, 256 columns or 20,000 cells. Keep units and notes with their rows.

## Visual review

1. Register a managed image, comic or PDF as book research or a library candidate. Approve retention and extraction. For optional model analysis, also approve **vision** on this receipt. Register an additional authorized use for older copies without that right.
2. Inspect the source, select a page, then open **Review panels**. A separate worker renders the original at up to 2,048 pixels on the longer side. It suggests panel boundaries from continuous white gutters. Select right-to-left order for manga. Check borderless art and overlapping panels by hand.
3. Select a panel or drag around a speech bubble. The box records left, top, right and bottom in thousandths of the rendered page. Set the reading order and script independently. For a sequence, link a current earlier region from the same receipt.
4. Choose local OCR, an approved model, or a manual reading. Compare versions in the history. Each version records the script, region, order, processor, confidence threshold and linked reading. Local OCR also returns text positions in crop pixels. A low score or conflicting text, attribution or translation calls for individual inspection.
5. **Reopen region** restores a reading and its box for correction. For another page, switch pages and reopen the reading there. Keep visible actions separate from inferred motives. Leave transcription, speakers and translation blank on a silent panel. Identify speakers by line and mark guesses.
6. **Save reading** appends a human version. Machine readings stay pending. Select reliable independent results to review together. A correction flags downstream readings for recheck. Relink them to the revised region before reassessing the sequence. No automatic model rerun, publication, chapter edit or canon update occurs.

### Optional processors

- Manual review and panel suggestions work without OCR packages. For English CPU OCR install the project's optional OCR extra with `python -m pip install ".[ocr]"` in the server environment. RapidOCR needs at least 768 MiB available memory for selection. Local suggestions consider available memory, installed packs, script and panel count.
- Tesseract runs from PATH with installed `eng`, `jpn` or `jpn_vert` data. Use a tight region around a vertical column. A missing engine or script remains unavailable. OCR confidence is a conservative minimum across recognized lines or words, not a calibrated probability. An empty result does not establish silence.
- For optional vision, configure a compatible loopback Ollama model or an OpenAI connection. In **Settings** open **Permissions and spending**. Choose the book for research or the studio for library candidates, then approve **vision** with an exact model ID, source permission and local billing or a fixed per-request estimate with a spending limit. The model must support image inputs and structured responses. CLI text access grants no image access.
- Each model call needs explicit confirmation. It includes only the selected crop, the previous crop if linked, script and analysis instructions. The server checks grants and spending again at dispatch. No fallback, background requests or automatic paid retries. Protected book restrictions remain in force. A fixed estimate reserves budget locally and does not guarantee provider pricing.

The visual workspace is limited to retained copies. External paths, reference-only records, private reading and voice samples cannot create saved visual analyses. History is scoped to one receipt and capped at 2,000 versions or 8 MB of serialized history. Review records follow the source through recovery and are removed with its receipt.

### Find and correct a panel reading

Search reading history within the selected receipt for a transcription, translation, speaker or visual note. Matches include earlier versions so an original spelling remains findable. Check the status before using a match. Open its page and choose **Reopen region** to recover the crop. Select **Only this region** to compare readings at the same page coordinates.

Low-confidence manual entries stay pending. Select **Keep pending** when a speaker or interpretation is unresolved. Changing a translation also marks it pending. To resolve a dispute, reopen the latest reading, verify the words and speakers against the crop, clear the pending flag and save at an appropriate confidence. Earlier readings stay in history. Correcting an upstream region flags linked readings for recheck.

Language comparisons keep the receipt, reading ID, page and crop for visual text. A pending comparison is a working alternative and does not establish a fact. Silent panels remain in visual review without creating text units.

## Recovery and privacy

The studio owner can choose different books. Linked books, beta readers, public media, model prompts and portable book exports receive no source inventory. Reusing a file requires its own registration for each use. Managed bytes are shared internally by fingerprint. Removing a receipt permanently revokes that use. The last managed grant removes the database copy. External originals and existing backups stay intact.

Recycling a book hides its receipts and keeps their grants for recovery. Permanent book purge removes them. Encrypted workspace backups include the receipts and managed bytes within the existing 64 MiB rehearsal ceiling. Larger workspaces need an offline database backup. Back up external originals separately and recheck paths after moving a workspace.

Migration `f138c427e30a` adds two local tables. Migration `1c97e310d922` adds the private preview table. Migration `26cc4a611d04` adds visual history. Rehearse on a copy before starting the updated server against live data. Downgrade refuses to discard registered sources. Restore a verified pre-upgrade backup for rollback.
