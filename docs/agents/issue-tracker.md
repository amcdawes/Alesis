# Issue tracker: GitHub

Issues and specs live in this repository's GitHub Issues. Use `gh` for issue operations.
Keep issue evidence and supporting research in the repository, not in session storage.

## Conventions

- Create: `gh issue create --title "..." --body "..."`; use a heredoc for multiline bodies.
- Read: `gh issue view <number> --json number,title,body,labels,comments`.
- List: `gh issue list --state open --json number,title,body,labels,comments`, filtering by label and state as needed.
- Sub-issues: `gh issue create --parent <parent> ...` or `gh issue edit <parent> --add-sub-issue <child>`; where unavailable, put `Part of #<parent>` at the top of the child body.
- Dependencies: use `gh issue create --blocked-by <numbers> ...` or `gh issue edit <child> --add-blocked-by <blocker>`. Where unavailable, put `Blocked by: #<n>` at the top of the child body. A ticket is unblocked when every blocker is closed.
- Count open blockers: `gh api repos/<owner>/<repo>/issues/<n> --jq .issue_dependencies_summary.blocked_by`.
- Comment: `gh issue comment <number> --body "..."`.
- Labels: `gh issue edit <number> --add-label "..."` or `--remove-label "..."`.
- Close: post the explanation as a comment, then run `gh issue close <number>`.

Before creating the first issue in a session, check `gh repo view --json nameWithOwner`; confirm with the user if the target is not their repository. Never file issues in the skills repository unless the user owns it.

## Pull requests as a triage surface

**PRs as a request surface: no.** Change this flag to `yes` if external PRs should enter the triage queue. GitHub shares issue and PR numbers; resolve ambiguous references before acting.

## Skill operations

- Publish to the issue tracker: create a GitHub issue.
- Fetch the relevant ticket: read the issue and comments.
- Wayfinding: use a `wayfinder:map` issue and linked sub-issues, with `wayfinder:<type>` labels. Record dependencies using GitHub's native issue dependencies where available; otherwise use `Part of` and `Blocked by` lines. Claim a ticket by assigning it to yourself; resolve it with a comment, close it, and add its outcome to the map.
