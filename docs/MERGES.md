# Selective narrative merges

Open **Write → Branches** in the parent book. Under **Selective merge**, choose up to eight direct branches from the same base timeline and universe release. A branch uses its current main timeline as the source. The parent receives changes in the timeline variant each branch came from. The parent and each source must still have the original release pin, including standalone status. Protected source material requires a protected destination.

## Review and apply

1. Choose **Compare branches**. Each row shows the frozen common base, the branch version and today's destination. The comparison covers prose changes in chapters with a common identity, timeline records and character perspectives. Changes to chapter metadata, entire new or deleted chapters, independent books, agent memories and project settings stay outside this workflow.
2. Select passages and individual story records. A replacement can be a single paragraph. Insertions and deletions can span a block of adjacent paragraphs. Check the attached scene IDs in Timeline when the intended scope matters. An event linked to a chapter without a scene applies across that chapter.
3. Choose **Preview selected changes**. Only selected changes contribute to the proposed destination. The preview checks linked events and uses, timing, capability rules, character evidence, relationship conflicts and deterministic manuscript continuity. Unlinked dependencies in prose still require human review. Warnings identify consequences to inspect. Blocking issues prevent approval.
4. For example, choose a technique scene and its use record in one branch. If the required lesson is missing, select a qualifying training event from another branch. Check its actor, date and duration against the destination's rules. Alternatively, leave the scene out or revise its evidence in the source and compare again.
5. Adapt overlapping prose in the review field or exclude it. Resolve ambiguous edits, incompatible formatting or competing state records in the editor or the relevant timeline first. Matching text alone does not transfer a separate formatting or classification change.
6. Choose **Apply reviewed merge** only after checking the combined preview. Changed selections require another preview. A changed source or destination invalidates approval. Repeating an acknowledged request returns its existing group. **Keep branches separate** closes the draft selection.

## Optional assistance and origins

Requesting a bridge uses the destination's existing Brainstorming mode, including its configured provider, chapter and book context. The request includes up to 4,500 characters of compared excerpts. This option is unavailable for protected books and destination chapters over 32,000 characters. Compare, apply and undo do not request generation.

A proposal never edits the manuscript itself. **Use in adaptation** places it in the editable review field. Preview and approve separately. Copied prose keeps its origin spans and untouched editor blocks retain their identities. Adapted passages and any newly constructed separators without provenance are marked unknown and excluded from voice sampling until classified. The group records the selected source keys.

## Undo

Open **Review undo** under the merge history. Review any later scene that would lose a prerequisite, then choose **Undo this merge**. Undo reverses the group against the current book. Unrelated later paragraphs and independent records remain. Overlapping changes stop the operation for review. A stale undo preview must be refreshed. Chapters receive new revision numbers and before/after versions in both directions.

The merge log is private to the destination database. It retains passage snapshots and story record differences after a source is detached or recycled. Portable exports exclude this log. Back up before a future schema upgrade. Downgrading past this migration removes group history and grouped undo, while applied prose and story state remain.
