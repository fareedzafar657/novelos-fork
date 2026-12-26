# Universe Manager

Open **Universes** in the sidebar. Existing books stay standalone until you confirm a link. Several books can share one universe. Each linked book selects exactly one release.

## Create and reuse a template

Choose **New universe**, **Use Naruto template**, or **Import JSON template**. Review the name, description and alias pairs before saving. A template contains editable terminology. It has no canon authority and does not import stories, evidence, permissions or providers.

The [bundled starter](../web/components/universes/naruto.json) uses the same format as a custom file. For example, save this as UTF-8 JSON.

```json
{
  "format_version": 1,
  "name": "Orchard",
  "description": "Working names for the coast",
  "aliases": [
    { "alias": "The Gate", "target": "Harbor entrance" }
  ]
}
```

The editor accepts a JSON file up to 1 MiB with a required name and format version. Description and aliases are optional. Use up to 200 unique aliases per release. Lookup normalizes Unicode presentation variants, letter case and whitespace within the book's selected release. It never searches another library on a miss.

**Export template** saves the displayed configuration. Importing that file creates a separate library after review. To change an existing library, open its latest release and choose **Edit as new release**. Earlier configurations stay available. The file format version is independent of the library release number.

## Link, change or reverse a book

1. Select the library and release. Under **Book membership**, choose the writing project. You can also open the book's link from the sidebar.
2. Preview the change. Check the title, current and proposed releases, chapter count and Codex count. Cancel leaves the book unchanged.
3. Confirm and test a name with **Resolve alias**. A new library release never silently changes an existing book.
4. To roll back, select the prior release and preview the change again. To return to standalone, select **Preview unlink**. Unlink before switching libraries.

Links leave manuscripts, Codex entries and privacy settings in place. Local recycle bin recovery preserves the link. Encrypted workspace rehearsals include all libraries and release pins. Portable book ZIPs omit them and restore as standalone books.

Migration `c81d2f4a1b30` adds three tables at server startup. Back up before deployment. Downgrade refuses to discard populated libraries or links.

## Custom structure and records

Open **Structure and records** on the latest release. Treat these records as shared library data. Keep private story notes in their own books.

1. Under **Categories**, add an entity type and expand it. Give it a name and description. Choose a parent to inherit its fields. Rename a field in place to retain its identity. For a category split, add one or more new categories and reassign selected records.
2. Add text, number, yes/no or relationship fields. Use a target category for relationships. A record of a subtype also qualifies. Numbers support inclusive limits and arithmetic on two numeric fields. Conditions compare another scalar field against one value. Calculations use structured operators only.
3. Under **Records**, enter known values and source locators. Leave unknowns blank. Changing a supplied value clears its evidence so you can review the source. Required unknowns and calculations missing inputs stay pending. Inactive values are retained and excluded from the active result.
4. Use **Mappings** to copy a value from the prior release to an empty field of the same type. Each choice applies to one record. A matching label or description can prompt a suggestion if the old value has a source locator. Locators are author supplied. Check the cited source before accepting. Preview again after changing selections.
5. **Preview structure** validates references, types, bounds and dependencies. Correct broken links, cycles and divisions by zero before publishing. Review affected records, outgoing values, suggestions and book pins. Missing required values may remain pending. **Publish new release** saves the reviewed structure and record snapshot together. Unsaved edits are held in the current editor only.
6. **Values** shows the saved release. To recover an earlier structure and its records, use **Rollback** on the latest release. Preview and confirm to create a new release. The current terminology and previous releases remain available. Change individual book pins separately.

Optional AI mapping sends field keys, labels and types through a selected agent on a book pinned to this release. Existing access, provider and spending checks apply. Protected books are ineligible. No record values or source locators enter the mapping prompt. Suggestions require manual selection and a separate publication preview.

Exported templates include category and field definitions. Record values and their evidence stay in the workspace. Encrypted workspace recovery includes the release snapshots. Revision `d701b42c61ad` adds the snapshot table. Downgrade refuses to discard populated structures.

This editor supports up to 40 categories, 64 direct fields per category, 128 fields including inherited fields, 500 records per release and 1,000 selected mappings per preview. The preview lists up to 200 evidence suggestions. Use manual mappings for additional choices. This is a structured authoring tool. Bulk source ingestion and evidence adjudication are separate workflows.
