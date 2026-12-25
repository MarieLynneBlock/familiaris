---
description: How to write pull requests. Read before opening or editing one.
applyTo: "**"
---

# Pull requests

- Open a pull request only when asked. Target `main` unless told otherwise.
- Title: `type(scope): description`, such as `feature(patterns): add a break pattern`. Use
  the types in [commits.instructions.md](commits.instructions.md) and pick the
  one for the main change.
- Body:
  - `## Summary`: what changed and why, in short bullets.
  - `## Validation`: what was run and the result. Say what was not checked.
- If it builds on another open pull request, name it and say which to merge first.
- This repository is public: no real figures, notes or log lines, also not in
  screenshots or pasted output.
- No AI attribution, such as "Generated with" lines.
