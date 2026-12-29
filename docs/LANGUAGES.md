# Language profiles and translation review

Open **Languages** from the workspace sidebar and choose a book or universe library. The original manuscript, source preview and pinned release remain unchanged when you save a translation.

## Settings and terminology

The source language defaults to Japanese (`ja`). Research and manuscript languages default to English (`en`). Set them independently. Language codes such as `fr-CA` are accepted. Extra language pairs depend on the selected model. The English and Japanese qualifier checks do not certify other language pairs.

Add an original expression, preferred wording, romanization, spelling variants and a usage note. Categories include names, abilities, honorifics, address, idioms, speech and invented terms. For example, two characters can both use the surname Satō. Add the surname as a variant for each person. **Check terms** shows competing interpretations. For an address like 先生, a preferred term limited to a specific speaker and listener takes precedence over an unrestricted term in that conversation.

Book lookup also recognizes aliases from the book's pinned universe release. Book terms override matching aliases locally. Library glossary edits remain private to the library. They do not propagate to books. Optional writing guidance includes the manuscript language and up to twelve relevant book glossary entries in ordinary draft, revision, editing and voice prompts. Protected contexts keep their existing restrictions. Translation history never becomes agent memory.

## Compare alternatives

1. Select an author passage, a chapter or an extracted source unit. Library workspaces use source units only. For a chapter or unit, leave the excerpt blank for the full text or enter an exact, unique passage. Choose the language direction explicitly.
2. For source material, first inspect an authorized managed copy or wiki revision in [Source inbox](SOURCES.md). Select a text unit, table row or current visual reading. Pending panel readings keep their review label. Silent images have no words to translate.
3. Enter a manual alternative, align a second receipt and unit, or choose an approved model. Add speaker, listener and a translator or context note when useful. For multiple references, save one alignment per comparison.
4. Review the original and translation side by side. **Swap languages** swaps the language direction. Choose the corresponding original for the reverse comparison. The system flags possible omissions including timing, conditions, exclusivity, negation and uncertainty. These are prompts for human review. A warning does not settle an interpretation.
5. Every save creates a separate record. Changes to chapter revision, language profile, pinned release or visual reading flag earlier comparisons for recheck. A change during a model request can invalidate the result even if the call incurred cost. A new comparison never replaces the original or publishes a claim.

## Model permissions

Configure a connection, then open **Settings → Permissions and spending**. Choose the book for book translations or the studio for library processing. Grant the translation operation to an exact model and content category. Author passages and chapters require manuscript access. Source translation requires source access and the receipt's **translate** right granted with retention and extraction. Existing receipts keep their original permissions. Register a new authorized use if needed.

Model requests send only the selected text, language direction, speaker context and matching glossary data. Check the displayed route before confirming. Each request goes through spending controls. There is no automatic fallback. Manual comparison and lookup require no model. The input and alternative limits are 60,000 characters each. Model generation is capped at 8,192 output tokens. Split long chapters into passages and check for incomplete output.

## Reviewing a machine draft

English and Japanese translations through Ollama use language-specific examples
and hints drawn from the passage. The server replaces verbatim source names
with unambiguous glossary spellings. It can also reconcile a single compass direction when
the English source and Japanese output identify the same type of gate,
tower, bridge or shore. Check **automatic changes** to compare these edits
with the raw model output. All versions remain drafts until reviewed.

Open **Saved alternatives** and choose **Review and correct draft**.
Compare each line with the original. Check names, omitted subjects, directions,
measurements, uncertainty and honorifics. The English and Japanese warnings
are hints. They can miss errors or flag a valid adaptation.

Edit the translation and choose **Save reviewed alternative**. The server
checks the revised text again. Correct outstanding warnings or record why
the wording is intentional. Editing the draft clears this explanation.
Confirm your
review to create a separate manual entry linked by note to the machine draft.
Only a current, aligned alternative can be selected for a new claim. A model
draft cannot be cited directly. If the source or language settings changed,
compare the current version first. Review does not publish a claim.

## Recovery

The language tables are local workspace data. They participate in encrypted workspace backups and stay out of portable book exports. Recycled projects and chapters hide their comparisons until restored. Permanent purge deletes dependent data. Removing a receipt removes comparisons that rely on it as either original or reference. An author can remove an individual comparison permanently.

Migration `38c86d1e19af` adds the two tables. Rehearse against a copy before rollout. Downgrade refuses to discard authored records.
