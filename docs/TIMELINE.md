# Story timeline

Open **Story → Timeline** in a book. Each saved timeline belongs to that book. The initial variant is `main`. An empty workspace offers an optional practice itinerary with invented places and dates. Loading the example only edits the form.

## Try the two departures

1. Load the practice itinerary and preview it. On October 7 at 08:00 the team leaves for a journey of 48–72 hours. Arrival spans October 9 at 08:00 through October 10 at 08:00. The birthday falls within this window. Age is 11–12 and registration is feasible throughout.
2. Save the timeline. Open **Depart Reed Post** and change the earliest time to `0012-10-09T08:00`. Preview the delay. Age is now 12. The registration deadline is missed, while some arrivals still precede the exam. The six-hour courier cannot arrive before the exam.
3. Give this preview an alternative ID and choose **Save as alternative**. Switch back to `main` to see the previous itinerary. Alternatives are independent copies. Reload discards unsaved edits after confirmation. A conflicting save returns an error so the open work can be saved under a fresh ID.
4. In the delayed alternative, record an intentional registration exception with a reason and evidence. Eligibility changes. Travel, ordinary registration and courier times stay the same.

## Author records

Use stable IDs of up to 48 letters, digits, underscores or hyphens. Every record needs a name and evidence locator. These locators describe the author's basis for a scenario. Saving them does not approve a claim in the shared universe.

| Section | How checks work |
| --- | --- |
| Events | Earliest alone is an exact time. Latest adds an inclusive interval. Leave both blank for unknown. Narrative order is independent of local chronology. Prerequisites reference other event IDs. Overlap, cycles and missing dates can leave a dependency unresolved. |
| Places | Create a separate ID for each historical territory, settlement or landmark. Link the territory and supply comma-separated aliases. Search by ID, name or alias and optionally specify a time. Validity includes the start and excludes the end. |
| Routes | Link two places and optional landmark IDs. Give elapsed minutes or distance and positive minimum and maximum speeds in matching units per hour. Durations round up to the next minute. Explicit durations take precedence. Add fixed rest once. |
| Journeys | Choose a departure event, route and any relevant birthday, registration cutoff, exam, lesson and courier delay. A possible result can mean only some itineraries fit. A positive deadline margin means early. The delivery window assumes immediate dispatch and an available recipient. |
| Skills | Define training minutes, access, inheritance, equipment, a resource and cost, cooldown and a comma-separated list of counters. Leave unused rules blank. The vocabulary and measured values come from the author or the chosen template. |
| Uses | Link a dated use event to a skill. Give the actor on the event and the completed training record. Record interruptions and any active counter. Enter `none` for confirmed absence of a counter. Supply an opening balance or link a previous use by the same actor and enter explicit replenishment. No cost is written back to the manuscript. |

Access, inheritance and equipment are independent requirements. For example, a permit can grant access while a missing tool still blocks the use. Mark each required condition true, false or unknown on the use and cite the supporting evidence. An unknown condition leaves feasibility uncertain. An exception applies only to its named check. Existing access rules continue to work without either new field.

Times use `YYYY-MM-DDTHH:mm`, one local Gregorian clock and a year zero. Birthdays start at midnight. A leap birthday near an ambiguous anniversary requires review. No timezone or custom calendar conversion is implied.

A gate closes at the stated instant. Enter the earliest and latest minutes from departure to the checkpoint, including any rest before it. Leave both blank for a gate at arrival. Waiting ends at the next stated reopening. An unknown reopening invalidates the latest arrival. The check covers the selected route and one closure window. Compare a detour by changing the route in a preview.

A testimony event records a report by a named actor about another event. It cannot prove the reported event. A reading event needs a separate delivery to the same reader at a compatible time. A schedule alone cannot establish receipt, reading or belief.

## Templates and revision checks

A version 1 universe configuration can include a `world` object with `places`, `routes` and `skills` arrays. Each array defaults to empty. For example, a fictional template can include this optional section.

```json
{
  "world": {
    "skills": [
      {
        "id": "glide", "label": "Glide", "evidence": "Practice manual, lesson 4",
        "training": 60, "access": "Instructor permit", "resource": "Fuel",
        "cost": 4, "recovery": 30, "counters": ["Barrier"]
      }
    ]
  }
}
```

New timelines start from the book's pinned release. Saving creates a private copy. Later template changes do not rewrite it. An event can link to a chapter revision and optionally a stable editor block. If the text changes, review and relink it. Director checks linked records in the saved main timeline. It receives a status and review prompt without the private event details. Alternative drafts and previews do not affect Director.

Migration `f6172b02ad36` creates `worldtimeline`. Workspace recovery includes this local table. Portable book exports omit it. A downgrade removes the timeline variants. Back up before downgrading. No provider or external map service is required.
