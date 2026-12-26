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
