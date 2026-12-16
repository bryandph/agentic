---
name: writing-human-readable-docs
description: Write, audit, and refactor technical documentation, READMEs, and knowledge-base notes so they are concise, scannable, and clear for human readers without sacrificing machine parsability. Use when creating or editing Markdown docs, guides, runbooks, or system notes.
---

# Rules for Human-Readable Documentation

Apply these rules whenever drafting, revising, or reviewing Markdown documentation.

## 1. Structure & Progressive Disclosure
* **Lead with the answer.** Put the purpose, core command, or conclusion in the first one to two sentences under every heading.
* **Use descriptive, hierarchical headings.** Never skip heading levels (`H1` -> `H2` -> `H3`). Write headings that summarize the section's content rather than vague labels like "Overview" or "Details."
* **One idea per paragraph.** Keep paragraphs to 3 lines or fewer. Split multi-step explanations into numbered lists or short subsections.
* **Keep files modular.** Split documents exceeding ~300–500 lines into focused topic files linked from an index or `README.md`.

## 2. Clarity & Voice
* **Use active voice and imperative verbs.** Write *"Run `deploy.sh`"* instead of *"The deployment script should be run by the user."*
* **Prefer simple, concrete words.** Replace formal filler (*utilize*, *facilitate*, *in order to*) with plain verbs (*use*, *help*, *to*).
* **Eliminate conversational padding.** Cut throat-clearing phrases (*"It is important to note that..."*, *"As mentioned earlier..."*, *"Simply..."*, *"Obviously..."*).
* **State implicit context explicitly.** Define acronyms on first use, specify file paths, and state prerequisites upfront so sections stand alone without guesswork.
* **Maintain consistent terminology.** Pick one term per concept (e.g., always *workspace*, never alternating with *folder* or *project*) and stick to it throughout.

## 3. Scannability & Formatting
* **Bold key lead-ins in lists.** Start bullet points with a bolded phrase or term so readers can skim down the left margin.
* **Use tables for comparisons.** Whenever comparing 3 or more items across shared attributes (flags, config options, trade-offs), use a Markdown table instead of nested bullets.
* **Keep code blocks copy-paste ready.** Include exact commands, expected outputs, and required imports. Do not embed placeholder comments that break execution unless clearly marked.
* **Use semantic callouts sparingly.** Reserve blockquotes or admonitions (`> **Note:**`, `> **Warning:**`) strictly for destructive actions, edge cases, or security constraints.

## 4. Machine & Tool Friendliness
* **Include minimal YAML frontmatter.** When documenting a knowledge base or repository, start files with clean metadata (`title`, `description`, `tags`, `updated`) to support deterministic indexing.
* **Use relative links.** Link to sibling files and assets with relative paths (`./setup.md`) rather than hardcoded URLs so docs remain portable across local editors and git repos.
* **Avoid raw HTML.** Stick to standard CommonMark / GitHub Flavored Markdown so files render cleanly in terminals, static site generators, and Markdown note apps.

## Audit Checklist
Before finalizing any document, verify:
1. Can a reader find the primary command or answer within 5 seconds of opening the file?
2. Are all passive constructions, filler words, and ambiguous pronouns (*it*, *this*, *they* without a clear noun) removed?
3. Are every file path, flag, and code snippet verified and syntactically valid?
