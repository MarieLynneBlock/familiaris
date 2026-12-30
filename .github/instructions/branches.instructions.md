---
description: How to name and use branches. Read before creating a branch.
applyTo: "**"
---

# Branches

<!-- shared: the same in every book. Change it in bibliotheca first, then copy it to each book. -->

- Work on a branch, not on `main`.
- Name: `type/short-topic`. Use the types in
  [commits.instructions.md](commits.instructions.md), plus:
  - `hotfix` for an urgent fix to something already released
  - `release` for preparing a release, such as `release/v1.2.0`
- As in commits: `feature`, not `feat`; `fix`, not `bug` or `bugfix`; and `docs`
  only for real documentation, not for every Markdown file.
- Pick the type of the branch's main change. Its commits can have other types.
- Lowercase letters, digits and single hyphens only. Dots only in version numbers.
- Put an issue number first, if there is one: `fix/issue-12-short-topic`.
- No tool names as a prefix, such as `claude/` or `copilot/`.
- One topic per branch.

<!-- own: what follows belongs to this book: its scopes, examples and extra rules. -->

## In this book

Examples: `feature/add-break-pattern`, `docs/recall-guide` and `fix/copilot-log-format`.
