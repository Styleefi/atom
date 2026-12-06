---
id: issue-workflow
tier: convention
enforce: claude-md
deployed-to: CLAUDE.md
---

# Issue workflow

The work backlog's SSOT is the project's issue tracker — GitHub Issues or GitLab Issues (the project's CLAUDE.md declares which). Never mirror the backlog into files.

- Find work with `gh issue list` / `gh issue view <n>` (GitLab: `glab issue list` / `glab issue view <n>`).
- A PR/MR that completes an issue links it with `Closes #<n>` in its body — both platforms auto-close on merge, keeping work↔code traceable.
- Progress context a later session must know goes into issue comments, not chat history.
- In anything posted to the tracker or to a PR/MR, write file paths relative to the repository root, not as absolute local paths.
- Duplicate prevention on `issue create` is enforced deterministically by the `issue-duplicate-guard` hook rule; paths that hook cannot see still require a manual search first.
