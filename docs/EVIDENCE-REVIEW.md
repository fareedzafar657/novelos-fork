# Reviewing evidence while writing

Open **Research → Book evidence** for a local search. Enter a name, alias or short question. To check a proposed sentence before accepting it, expand **Compare an unaccepted passage** and paste up to 600 characters. Candidates stay outside the manuscript, approved memory and decision log.

In **Write** or **Revise**, select a unique passage of up to 2,000 characters in a saved chapter. Choose **Inspect selection**, adjust the question if needed and choose **Check evidence**. The question defaults to the first 600 characters. Use **Return to text** or Escape in the panel to restore the selection. Editing remains available. When a save changes the revision, close the stale review and reselect. Include more context for repeated text. Rich formatting that changes the saved Markdown may require a shorter selection.

## Reading results

- **Canon** shows published accounts from the book's pinned library and adopted revisions. Expand several citations to compare their wording, edition, position, authority, quality and origin. An origin shared by several copies counts once. An indirect source or disputed reading needs review. Even a verified match may address only part of a question.
- **Fanon** presents separately labelled reference interpretations. **Story** shows book memory, author overrides and eligible passage links. An author ruling stays visible even when the search terms differ.
- **Missing sources** explains absent, restricted or truncated evidence. Clarify ambiguous names before drawing a conclusion. Source previews require current retention and extraction rights. A reference-only entry shows its locator and assertion. Recheck after a permission, chapter or library change.
- The default view is for the author. Protected scenes use existing disclosure grants, story time, reveal position and viewpoint. A chapter cutoff, alternate branch or character perspective restricts the search to eligible story context. Unrestricted library and continuity details stay out of those views.
- Search uses local keyword ranking and alias resolution with no model call. The evidence budget is 16,000 UTF-8 bytes across rules, cards and findings. Mandatory rule overflow stops the check. The panel shows up to 12 matching groups, eight accounts per view and eight findings. A short preview can omit text beyond 600 characters.

## Questions in the Writers’ Room

In a linked book, address a question ending in `?` or `？` to the Researcher
alone, or use the `canon:` prefix. Review the prefilled text and chapter
cutoff, then choose **Check evidence**. The room retains your question.
The evidence stays in the review panel. This path starts no chat run.

Try “Who pilots Juniper Raft?” or “Where was the pilot of Juniper Raft born?”
The lookup requires explicit pilot and birthplace fields. An owner cannot
substitute for a pilot. Missing links and extra conditions can leave a
question unanswered.

For open discussion, write `@Researcher general:` followed by your request.
General chat, messages to multiple agents and unlinked books use the normal
agent workflow. Treat these replies as unverified.

## Answers and citations

**Check evidence** builds a local answer for supported canon lookups. The
answer lists each required fact in order, including intermediate facts in a
[relationship chain](HYBRID-SEARCH.md#following-explicit-relationships).
Select the locator beside a fact in the Canon tab to open its selected source.
The details show the available preview, edition, revision and any region
coordinates. A reference-only citation can have a locator without a retained
preview. A disputed claim or missing step cannot produce a cited answer.

For an optional model check, configure a single enabled Researcher with a
named loopback Ollama text model. Authorize interactive local text requests
for the book with source and manuscript permission, either for chat or with
an applicable general grant. Each selected receipt also needs quotation
rights. This action is unavailable for manuscript selections and comparison
drafts. The local record answer works without a model.

Choose **Generate with** and confirm the displayed model. The request
contains the question, approved subjects, fields, values and claim IDs.
Source previews, locators, private memory and the rest of the evidence pack
stay outside the prompt. The server checks that the generated answer and
ordered steps match the selected facts exactly, including qualifications.
It obtains each locator from the original record. A wrong citation, extra
claim or changed source withholds the entire draft. Check evidence again
after a change.

This check establishes agreement with approved records. It cannot establish
whether the source itself is correct. Free-form Writers' Room replies do
not pass through this validator.

### Local citation evaluation

The citation request uses temperature zero and asks Ollama for structured
JSON. Use a local server that supports JSON schemas on chat completions.
The resolver fixes the citation sequence before dispatch. For two or three
links it also sends the direction of each link using the same approved data.
For example, a search for a teacher's students follows each student record
from teacher to student. The schema constrains the steps to that exact
sequence. The model selects an endpoint or returns an empty answer.
Intermediate values that occur as both subject and value drop out of the
choices. The server still checks the raw response, even if the provider
ignores the schema.

This measures constrained extraction. A matching chain verifies the output
contract. It cannot demonstrate independent reasoning or citation discovery.
Compare the acceptance rate separately from earlier generation formats.

The server independently checks the complete result. When a draft fails
validation, the drawer requests fresh evidence without calling the model
again. If permissions changed or the recheck fails, no old answer is reused.
Other chats keep their normal output format.

With the [Docker test database](DOCKER.md) already running, start a separate
local Ollama container for this optional drill. The initial pull needs internet
access. The named volume retains the model for repeat runs.

```sh
docker run -d --name novelos-citations --memory=1536m --cpus=1 -e OLLAMA_NO_CLOUD=1 -e OLLAMA_CONTEXT_LENGTH=3072 -e OLLAMA_NUM_PARALLEL=1 -v novelos-citations:/root/.ollama -p 127.0.0.1:55439:11434 ollama/ollama
docker exec novelos-citations ollama pull qwen2.5:0.5b
python scripts/docker_db.py citations
docker stop novelos-citations
```

For subsequent runs use `docker start novelos-citations` before the Python
command. The opt-in test uses synthetic records, a disposable schema on
port 55434 and a fixed local text route on port 55439. The printed summary
lists elapsed model seconds and zero-based withheld case indices.
`exact_values` counts raw terminal matches and `exact_chains` counts complete
ordered matches of every claim and citation in the raw draft. Compare
accepted drafts with the number of calls. The test fails for a wrong
displayed answer, citation or locator, an unsupported generation offer,
or zero accepted drafts. A passing test can still have low coverage.
This is a repeatable regression set. Use new cases for blind evaluation.

## Findings and decisions

The selection check includes existing continuity findings with matching quotations, disagreements and a narrow English condition check. For example, an explicit rule saying a named technique's user “must touch the lamp” can flag “without touching the lamp” in the same sentence as that technique. Omitted contact alone cannot establish a violation. This check cannot infer arbitrary paraphrases, calculate routes or reconstruct a character's unstated knowledge. Review evidence before deciding. Severity describes the potential impact. Confidence describes the evidence.

Open **Review decision**, choose a scope and enter a reason. Dismissal and exception clear the active highlight while retaining the explanation. Appeal marks the finding for reconsideration. Revoke restores the next applicable decision or reopens the finding. The most specific active decision wins. Passage, scene and chapter decisions are revision-specific. Book decisions follow the same finding identity within that book. The panel shows the latest eight history entries. These decisions affect this review surface only. They never rewrite prose, change shared facts, send an appeal externally or instruct agents.

Migration `862a82e921ab` adds private review history to the workspace. Portable book exports omit it. Downgrading removes that history. Keep a workspace backup before a separately authorized upgrade. See [Docker database testing](DOCKER.md), [story evidence](STORY-EVIDENCE.md) and [library review](EVIDENCE.md).
