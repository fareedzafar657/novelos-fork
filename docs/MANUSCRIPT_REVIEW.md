# Manuscript review

Open **Continuity > Manuscript review**. Each of the seven checks starts on manual review only. Choose its sensitivity, triggers and minimum automatic interval in seconds, then save. Checking never grants edit permission, creates agent memory or dispatches a provider.

## When checks run

- **Manual** reviews the saved book on request.
- **Realtime** checks on opening the book and after saved chapter, Codex or voice events. Rapid changes coalesce until the next eligible interval.
- **Background** polls for changed inputs. **Scheduled** repeats even for unchanged chapters. The open project tab drives these timers. Closing the tab stops them and the browser may throttle hidden tabs.
- **Scene** and **chapter** run from the corresponding completion buttons for the selected saved passage. Scene breaks use the same separators as authorship review. Guardian continuity keeps the surrounding chapter for context.
- **Preview** runs on a writable Writing mode proposal before the Accept controls become available. The check models the entire proposed change. Selecting only part can produce a different result. The existing acceptance path still verifies the chapter revision and protections. Review is advisory, including when a check fails.

The latest whole-book report combines checks only for matching inputs. The server compares chapter identities, revisions, text, attribution, Codex entries, plot threads, rulings, language and profile versions. A conflicting change discards the in-flight result. Missing checks, failed checks, empty chapters and skipped style checks leave explicit gaps. Full coverage describes execution, never a guarantee that the prose is correct. Scene, chapter and preview results stay separate.

## What the checks measure

- **Continuity** reuses Guardian findings and exemptions. For a character with an explicit Codex facts list named "abilities", it also checks simple English narration such as "Kai used Mist." against that list. Quoted claims cannot add abilities. A mismatch calls for inspection.
- **Dialogue** checks long speeches and exposition cues. Use **Label dialogue** on one paragraph per speaker. Record the listener, period and public or private setting. Mark a representative line as a baseline for that combination. The comparison shows word count, rhythm, forms of address, punctuation, humor and emotion cues. It flags repeated wording and large departures in rhythm or address. Thoughts and intentional lines stay separate from speaker warnings. Refresh stale labels after edits. Unlabeled speech receives only the generic checks. Use Perspectives for relationship history, knowledge and motivations.
- **Pacing** identifies long paragraphs. **Emotion** looks for rapid reversals using a small English vocabulary. These cues cannot determine intent or emotional credibility on their own.
- **Setup** and **payoff** check plot thread planting and open target chapters against the manuscript. They rely on maintained thread metadata.
- **Style** compares prose regardless of authorship to compatible project, author and narrator [Voice Lab profiles](VOICE_PROFILES.md). A deliberate variation can remove a range from comparison. Refresh stale baselines in Voice Lab.

## Creative control

**Blind comparison** draws two distinct saved chapter versions. Record A, B or a tie and explain why. Optionally judge voice, motivation, emotional credibility, dialogue, pacing, setup and payoff separately. Leave an unjudged criterion blank. Label the exchange public or private and indicate whether the comparison took place before or after a merge. These labels describe your review and do not filter the draw. Record repairs, false alarms and seconds spent editing separately from factual findings.

Saving reveals the recorded authorship categories for each version in A/B order. A version can have several categories. Missing or incomplete span history appears as unknown. No author names, model names or source identifiers are needed. Recording a preference never promotes a version, changes prose or trains a profile. Synthetic tests cannot supply a human preference.

Migration ad607abbce30 adds manuscriptreview. Controls, dialogue labels, results and preferences are private workspace data excluded from portable book exports. Downgrade removes these records. Rehearse on the [isolated test service](DOCKER.md).
