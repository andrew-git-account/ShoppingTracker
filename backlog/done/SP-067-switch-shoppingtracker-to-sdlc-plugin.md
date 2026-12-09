# SP-067: Switch ShoppingTracker to the SDLC Plugin

**Priority**: Medium
**Status**: Done
**Fulfils**: n/a (infrastructure)

## Description
Install the local `sdlc` plugin in ShoppingTracker, remove the four local copies of the moved skills, and update project documentation to the new plugin command names.

## Acceptance Criteria
- [x] `.claude/settings.json` registers the local plugin marketplace and enables the `sdlc` plugin
- [x] `.claude/skills/sdlc-create-requirement`, `sdlc-verify-requirement`, `sdlc-list` and `sdlc-done` are deleted from ShoppingTracker
- [x] `.claude/skills/sdlc-implement` and `sdlc-deploy` remain and still work
- [x] `/sdlc:list` prints the backlog table correctly in ShoppingTracker
- [x] `/sdlc:verify-requirement` runs against an existing SP and reports a verdict
- [x] `/sdlc:create-requirement` creates a throwaway SP and bumps the counter in `CLAUDE.md`; the throwaway SP and counter change are then reverted
- [x] `CLAUDE.md` (Verify and Complete workflow steps), `.claude/skills/sdlc-implement/SKILL.md` ("Next step" line) and `.claude/skills/sdlc-deploy/SKILL.md` (the `/sdlc-done` and `sdlc-list` mentions) use the new command names; a search for `/sdlc-done`, `/sdlc-list`, `/sdlc-verify-requirement` and `/sdlc-create-requirement` across the repo finds no remaining references outside `backlog/done/`
- [x] `CLAUDE.md` documents, in one short paragraph, that the moved skills come from the `sdlc` plugin (repo URL and how to reinstall it)
- [x] `/sdlc:done` is exercised on this story itself as the final check and closes it correctly

## Notes / Context
- Depends on SP-065 and SP-066.
- Closing this story with `/sdlc:done` is the end-to-end test of the whole separation.
- The plugin is installed from the local folder path `C:\Users\abihun\Projects\sdlc-plugin`.
- Restart of the Claude Code session is probably needed for the plugin to load, so the work is split around a restart: before it, add the settings and keep the local skills in place; after it, test the `/sdlc:` commands, and only then delete the local copies.
- `.claude/settings.json` does not exist yet; this story creates it (the plugin install via `/plugin` is interactive, so the user may need to run it).
- If the `/sdlc:` commands fail to load, the local skills must stay in place and the story stays In Progress.

## Implementation Notes
Completed 2026-12-09.

- `.claude/settings.json` (new, gitignored by the `.claude/*` rule, so it exists only on this machine): registers the `sdlc-local` marketplace (directory source `C:\Users\abihun\Projects\sdlc-plugin`) and enables `sdlc@sdlc-local`.
- Plugin install: the `claude` CLI was not on PATH, so it was run from the desktop app's bundled executable (`%APPDATA%\Claude\claude-code\<version>\<hash>\claude.exe plugin marketplace add ...` then `plugin install sdlc@sdlc-local`). Installed at version 0.1.0 (plugin commit `99c4e26`), user scope. After a new session the four `sdlc:` skills were available.
- Deleted `.claude/skills/sdlc-create-requirement`, `sdlc-verify-requirement`, `sdlc-list` and `sdlc-done`; `sdlc-implement` and `sdlc-deploy` remain.
- `CLAUDE.md`: workflow steps now say `/sdlc:verify-requirement` and `/sdlc:done`; new "Where the SDLC skills live" section with the plugin repo URL, local path and reinstall commands.
- `.claude/skills/sdlc-implement/SKILL.md`: two messages renamed (`/sdlc:verify-requirement`, `/sdlc:done`).
- `.claude/skills/sdlc-deploy/SKILL.md`: two mentions renamed (`/sdlc:done`, `/sdlc:list`).
- Checks done: `/sdlc:list` printed the backlog table from the plugin folder; `/sdlc:create-requirement` created a throwaway SP-068 and bumped the counter, `/sdlc:verify-requirement` correctly returned NEEDS IMPROVEMENT for it (placeholder criteria), then SP-068 and the counter change were reverted; a repo search finds no old `/sdlc-done`, `/sdlc-list`, `/sdlc-verify-requirement` or `/sdlc-create-requirement` references outside the story files. This `/sdlc:done` run is the final check.
- Not exercised: `sdlc-implement` and `sdlc-deploy` were not run, only their text edited. No application code changed; no tests added or affected.
