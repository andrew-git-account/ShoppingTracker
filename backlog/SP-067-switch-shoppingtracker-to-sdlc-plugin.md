# SP-067: Switch ShoppingTracker to the SDLC Plugin

**Priority**: Medium
**Status**: Open
**Fulfils**: n/a (infrastructure)

## Description
Install the local `sdlc` plugin in ShoppingTracker, remove the four local copies of the moved skills, and update project documentation to the new plugin command names.

## Acceptance Criteria
- [ ] `.claude/settings.json` registers the local plugin marketplace and enables the `sdlc` plugin
- [ ] `.claude/skills/sdlc-create-requirement`, `sdlc-verify-requirement`, `sdlc-list` and `sdlc-done` are deleted from ShoppingTracker
- [ ] `.claude/skills/sdlc-implement` and `sdlc-deploy` remain and still work
- [ ] `/sdlc:list` prints the backlog table correctly in ShoppingTracker
- [ ] `/sdlc:verify-requirement` runs against an existing SP and reports a verdict
- [ ] `/sdlc:create-requirement` creates a throwaway SP and bumps the counter in `CLAUDE.md`; the throwaway SP and counter change are then reverted
- [ ] `CLAUDE.md` workflow section and the `sdlc-implement`/`sdlc-deploy` skills refer to the new command names (`/sdlc:verify-requirement`, `/sdlc:done`, etc.) wherever they mention the moved skills
- [ ] `/sdlc:done` is exercised on this story itself as the final check and closes it correctly

## Notes / Context
- Depends on SP-065 and SP-066.
- Closing this story with `/sdlc:done` is the end-to-end test of the whole separation.
- The plugin is installed from the local folder path `C:\Users\abihun\Projects\sdlc-plugin`.
- Restart of the Claude Code session is probably needed for the plugin to load.

## Implementation Notes
_Filled in when the work is done, before moving to backlog/done/._
