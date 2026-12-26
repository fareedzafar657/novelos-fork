# Story evidence and open questions

Open **Memory → Story evidence and open questions** with no agent filter selected. This is the local author's review queue. **Show all records** includes earlier decisions. A reason is required for each review action. Use **Refresh evidence** after another editor changes a chapter, research task or library release.

## Working with a book

- Choose **observation** for a claim about this manuscript. Cite an exact passage from the saved revision or attach a current book research result or selected library account. If a passage occurs repeatedly, supply its zero-based character offset in the saved plain text.
- Use **question** for a gap. Possible matches come from word overlap with completed research in this book and the release it actually uses, including selective adoptions. Check the source and attach it before approving an answer. A similar phrase is a lead, never an automatic answer. A question line cannot support its own answer.
- Use **idea** for brainstorming. Ideas stay outside recall. Rejection keeps the history and blocks automatic approval of the same normalized statement on that branch. An author can deliberately create a separately supported observation. Paraphrases still require judgment.
- Use **ruling** for an intentional author decision. It becomes binding after approval within its time and disclosure scope. Existing author-entered memories retain their original controls.

The branch and perspective default to main and narrator. Other branches and viewpoints remain available for private review only. No alternate branch or character belief is injected into general recall. Set the earliest story time for an observation. Ordinary agent runs use chapter numbers, while protected previews use the configured scene boundary and require explicit disclosure grants.

## Evidence and corrections

Approval creates a book memory for eligible records. An inferred or estimated answer retains its uncertainty label. Enter confidence as a percentage, with zero meaning unassessed. Confidence is an author estimate or a supplied research rating, never a calibrated model probability. An indirect account alone cannot verify a conclusion. Use the record's review controls to correct an observation and preserve the earlier version.

Inspect the chapter, scene, offsets, revision and decision history. A unique unchanged quotation may move within its scene. For paraphrases without an exact quote the system fingerprints the input span, sometimes the entire chapter. A change to that span triggers review. Each reference is checked independently. Remaining support keeps the record usable while partial loss appears in the queue. Losing the last support withholds recall, including pinned memories. Attach fresh evidence and review again. Derived reflections also require the tracked facts supplied to them.

Project-specific preferences and current source availability apply even to historical release pins. An author deviation is separate from original evidence. See [library review](EVIDENCE.md). Story review has no operation for publishing to a universe.

## Automation and boundaries

**Extraction and approval settings** select automatic approval by origin. Defaults preserve authorized draft and import workflows, chapter reflections and stronger research results. Existing draft-fact permissions, import consent and research thresholds still apply. Codex proposals are accepted or dismissed in the Codex. External MCP suggestions go to the private idea queue.

Optional watch phrases capture matching lines on chapter creation, text saves and eligible applied drafts. This literal scan starts disabled and handles individual lines of up to 600 characters. A matching question stays unresolved. Fallback preferences give review guidance to ask, abstain or keep assumptions labelled. They never authorize model calls or new searches. Reassessment is computed when the board is read. Semantic retrieval and automatic external research are outside this workflow.

Pre-existing memories have no invented passage history. The workspace backup keeps story evidence and settings. Portable book ZIPs omit these local records and the memories derived from them so they cannot become unguarded facts on import. Migration ff641fc83b19 adds two tables. Downgrade refuses to discard populated tables. Use a pre-upgrade workspace backup for rollback.
