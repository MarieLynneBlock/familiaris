---
description: How to write semantic commit messages, with the full list of types. Read before committing.
applyTo: "**"
---

# Commits

<!-- shared: the same in every book. Change it in bibliotheca first, then copy it to each book. -->

Format: `type(scope): description`. This is
[Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/), with one
house rule: `feature` instead of `feat`. Bugs are always `fix`, never `bug`.

## Types

| Type | Use for |
|---|---|
| `feature` | Something new for the user of the project |
| `fix` | A bug fix |
| `docs` | Real documentation only, such as a README or guide |
| `refactor` | Code restructured, with no fix and no new behaviour |
| `perf` | Better performance |
| `test` | Tests added or corrected |
| `style` | Formatting only, with no change in meaning |
| `build` | Build system or dependencies |
| `ci` | CI configuration and scripts |
| `chore` | Maintenance that fits no other type |
| `revert` | Undoing an earlier commit |

- Use the most specific type; `chore` is the last resort.
- Where the Markdown is the product, such as a skill or an agent, use `feature`,
  `fix` or `refactor`. Keep `docs` for text about the project.

## Writing the message

- Scope: the part being changed. Always give one. For a first commit, use the main
  part of the project.
- Description: imperative, lowercase first word, no full stop. Start with a plain
  verb such as `add`, `fix` or `explain`, and name what changed. No taglines.
- Keep the first line under 100 characters.
- Add a body only when the reason is not clear from the first line.
- Breaking change: put `!` before the colon and explain it in a
  `BREAKING CHANGE:` footer.
- Revert: `revert: <first line of the reverted commit>`, with its hash in the body.
- Keep commits small and focused: one change each.
- No AI attribution, such as `Co-Authored-By` lines.

<!-- own: what follows belongs to this book: its scopes, examples and extra rules. -->

## In this book

- Scopes: such as `collect`, `patterns` or `readme`.
- No AI attribution also when your tool adds it by default. The pre-push hook stops these
  commits. Rewrite them; never skip the hook with `--no-verify`.

Examples:

- `feature(patterns): add a pattern for long stretches`
- `fix(collect): skip prompts sent by a script`
- `docs(readme): explain the recall check`
- `feature(patterns)!: rename the metric field`
