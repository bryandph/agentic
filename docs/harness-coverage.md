# Harness coverage

One MCP registry supplies five harnesses through shared artifacts.

| Harness | MCP delivery |
|---|---|
| Claude Code | Project `.mcp.json`; user `programs.mcp` with native HM integration |
| OpenCode | Project OpenCode config; user `programs.mcp` with native HM integration |
| Codex | Project Codex TOML and user `programs.mcp` with native HM integration |
| Pi | Built-in MCP client; writable user `~/.pi/agent/mcp.json` reconciliation and trusted project `.pi/mcp.json` |
| Antigravity CLI (`agy`) | Project `.agents/mcp_config.json` managed by devenv; user `~/.gemini/config/mcp_config.json` remains workstation-managed |

Pi's native paths, ownership contract, temporary adapter compatibility, and
validation commands are in [Pi delivery](pi.md). There is no extra server
registry or Pi-specific server schema. CLI equivalents remain useful alongside
MCP and appear in generated instructions.

Specialists use one compiled registry body. Claude Code, Codex, OpenCode, and
Antigravity have native agent projections; Pi receives ordinary `/role-<name>`
prompt templates for the current session. The coordinator starts separate
workers in Herdr worktrees (`herdr worktree create`), running creator-neutral
setup before launch.

Antigravity project roles live at `.agents/agents/<name>/agent.md`. They use the
session's model and permission settings; role capabilities are instructions,
not a sandbox. The MCP projection preserves scoped stdio wrappers and maps
remote URLs to `serverUrl`. It carries the public OAuth client ID, not
client-specific scope or callback settings. Verify login and effective scopes
in the client before relying on an OAuth server. Neither projection writes
user configuration or credentials.

For existing projects, ignore `/.agents/mcp_config.json` and `/.agents/agents`
when using these generated artifacts. Keep `.agents/skills/` tracked.
