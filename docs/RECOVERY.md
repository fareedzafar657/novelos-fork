# Local recovery

In **Library** open **Recycle bin and retention**. Select **Review** to inspect dependencies and recovery options. Restore a book before its recycled chapters or media.

- Restoring a chapter appends it with its saved versions. Copying one scene appends a new chapter and leaves the source in the bin. Existing chapter numbers and newer writing stay intact.
- The editor saves a scene recovery copy when a chapter text update removes a recognized divider (a line of three stars or at least three hyphens) or clears the text. For other revisions, check chapter history.
- Recycle a book after finishing or cancelling active runs. Restoring it closes reader rounds, rotates reader links, resets agent autonomy to ask and requires fresh grants. Check access before sharing again.
- Remove cover and Codex references before recycling an image. Permanent removal keeps files still shared by another media record in the book.

## Retention and permanent removal

Studio-wide settings apply to existing items. Books, chapters, scenes and media expire after 90 days by default. Expiry disables recovery. You can extend a period while an item remains in the bin. Permanent deletion requires confirmation and includes any child items of a deleted book. Review again if the dependency check changes.

Automatic snapshots and processing logs default to 30 days. Review expired records to run cleanup. This preserves manual and unclassified older snapshots, conversations, active reservations and current spending periods.

## Storage and limits

Keep a separate backup. The bin uses the same database as the studio and stores recycled book files under the data directory in `recycle`. Back up the database and files together before starting an upgraded server. Startup can apply migration `b913dc8ae509`. Downgrade refuses to drop populated recovery records.

The preview shows exports recorded by this installation since tracking began. Browser drafts, downloaded ZIPs, other devices and external backups can retain copies. Review them separately. A local withdrawal record blocks imports with a protected source book ID even after permanent deletion. This safeguard stays on the original installation. Portable ZIPs omit the bin and local access records.

If a purge reports a file cleanup error, the database removal has committed. Inspect the reported pending path under the recycle directory and resolve the storage error before removing those remaining files.
