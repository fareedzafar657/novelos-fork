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

## Guided setup

Open **Workspace setup and backup checks** on the first-run screen or in Library. Choose Native, Docker or Hybrid to inspect the relevant setup steps. Switching guides only changes the instructions. Checks run on the API host, which may be a container. They inspect installed CLI tools, configured provider names, available storage, hardware, schema revision and the active database. No model requests or billing permissions are needed.

For PostgreSQL, follow the [database rehearsal](database-rehearsal.md) on disposable storage first. Compare the same fixture and machine load on native and container targets. The rehearsal reports elapsed milliseconds for the filtered vector probe and the whole transaction including rollback. A single connection query in the wizard cannot establish which deployment will perform better.

## Encrypted workspace rehearsal

Use a private mounted directory on a separate physical disk. Check the physical device against both data and database storage. Different volumes can share hardware. The application has no cloud uploader. A synced folder may still transmit files under its own settings.

1. Put an empty file named `.novelos-target` inside the chosen directory. Set `NOVEL_OS_BACKUP_DIR` to its absolute path outside workspace data. In Docker mount this folder separately and supply the container path.
2. Generate a Fernet key once with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` in a private terminal. Save it in a secret manager separately from the archives. Supply it to the API process as `NOVEL_OS_BACKUP_KEY`. Never commit the key. Losing the key prevents recovery.
3. Pause edits and wait for jobs to finish. In **Backup** select **Back up and verify**. Verification decrypts the saved file into temporary storage and checks SQLite integrity, ownership, schema, counts and referenced media. A failed verification leaves previous archives intact. If the mount or capacity is unavailable, a pending marker records the request. Reconnect and choose **Retry backup** for a fresh snapshot.
4. Select a dated archive and choose **Preview restore**. The preview leaves working data unchanged. Use the existing book import for portable ZIPs and the recycle bin for individual chapters or books.

This first implementation uses in-memory encryption, with a 64 MiB uncompressed rehearsal limit and 128 MiB destination free-space check. Allow additional local space for temporary plaintext. Use an encrypted local disk. The identity check requires at least one book or a universe with a saved release. The snapshot includes durable studio rows, media and recycled files. It omits transient jobs, scan caches, provider API keys, browser drafts and processing grants. Reader tokens are replaced and rounds are closed. Encrypted copies can still contain private content and older deletion records.

### Offline inspection

With the same application version and key, run the following even if the original database is offline.

```powershell
python -m server.services.backup_policy "X:\Backups\ARCHIVE.nosbackup" --extract "C:\Private\FreshInspection"
```

Omit `--extract` to verify only. Extraction requires a new folder and produces sensitive plaintext. Inspect the recovered SQLite copy and media offline. Audio paths are reduced to filenames. Keep this copy isolated until paths, newer drafts, withdrawn permissions and later deletions have been reconciled. The rehearsal never switches the running database. There is no automatic scheduling, retention rotation or live merge.
