# Authorship across revisions

Open a chapter in Write and expand **Authorship**. Wait for autosave before changing classifications. The panel lists contributions in manuscript order, previews each range and shows its origin, learning weight and Unicode character offsets. A range includes its start and excludes its end.

## Classify a manuscript

Choose a paragraph, scene, chapter or the entire manuscript. Paragraphs are separated by blank lines. Scene breaks use the editor’s horizontal rules. A manuscript change requires a second checkbox and checks the revision of every chapter. Saving a classification replaces labels in the chosen range and creates a snapshot for each affected chapter. Unsaved editor changes in another tab must be reconciled normally.

| Origin | Default weight | How it is assigned |
| --- | ---: | --- |
| Human | 100% | Typed prose and manual replacements |
| AI-assisted | 25% | Accepted inline suggestions, collaborative rewrites and revisions |
| AI-generated | 0% | Generated drafts, continuations and Director units |
| Mixed | 0% | Author classification for blended passages |
| External | Excluded | Author classification for reference material |
| Unknown | Excluded | Imports, unclassified older chapters, clipboard text and uncertain restores |

The author can change eligibility and weight for the first four categories. For example, choose a higher weight for a substantial rewrite. The software does not infer effort from edit distance. A word spanning more than one origin is divided by character share. The weighted total multiplies each share by its eligible weight.

## Accept and undo

- For a writing preview, open **Accept part of the preview**. Highlight the exact proposed text to take. For replacements, highlight the corresponding original passage too. The server checks both ranges against the reviewed revision. Director checkpoints apply as complete units.
- Use **Undo accepted edit** to reverse an intact individual suggestion or writing preview. Later changes elsewhere stay in place. If the passage was edited, split or reclassified, use chapter history to compare versions. Full restores restore the recorded labels as well as the manuscript.
- Undo and redo in the editor use a short history of text fingerprints and range maps. Up to 24 recent changes with at most 512 ranges each are remembered. When exact history is unavailable, restored characters default to unknown. Proposals and rejected suggestions receive no credit.

## Voice DNA

Classification never starts a model call. In Voice Lab add the chapter as a sample and choose **Re-learn voice**. Chapter samples follow the stable chapter ID, including after renumbering. The learner reads eligible passages from the current saved chapter. Unknown, external, disabled and zero-weight passages stay out. Older samples linked only by chapter number must be added again. Direct Voice Lab uploads and pasted samples remain explicitly supplied training material.

A profile records which chapters contributed. Changing those eligible passages or weights makes its guide stale and prevents automatic reuse until rebuilt. Other books and unreferenced chapters are unaffected. Positive weights are recorded for weighted counts and future T29 analysis. The current Voice Lab includes each eligible passage once.

## Storage and compatibility

Migration `e25b8dc1ca04` adds range metadata to chapters and snapshots, stable chapter links to samples and contribution fingerprints to profiles. Older text without range data reads as unknown. Downgrading removes these fields. Back up the workspace before a downgrade. The editor sends ordered edits with its normal guarded save. Clients that only send full text use a text comparison, so ambiguous changes should be reviewed.
