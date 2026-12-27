# Writing modes

Open a chapter in Write and choose **Writing mode**. Plan, Write and Revise remain views of the same chapter. Changing writing mode leaves the editor, selection, undo history and pending autosave in place. The current chapter tab remembers target lengths and whole-chapter choices separately for each mode. Reopening starts in Manual.

| Mode | How to use it | What can change |
| --- | --- | --- |
| Manual | Type normally. Turn on **Show continuity checks** to see findings. | Your edits autosave. The mode issues no generation requests. |
| Copilot | Put the cursor where new prose belongs. Choose **Suggest continuation**. | Accept inserts the preview at that position. |
| Collaborative | Select a passage and ask a question. Follow up on that selection or choose **Propose rewrite**. | Discussion stays temporary. A separate rewrite can replace the selection. |
| Director | Save the synopsis and ordered beats in Plan or give a direction. Choose the cursor or the whole chapter. | Accept inserts prose or replaces the entire chapter, as selected. |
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

Director plan approvals and drafting conflict policies belong to T23. Fine-grained authorship and partial acceptance belong to T24.
