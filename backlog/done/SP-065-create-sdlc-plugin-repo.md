# SP-065: Create the SDLC Plugin Repo

**Priority**: Medium
**Status**: In Testing
**Fulfils**: n/a (infrastructure)

## Description
Create a separate local git repo that packages the four generic SDLC skills (create-requirement, verify-requirement, list, done) as a Claude Code plugin named `sdlc`. This story only sets up the repo and copies the skills in unchanged; making them project-agnostic is SP-066 and switching ShoppingTracker over is SP-067.

## Acceptance Criteria
- [ ] A new git repo exists at `C:\Users\abihun\Projects\sdlc-plugin` with at least one commit
- [ ] `.claude-plugin/plugin.json` exists with name `sdlc`, a description and a version
- [ ] `skills/create-requirement/`, `skills/verify-requirement/`, `skills/list/` and `skills/done/` each contain a `SKILL.md` copied from ShoppingTracker's `.claude/skills/sdlc-*` folders (content unchanged apart from the frontmatter `name`, which drops the `sdlc-` prefix)
- [ ] A `.claude-plugin/marketplace.json` exists so the plugin can be installed from the local folder path
- [ ] `README.md` documents the backlog conventions the skills assume: `backlog/` and `backlog/done/` folders, `SP-NNN-slug.md` naming, statuses (Open, Ready, In Progress, In Testing, Done), and the `**Last SP number: NNN**` counter line in `CLAUDE.md`
- [ ] The README notes that `done` expects status `In Testing`, which is set by a project's own implement skill

## Notes / Context
- Part of the plan to separate SDLC skills from the project. Order: SP-065, then SP-066, then SP-067.
- Skills become namespaced when loaded from a plugin (`/sdlc:list`, not `/sdlc-list`).
- `sdlc-implement` and `sdlc-deploy` stay in ShoppingTracker because they are tied to its venv, `run_server.py` and the Azure app.
- The plugin repo is local only for now. Pushing it to GitHub is out of scope.
- ShoppingTracker is not modified by this story.

## Implementation Notes
_Filled in when the work is done, before moving to backlog/done/._
