# Local Issue Markdown

The Local Markdown Issue Source represents one Issue per UTF-8 Markdown file.
Its configured path is relative to the Repository's main working tree, which
every Worktree reads whether or not Git tracks the files. Where Git can name no
main working tree, each Worktree reads its own files
([ADR 0259](../../docs/adr/0259-read-local-issues-from-the-main-working-tree.md)).
The path may name one file or a directory. A directory is a collection of its
recursively discovered `*.md` files, ordered by repository-relative POSIX path.

## Document structure

A document contains JSON front matter followed by an ordinary Markdown title
and body:

````markdown
---
{
  "id": "I_example",
  "number": 16,
  "reference": "example",
  "state": "open",
  "stateReason": null,
  "labels": ["enhancement"],
  "assignees": [],
  "author": null,
  "relationships": {
    "parent": null,
    "subIssues": [],
    "blockedBy": [],
    "blocking": []
  },
  "issueType": null,
  "milestone": null,
  "createdAt": "2026-08-26T05:33:04Z",
  "updatedAt": "2026-08-26T05:33:04Z",
  "closedAt": null
}
---
# Example Issue

The body is Markdown. It may contain headings, fenced code, and `---` lines.
````

JSON is used for the front matter so `null`, arrays, strings, and nested
relationships have unambiguous types without adding a YAML interpretation
layer. Duplicate object keys are invalid.

The opening `---` must be the first line. The next line containing exactly
`---` closes the JSON object. After optional empty lines, the next line must be
a non-empty level-one ATX heading (`# Title`). Its text is the Issue `title` and
its one-based line number is the Markdown `location.line`.

The `body` is every line after the title. One empty line immediately following
the title is treated as the title/body separator and removed. Remaining content
is preserved with line endings normalized to `\n`; a final file-terminating
newline is not part of the body.

## Metadata

The front matter requires exactly these fields:

| Field | Meaning |
|---|---|
| `id` | Stable opaque Issue Identity. |
| `number` | Positive Project-local Issue Number, assigned explicitly by the author. |
| `reference` | Mutable human-readable Issue Reference. |
| `state`, `stateReason` | Issue lifecycle facts. |
| `labels`, `assignees`, `author` | Labels and source actor facts. |
| `relationships` | Complete `parent`, `subIssues`, `blockedBy`, and `blocking` facts. |
| `issueType`, `milestone` | Optional GitHub-compatible classification facts. |
| `createdAt`, `updatedAt`, `closedAt` | Explicit lifecycle timestamps or `null` where the profile permits known absence. |

Either side of a blocking relationship is enough. An open Issue that names
another under `blocking` is an Open Blocker of it, whether or not the other
file names it under `blockedBy`; when both files do, it counts once. A
`blockedBy` identity that no document has counts as open, since nothing shows
it closed. A `blocking` identity that no document has blocks nothing. A closed
Issue blocks nothing, whichever file names the relationship. An Issue that
names itself under either is an error, as for every relationship. The profile
keeps each file's own `blockedBy` and `blocking` as written.

All field values follow the Issue profile rules. Missing and unexpected
metadata fields are errors; omission never means unsupported or not fetched.

The source owns and derives the remaining profile fields:

| Profile field | Derived from |
|---|---|
| `projectId` | The configured Project, never document metadata. |
| `title` | The level-one heading. |
| `body` | The Markdown following the heading. |
| `origin` | `{ "kind": "markdown" }`. |
| `location` | The repository-relative file path and title line. |

This separation prevents a document from changing Project membership or
forging its provenance and location.

## Collection and failure semantics

An existing empty directory is a fresh empty Issue collection. A missing
configured path is unavailable, not empty. Paths and discovered symlinks that
resolve outside the checkout they are read from are rejected.

Every document must parse and conform before a refresh is accepted. One
malformed record, duplicate Issue Identity, duplicate Issue Number, or read
failure fails the whole new collection. Numbers are unique within the Project;
gaps are valid and Dashpot does not allocate them while the source is
read-only. The common Issue Source lifecycle then reports the last complete
collection as stale when one exists, or unavailable otherwise. An open dashboard
does the same for each page it has loaded, for its counts, and for the Issues it
has resolved, as long as the Project's configuration has not changed. A command
that runs once has no earlier collection. Diagnostics distinguish path, absence,
permission, I/O, malformed syntax, profile, duplicate-identity, and
duplicate-number failures. One about a document that is malformed, is not UTF-8,
does not conform, or lies outside the checkout names its full path.

The executable input example is
[`tests/fixtures/local-markdown/ISSUES.md`](../../tests/fixtures/local-markdown/ISSUES.md),
and its canonical adapter output is
[`fixtures/markdown.json`](fixtures/markdown.json).
