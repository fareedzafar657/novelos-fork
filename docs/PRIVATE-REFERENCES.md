# Private fanfiction references

## Reading and search

1. In the [Source inbox](SOURCES.md), choose **Private reading**, your book and **fanfiction**. Give each work a spoiler-safe title, edition and revision. A reference-only receipt works without a file.
2. In that book’s **Research** page, open **Private fanfiction references**. Choose one registered edition. Each receipt has its own notes and permissions, including later revisions of the same work.
3. Set **Read through chapter** and save access. The limit starts at chapter 1. Put chapter titles or other possible spoilers in a chapter-specific note. The work title and edition remain visible in the picker.
4. Save a bookmark, observation, interpretation or question with its chapter, location and optional tags. Use your own words. Search matches all entered terms against the visible note text, tags, type and location. Clear the search field and search again to see every visible note.
5. Enable **Local note analysis** for a summary of matching note types, represented chapters and frequent tags. Only visible annotations contribute. Summaries are computed on request and never saved. Disabling analysis leaves ordinary notes accessible.

The shelf holds up to 500 entries per receipt. Each note allows 600 characters and 12 tags. Lowering the reading limit hides later entries. Raising it restores access to those notes. The limit is independent of your manuscript timeline. The shelf never fetches a URL, opens a registered file, runs a model or creates embeddings.

## Adapting an idea

**Allow idea proposals** is a separate switch, off by default. Save access, choose **Adapt an idea** on one note and write a new abstract idea. Select its branch and earliest story time. **Preview proposal** shows the destination and wording. **Approve proposal** puts this adaptation in the book’s [Story Review](STORY-EVIDENCE.md) as a pending idea. It cannot be promoted to a fact. Keep the proposal in your own words. The overlap check catches some copied wording in visible notes and metadata. It cannot determine originality or compare against a source file.

The record retains private receipt and note identifiers. The shelf never supplies an excerpt, title, note or summary to ordinary retrieval, agent prompts, Voice DNA or publishing. Deciding to write a scene yourself is independent of the proposal.

**Withdraw proposal** removes the linked idea. So do editing or deleting its note, removing the receipt, lowering the limit below that chapter and disabling idea transfer. Re-enabling access never recreates withdrawn proposals. A stale preview requires a new review. The manuscript remains intact.

## Storage and testing

Reading annotations and proposals are local workspace data. Normal book backups and manuscript exports exclude them. Protect whole-database backups as private material. Restoring a database backup can restore historical grants. Recheck access before reopening a restored workspace.

Migration `ab46c28d912e` adds the shelf. Downgrade discards its annotations, permissions and dependent proposals. Test with `python -m scripts.docker_db test` using the [dedicated test service](DOCKER.md). No live upgrade is needed to run those tests.
