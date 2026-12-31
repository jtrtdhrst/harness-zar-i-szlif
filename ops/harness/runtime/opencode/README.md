# OpenCode role permissions

These native OpenCode V2 configuration files mirror the role configurations installed under `/etc/multica/opencode/roles/`. Use the matching file as `OPENCODE_CONFIG` for each Multica role. Preserve the global OpenCode policies and the role's existing native repository and Multica command permissions.

The native read, glob and grep tools are allowed within the active worktree. External directories and local edits remain denied. Sensitive credential file reads are denied. Agents read source through the assigned native GitHub integration or bound MCP when the worktree does not contain the source. They must not probe shell commands, other worktrees or credential paths. Use the existing native Multica issue commands for handoffs. Routine read-only shell commands for listing the worktree and inspecting Git status, diff, history and tracked files are explicitly allowed. Use native read, glob and grep for file content and search. Use the role-scoped GitHub integration for remote source reads. Avoid shell command substitution and local source edits.

## Verification

Compare installed files with the reviewed Git revision. In fresh role sessions, verify a permitted repository read and an assigned MCP read where applicable. Verify that local edits and external directory access are denied, and that read-only roles cannot write repository content. Preserve existing independent review and release permissions.

Install only from the reviewed merged revision, retaining the previous role files for rollback. Existing sessions may retain their loaded configuration. Verify new sessions without interrupting healthy runs. Roll back the role files if positive or negative checks fail.
