# Writing modes

Open a chapter in Write and choose **Writing mode**. Plan, Write and Revise remain views of the same chapter. Changing writing mode leaves the editor, selection, undo history and pending autosave in place. The current chapter tab remembers target lengths and whole-chapter choices separately for each mode. Reopening starts in Manual.

| Mode | How to use it | What can change |
| --- | --- | --- |
| Manual | Type normally. Turn on **Show continuity checks** to see findings. | Your edits autosave. The mode issues no generation requests. |
| Copilot | Put the cursor where new prose belongs. Choose **Suggest continuation**. | Accept inserts the preview at that position. |
| Collaborative | Select a passage and ask a question. Follow up on that selection or choose **Propose rewrite**. | Discussion stays temporary. A separate rewrite can replace the selection. |
| Director | Give a direction for a single preview or open **Director plan** to compare outlines and approve checkpoints. | A single preview can insert or replace prose. A saved plan appends one reviewed unit at a time. |
| Revision | Select prose or choose the entire chapter. Optionally protect a passage first. | Accept replaces the target. An overlapping request is refused. |
| Brainstorming | Explore possibilities for a selection or chapter. | Discard the ideas or change mode. There is no accept action. |

## Review and recovery

- Wait for autosave before requesting a preview. Keep typing if you wish. A pending save or changed revision blocks acceptance. Resolve conflicts and request a fresh preview against the current text.
- In Revision, choose **Protect selection**, then select a separate passage to edit. This guard follows the open editor across modes. Clear it and reselect after a revision change. It limits new writing requests, including their whole-chapter scope. It does not redact context sent to the provider, lock other tabs, stop earlier jobs or prevent manual edits. The chapter agent and suggestion panels are unavailable while protected.
- Select plain paragraphs for partial edits. The server checks that the saved document reproduces the expected text before and after replacement. Unsupported formatting fails closed. Whole-chapter replacement rebuilds the editor from text. Accepted edits save versions before and after the change. Use chapter history to recover an earlier version.
- Cancel closes a pending preview and signals the job to stop. A provider may have already processed the request. Reject, discard or switch modes to close a review. A cancelled result cannot be accepted.

## Permissions and data

The chapter identity and applicable cast permissions are checked on entry and again for commands. Switching may initialize a book's default cast. It never requests prose. Feedback-only drafting or revision permissions block proposals. Even an autopilot agent needs the author's acceptance here. Books with the separate disclosure protection policy keep Manual access while these AI commands are unavailable.

Generation uses the existing job queue, model routing and dispatch controls. Context includes applicable author decisions, style, chapter plan, terminology, Codex and locally ranked memories. Selection and cursor requests include up to 1,800 surrounding characters per side in addition to normal book context. Targets and responses are limited to 32,000 characters. Word counts are goals.

Run records retain status and mode metadata. The server keeps preview contents in process memory for up to 15 minutes of access, with expired entries removed on lookup or new requests. Capacity is 128 reviews per process. A restart loses previews. Use one API process. The browser holds discussion in memory and sends up to the last 4,000 characters on follow-up. Provider retention rules still apply. No automatic handoff, fact extraction, indexing or chapter edit occurs from a preview.

## Director plans

1. Open **Director plan**. The editor starts from the chapter's first 48 saved beats and distributes the chapter word budget. Adjust the individual targets (10 to 2,000 words). Choose scenes, beats or detailed beats to change the drafting instructions. Enter goals, motivations, style and consequences under constraints.
2. Add, reject or reorder units. **Regenerate** requests an alternative summary for one unit. **Use suggested beat** places it in the editable outline. Save the alternative to keep it. Unsaved outline edits live only in the panel. Each explicit save creates a new version and switches this chapter to checkpoint drafting. The single-preview Director command is then unavailable.
3. Declare earlier prerequisites and an optional Codex condition per unit. Use the exact entry name, fact key and expected value. For example, make an exam require a lesson and move the exam above it. Save to see the missing prerequisite. Compare an earlier version or use its remaining units as a starting point. Already accepted units stay fixed.
4. **Approve checkpoint** authorizes the next group up to the next separately marked unit. Mark every unit for individual approval. Approval alone never calls the provider. **Draft next beat** reserves a single generation for the approved unit. Inspect the preview and choose **Accept and append** or **Discard preview**. Each acceptance advances the plan and saves the chapter in the same transaction. Earlier prose and rich blocks remain in place.
5. When a condition fails, revise and save an alternative or give a reason for an intentional exception. The exception covers the current unit and exact blocking evidence. It never edits the Codex or grants a book-wide exemption. Recheck after a manual change by saving a fresh version and approving again.

### Scope and recovery

Declared prerequisites, Codex comparisons and existing chapter continuity findings are checked before dispatch, after generation and before acceptance. A missing or ambiguous Codex fact requires review. Critical findings and evidence-backed warnings pause progress. Other warnings can be flagged or paused. Informational findings remain visible. With automatic draft permission the author can opt into trimming excess whitespace in the new proposal. The author still approves all prose. These checks cannot infer every prerequisite or detect arbitrary contradictions in generated prose.

A pending reservation survives a reload. If a generation fails, expires or is interrupted, discard the preview before explicitly requesting another one. A provider may bill a new request. A changed manuscript, assignment or plan invalidates stale approvals or previews. Restoring a chapter or project keeps plan history and requires a fresh review.

Migration `ce30ac1ef394` adds the chapter-owned `directorplan` table. Plans are included in workspace recovery and excluded from portable book exports. Downgrading drops this table, including outline history and approvals. Back up the workspace before a downgrade. Accepted chapter text and ordinary versions remain in the chapter tables.

Use [Authorship](AUTHORSHIP.md) to inspect contribution ranges, classify imported passages, accept only part of a proposal and undo intact accepted edits.
