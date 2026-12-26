# Source inbox

Open **Source inbox** in the workspace. Pick a use and a destination before selecting a file. For an ordinary manuscript, use **Import a manuscript** in the library and confirm **Preview as manuscript**. A ZIP dropped there cannot restore a book. Use the separate restore control for backups.

| Use | Owner | Boundary |
| --- | --- | --- |
| Library candidate | Universe | Pending review. No release, facts or book links change. |
| Book research | Book | Includes fan compilations. No automatic knowledge or style updates. |
| Private reading | Book | The only destination for fanfiction. No extraction, quotes, embedding or style grants. |
| Voice sample | Book | Identify the author and selected spans of original work. Style use needs separate permission. |

Register an individual item or use **Register multiple files** for a group with a common edition and revision. Enter an edition, revision and locator, including page order where relevant. Use an explicit unknown value when necessary. For a new revision, choose the earlier receipt in the same destination. Each revision has its own permissions and remains registered until removed. An earlier receipt ID can remain in history after its removal.

## Storage choices

- **Reference only** stores your citation. Add one HTTP(S) URL without credentials if useful. Avoid private tokens in URLs. No site is contacted. No work, content permissions or file bytes are needed.
- **Managed copy** requires permission to retain the file. The browser computes SHA-256 locally on localhost or HTTPS. Preview sends metadata and the fingerprint. Confirmation checks the selected file and stores its exact bytes in the workspace database. The limit is 25 MiB per file.
- **External file** requires inspection permission. Set `NOVEL_OS_SOURCE_ROOT` on the server to a dedicated, trusted source folder outside the studio data directory. Leave it unset to disable external files. Enter a relative path such as `guides/edition-2.pdf`. Use forward slashes and regular files without links. Preview and confirmation read at most 25 MiB plus one byte to verify the file. **Check location** reports available, missing or changed. For a moved file, supply its new relative path and use **Verify and relink**. Only an exact match relinks. Register changed content separately.

Preview checks for the same content, URL or manual citation within that purpose and owner. Cancel discards the proposed registration. A changed preview requires fresh review. Confirmation returns a receipt. Permission flags record permitted operations only. Registration never fetches, parses, indexes, sends to a provider or approves claims.

## Process selected sources

Registration and extraction are separate actions. Use **Library candidate** or **Book research** and grant extraction rights before registration. Review the rights on older receipts and register a separate authorized use if necessary. A reference-only item previews the recorded citation. Private reading and voice permissions cannot authorize extraction.

**Register multiple files** accepts up to 20 files with the same owner, purpose, edition, revision and retention and extraction rights. Each filename supplies the title and locator. These are classified as Other. Use individual registration for different permissions, precise family labels, authorship or page references. Review possible duplicates before uploading. Repeated bytes within the selection are skipped. Finish registration with **Done**, then select the receipts to process.

**Process selected** works through up to 20 receipts in order. You can stop after the current item. **Retry failed** leaves successful previews alone. Leaving the screen stops the queue after the current request. Reopen the inbox to select unfinished items. Managed and approved wiki previews survive reload and are unique per receipt. External previews are transient and recheck the original fingerprint every time. Removing the receipt also removes its saved preview.

| Input | Review behavior |
| --- | --- |
| TXT, Markdown, DOCX, EPUB | Existing chapter readers return titles, text and warnings without creating a book. |
| PDF | Page order, page thumbnails and available text. Pages without text are flagged for OCR. Check mixed pages visually. |
| PNG, JPEG, WebP, BMP, single-frame TIFF | Image preview with a visual review flag. |
| CBZ, CBR | Natural filename order and individual page thumbnails. Compressed RAR members may require UnRAR, 7-Zip or bsdtar on the server PATH. Use single-volume unencrypted archives. |
| UTF-8 CSV and TSV, XLSX | Row and cell coordinates, header and footnote rows, units and number formats. Formulas remain text. No macros, formula calculation, spreadsheet comments or layout reproduction. |
| Wiki revision | Choose Wiki and Wiki revision storage, grant fetch, retention and extraction, and specify a numeric revision with a matching permanent HTTPS link such as `https://example.org/wiki/Guide?oldid=42`. An optional title query parameter is supported. Confirm the host before capture. |

Wiki capture checks robots rules and public addresses, requests one static HTML page without following redirects, and checks its permanent revision marker. It stores readable text and a content fingerprint. A missing or mismatched marker, access failure, response over 2 MiB or more than 500,000 extracted characters blocks capture. Ordinary URL registration makes no requests. No crawling, scripting, translation, OCR, AI interpretation, indexing or canon approval occurs.

Install the updated server requirements in the target environment before rollout. File decoders run in separate processes with a 30-second timeout, a 512 MiB resident memory watchdog and a 3 MiB preview ceiling. Archives allow 1,500 entries and 96 MiB declared decompressed size. PDFs and comics support up to 300 pages. Split large tables at 2,000 rows, 256 columns or 20,000 cells. Keep units and notes with their rows.

## Recovery and privacy

The studio owner can choose different books. Linked books, beta readers, public media, model prompts and portable book exports receive no source inventory. Reusing a file requires its own registration for each use. Managed bytes are shared internally by fingerprint. Removing a receipt permanently revokes that use. The last managed grant removes the database copy. External originals and existing backups stay intact.

Recycling a book hides its receipts and keeps their grants for recovery. Permanent book purge removes them. Encrypted workspace backups include the receipts and managed bytes within the existing 64 MiB rehearsal ceiling. Larger workspaces need an offline database backup. Back up external originals separately and recheck paths after moving a workspace.

Migration `f138c427e30a` adds two local tables. Migration `1c97e310d922` adds the private preview table. Rehearse on a copy before starting the updated server against live data. Downgrade refuses to discard registered sources. Restore a verified pre-upgrade backup for rollback.
