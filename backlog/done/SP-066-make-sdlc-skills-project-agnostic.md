# SP-066: Make the SDLC Plugin Skills Project-Agnostic

**Priority**: Medium
**Status**: Done
**Fulfils**: n/a (infrastructure)

## Description
In the `sdlc-plugin` repo (created in SP-065), remove ShoppingTracker-specific wording and hardcoded assumptions from the four skills so they work in any project that follows the backlog conventions.

## Acceptance Criteria
- [x] No `SKILL.md` or the README in the plugin mentions "ShoppingTracker"
- [x] The `done` skill only runs the `Fulfils` and BehaviorSpec gap steps (4a and 4b) when `Specification/BehaviorSpec.md` exists; otherwise it skips them and says so. Likewise for `DataSchema.md` references
- [x] The `done` skill's commit message template contains no hardcoded `Co-Authored-By` model name; it says to add attribution lines only if the session's own instructions specify them
- [x] The `done` skill pushes the current branch (`git push`, or `git push -u origin <current-branch>` when no upstream is set) instead of a hardcoded `git push origin main`
- [x] The `create-requirement` skill stops with a clear message if `CLAUDE.md` has no `**Last SP number: NNN**` line, instead of guessing
- [x] The skills' descriptions are generic (e.g. "Close a completed story in the current project")
- [x] The plugin README lists what a project must provide: `backlog/`, `backlog/done/`, `backlog/TEMPLATE.md` (optional) and the counter line
- [x] Changes are committed in the plugin repo

## Notes / Context
- Depends on SP-065.
- Behaviour in ShoppingTracker must stay the same: it has `BehaviorSpec.md` and a `main` branch, so after SP-067 the flow should look identical to today.
- The `In Testing` status requirement in `done` stays; it is the contract with each project's implement skill.

## Implementation Notes
Completed 2026-12-09. The work was done in the plugin repo, so the notes below describe that repo (commit `99c4e26` in https://github.com/andrew-git-account/sdlc-plugin) rather than a ShoppingTracker diff.

- `skills/create-requirement/SKILL.md`: generic description; stops with a clear message if CLAUDE.md or the `**Last SP number: NNN**` line is missing, instead of guessing.
- `skills/done/SKILL.md`: generic description; Steps 4a and 4b are skipped (with a message) when `Specification/BehaviorSpec.md` / `DataSchema.md` do not exist; hardcoded `Co-Authored-By: Claude Sonnet 4.6` line replaced by "add attribution only if the session's instructions specify it"; `git push origin main` replaced by `git push` (or `git push -u origin <current-branch>` when no upstream); the "Run /sdlc-implement first" message made generic.
- `skills/list/SKILL.md`, `skills/verify-requirement/SKILL.md`: generic descriptions; examples use `/sdlc:` command names.
- `README.md`: new "What a project must provide" section.
- Before implementing, two acceptance criteria were tightened (exact push behaviour and attribution wording).
- Verification: a search of the plugin repo finds no "ShoppingTracker", "Sonnet", "origin main" or `/sdlc-` text. The skills were not run; the new behaviour is exercised for real in SP-067.
- No ShoppingTracker code changed; no tests added or affected.
