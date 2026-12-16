---
name: memory
description: Search and curate the repository’s Open Knowledge Format (OKF) bundle. Use before design or contract changes, when explaining decisions or gotchas, and when a session uncovers knowledge worth keeping.
---

# Memory

Search the repository's [Open Knowledge Format (OKF) v0.3](https://github.com/open-knowledge-format/open-knowledge-format/blob/main/SPEC.md)
bundle before making design decisions or changing a contract.
Find the bundle at `agentic.bundle.root` (usually `.okf/`).

Keep durable explanations and evidence in the bundle. Track work and status in
the work tracker. Link to behaviour contracts in `openspec/specs/` and proposed
changes in `openspec/changes/` instead of repeating them.

## Find the relevant concept

Run QMD from the repository root. Search by keyword or ask a question, then
read the full document using the path from the results.

```sh
qmd-knowledge search "migrations"
qmd-knowledge query "When should database migrations run?"
```

For a result at `qmd://okf/gotchas/migrations.md`, run
`qmd-knowledge get qmd://okf/gotchas/migrations.md`. If search is unavailable,
start at the bundle's `index.md`.

- **Scope.** Search this bundle and its declared children. Use the assignment
  for context from a parent scope.
- **Discovery.** Only Markdown files with a nonempty `type` are concepts.
  Skip `index.md`, `log.md` and hidden entries inside the bundle.
- **Paths.** Resolve `/` from the owning bundle root and other local paths
  from the containing file's directory. Apply this to links and path fields.
  Treat paths and symlinks outside the bundle as external. Do not follow
  them on disk through the bundle.
- **Older bundles.** For unversioned or pre-0.3 bundles, an unresolved
  relative path field may also resolve from the bundle root.

## Check the evidence before relying on a result

QMD ranks matches by relevance. Inspect the concept's sources, status,
freshness and verification separately.

- **Status.** Missing `status` defaults to `stable`. Flag drafts and unknown
  statuses as provisional. For `deprecated`, follow `superseded_by` if
  present and check the replacement. Stop on a cycle or missing target.
- **Freshness.** Recheck the evidence at or after `stale_after` or if the
  date is malformed. A missing deadline gives no review date.
- **Verification.** Read `verified` as one event or a list. Ignore events
  missing `by` or `at`. Count only events at or after `generated.at` when
  present. Keep older events as history.

| Current verification events | Trust tier |
| --- | --- |
| At least one `human:` actor | Human-reviewed |
| Only non-human actors, including `team:` | Machine-confirmed |
| None | Unverified |

A meaningful edit can invalidate an earlier review even if the status stays
`stable`. Cite the concept and disclose relevant uncertainty when answering.

## Propose changes through review

Workers return findings and evidence with their result. The repository
coordinator decides what to keep and proposes changes on a branch through
a pull request. Never commit memory directly to the default branch.

- **Draft first.** Keep unconfirmed concepts and agent-authored decisions
  in `draft` until the operator verifies them. Operator review and merge
  promote reviewed concepts to `stable` with human verification.
- **Preserve attribution.** Agents never add or change `human:` entries in
  `generated` or `verified`. If an edit requires changing human authorship,
  leave that update to the operator. Reviewers enforce this manually.
- **Record actual checks.** A coordinator who checked the evidence may add
  its own verification event with its actor and timestamp. Never store
  secrets, credentials or personal data.

## Write one concept per file

Use a descriptive `type` such as `Decision`, `Architecture`, `Convention`,
`Gotcha`, `Reference` or `Playbook`. Lead with the conclusion and explain
why it holds. Use OKF metadata rules for bundle files even when applying
general Markdown guidance.

```markdown
---
type: Gotcha
title: Run migrations before startup
description: The deployment job applies schema changes before replicas start.
tags: [database]
status: draft
generated: { by: "example-agent/model-1", at: "2026-01-01T00:00:00Z" }
sources:
  - id: rollout
    resource: /playbooks/rollout.md
---

Run migrations once in the deployment job. Starting several replicas
at once can otherwise trigger concurrent schema changes.[^rollout]

[^rollout]: [Deployment sequence](/playbooks/rollout.md)
```

- **Provenance.** Use the actual agent/model and time of the last meaningful
  change in `generated`. Leave `generated.at` untouched for formatting and
  link repairs. Use timestamps with an explicit offset. Date-only values
  mean midnight UTC.
- **Sources.** Give each source a `resource`. Match footnote labels to
  source IDs. Use permanent URLs for evidence outside the bundle.
- **Lifecycle.** Set `stale_after` only for a known review deadline.
  Correct errors in place. When retiring or moving a concept, keep the old
  file as `deprecated` and set `superseded_by` to the replacement path if one exists.
- **Metadata.** Use YAML 1.2, unique keys and quoted strings for values
  that resemble numbers or booleans. Preserve unknown fields and unchanged
  formatting. Prefer `x-` for custom keys.

## Maintain the bundle index

List each concept with its link and description in the directory's `index.md`.
Link child directories and use Git for history. Do not create `log.md`.

For new bundles, put `okf_version: "0.3"` in the root index frontmatter.
Optional fields include `title`, `description` and `license`. Preserve existing
root metadata when refreshing listings. Leave subdirectory indexes free of
frontmatter. Check legacy paths before upgrading a bundle's declared version.
