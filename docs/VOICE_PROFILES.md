# Scoped Voice DNA

Open **Voice Lab > Scoped style profiles** in the private workspace. Save separate author, project, narrator, character or scene profiles for each language. Even author profiles belong to one book. To compare books, select another project, profile and version explicitly. Comparisons return measures without copying sample prose across projects.

## Choose evidence

- Automatic analysis follows the book's manuscript language and eligible human text. Narrator profiles additionally match the chapter POV by name. Character and scene profiles require deliberate selection.
- For manual analysis, add a Voice Lab sample or a saved chapter, scene or paragraph. Use only your own prose in pasted samples and uploads. You declare their language and authorship. Chapter evidence uses the saved origin ranges and multiplies their learning weights by the sample weight. External and unknown ranges are excluded. See **Sample weights** for individual contributions.
- Reclassification and sample deletion update affected measurements. Reopen the panel or use **Refresh measurements** after manuscript edits. Reselect changed passages before saving. A stale version cannot overwrite a newer one.
- Inspect older versions for settings, reasons, weights, exceptions and aggregate measurements. Removing a sample leaves historical measurements. **Reset this profile** deletes only that profile and its history. Profiles are local workspace data excluded from portable book exports.

## Interpret a check

Choose a saved passage and check it against the current version. Columns show the baseline, target and signed change. Word length approximates diction, sentence length approximates rhythm and quoted paragraphs approximate dialogue. First-person markers outside quotes are available for English, French, German and Spanish. Japanese and Chinese use character counts with Latin runs grouped, without a word-length measure.

Similarity is descriptive. Each available, enabled difference is divided by its scale (2 characters per token, 8 units per sentence, 40 percentage points for quotes or 6 for first-person cues) and capped at one. The score is 100 times one minus the mean normalized difference. Different languages and comparisons with fewer than 200 weighted units on either side receive no score. A high score can reflect overlap with the training passage.

Save an intentional variation to silence advice for that passage in this profile. Matching uses the chapter ID, passage type, position and text digest. Clear the reason to remove an exception. The global guide stays intact. You can mute individual measures, disable checks, or use the suggested revision request in the editor's Revision mode to preview alternative wording and decide whether to apply it.

Only guidance explicitly enabled for agents enters matching Voice DNA prompts. Character instructions match the selected speaker and optional listener. Scene profiles remain local to review. Accepted and dismissed voice suggestions are counted separately. Rejected wording and private reading references never enter the scoped learning pipeline.

Migration fc291babdc22 adds the voicelayer table. Downgrading drops scoped history. Use the [isolated Docker tests](DOCKER.md) for database rehearsal.
