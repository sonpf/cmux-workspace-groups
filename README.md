# cmux-workspace-groups

A custom multi-agent terminal sidebar builder and per-terminal model/idle state synchronizer for [cmux](https://cmux.dev/) on macOS.

## What It Solves

When running 10–30 parallel coding-agent tabs across Claude Code, Codex, and Gemini CLI inside cmux, the default workspace list makes it hard to tell which tabs are actively working, waiting on human input, or stuck after an `Esc` cancel, and which model + reasoning effort each terminal is running.

## Architecture

- **`build_workspace_groups.py`:** Transforms cmux's local official `workspaces.js` template (without redistributing upstream code) into a 3-tier custom sidebar (`workspace-groups.js`) while preserving native drag-to-reorder, groups, pinning, and context menus:
  1. **Search bar:** Instant filter across workspaces and tab titles.
  2. **Working section:** Surfaces only `needs_input` (`!`), `working` (`◐`), and unread `done` (`✓`) sessions across all workspaces.
  3. **Spaces & Agents sections:** Collapsible workspace rows with per-provider color coding (Claude, Codex, Gemini, and extensible to Grok Build), abbreviated model + effort badges (`ops5.5·md`, `sol6.2·hi`, `nen4·hi`), and elapsed-time indicators.
- **`surface_models.py`:** Runs from a lightweight periodic sync loop (zero LLM calls) to collect per-terminal model/effort metadata from CLI status lines and per-surface config files, encode compact `models:` metadata into workspace descriptions, and emit verified `idle:` reconciliation tokens when a cancelled tab's native hook misses a `Stop` event.

## Usage

```bash
# Build workspace-groups.js from your local cmux workspaces.js template
python3 build_workspace_groups.py \
  /path/to/cmux/Examples/CustomSidebars/workspaces.js \
  ~/.config/cmux/sidebars/workspace-groups.js

# Reload and activate in cmux
cmux sidebar validate workspace-groups
cmux sidebar select workspace-groups
cmux sidebar reload
```

## License

GNU General Public License v3.0 (GPL-3.0), matching the cmux macOS app and sidebar template license.
