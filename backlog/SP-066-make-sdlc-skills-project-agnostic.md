# SP-066: Make the SDLC Plugin Skills Project-Agnostic

**Priority**: Medium
**Status**: Open
**Fulfils**: n/a (infrastructure)

## Description
In the `sdlc-plugin` repo (created in SP-065), remove ShoppingTracker-specific wording and hardcoded assumptions from the four skills so they work in any project that follows the backlog conventions.

## Acceptance Criteria
- [ ] No `SKILL.md` or the README in the plugin mentions "ShoppingTracker"
- [ ] The `done` skill only runs the `Fulfils` and BehaviorSpec gap steps (4a and 4b) when `Specification/BehaviorSpec.md` exists; otherwise it skips them and says so. Likewise for `DataSchema.md` references
- [ ] The `done` skill's commit message no longer hardcodes a `Co-Authored-By` model line (it follows the attribution instructions of the running session)
- [ ] The `done` skill pushes to the repo's current branch (or default branch) instead of a hardcoded `origin main`
- [ ] The `create-requirement` skill stops with a clear message if `CLAUDE.md` has no `**Last SP number: NNN**` line, instead of guessing
- [ ] The skills' descriptions are generic (e.g. "Close a completed story in the current project")
- [ ] The plugin README lists what a project must provide: `backlog/`, `backlog/done/`, `backlog/TEMPLATE.md` (optional) and the counter line
- [ ] Changes are committed in the plugin repo

## Notes / Context
- Depends on SP-065.
- Behaviour in ShoppingTracker must stay the same: it has `BehaviorSpec.md` and a `main` branch, so after SP-067 the flow should look identical to today.
- The `In Testing` status requirement in `done` stays; it is the contract with each project's implement skill.

## Implementation Notes
_Filled in when the work is done, before moving to backlog/done/._
