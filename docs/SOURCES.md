# Source inbox

Open **Source inbox** in the workspace. Pick a use and a destination before selecting a file. For an ordinary manuscript, use **Import a manuscript** in the library and confirm **Preview as manuscript**. A ZIP dropped there cannot restore a book. Use the separate restore control for backups.

| Use | Owner | Boundary |
| --- | --- | --- |
| Library candidate | Universe | Pending review. No release, facts or book links change. |
| Book research | Book | Includes fan compilations. No automatic knowledge or style updates. |
| Private reading | Book | The only destination for fanfiction. No extraction, quotes, embedding or style grants. |
| Voice sample | Book | Identify the author and selected spans of original work. Style use needs separate permission. |

Register one item per review. Enter an edition, revision and locator, including page order where relevant. Use an explicit unknown value when necessary. For a new revision, choose the earlier receipt in the same destination. Each revision has its own permissions and remains registered until removed. An earlier receipt ID can remain in history after its removal.

## Storage choices

- **Reference only** stores your citation. Add one HTTP(S) URL without credentials if useful. Avoid private tokens in URLs. No site is contacted. No work, content permissions or file bytes are needed.
- **Managed copy** requires permission to retain the file. The browser computes SHA-256 locally on localhost or HTTPS. Preview sends metadata and the fingerprint. Confirmation checks the selected file and stores its exact bytes in the workspace database. The limit is 25 MiB per file.
- **External file** requires inspection permission. Set `NOVEL_OS_SOURCE_ROOT` on the server to a dedicated, trusted source folder outside the studio data directory. Leave it unset to disable external files. Enter a relative path such as `guides/edition-2.pdf`. Use forward slashes and regular files without links. Preview and confirmation read at most 25 MiB plus one byte to verify the file. **Check location** reports available, missing or changed. For a moved file, supply its new relative path and use **Verify and relink**. Only an exact match relinks. Register changed content separately.

Preview checks for the same content, URL or manual citation within that purpose and owner. Cancel discards the proposed registration. A changed preview requires fresh review. Confirmation returns a receipt. Permission flags record permitted operations only. Registration never fetches, parses, indexes, sends to a provider or approves claims.

## Recovery and privacy

The studio owner can choose different books. Linked books, beta readers, public media, model prompts and portable book exports receive no source inventory. Reusing a file requires its own registration for each use. Managed bytes are shared internally by fingerprint. Removing a receipt permanently revokes that use. The last managed grant removes the database copy. External originals and existing backups stay intact.

Recycling a book hides its receipts and keeps their grants for recovery. Permanent book purge removes them. Encrypted workspace backups include the receipts and managed bytes within the existing 64 MiB rehearsal ceiling. Larger workspaces need an offline database backup. Back up external originals separately and recheck paths after moving a workspace.

Migration `f138c427e30a` adds two local tables. Rehearse on a copy before starting the updated server against live data. Downgrade refuses to discard registered sources. Restore a verified pre-upgrade backup for rollback.
