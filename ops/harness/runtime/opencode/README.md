# OpenCode role permissions

These native OpenCode V2 configuration files mirror the role configurations installed under `/etc/multica/opencode/roles/`. Use the matching file as `OPENCODE_CONFIG` for each Multica role. Preserve the global OpenCode policies and the role's existing native repository and Multica command permissions.

The native read and glob tools are allowed within the active worktree. Grep is denied because its permission resource is the search expression, which cannot enforce credential path exclusions. Search remote source through the assigned GitHub integration and read individual files with the native read tool. External directories and local edits remain denied. Sensitive credential file reads are denied. Agents read source through the assigned native GitHub integration or bound MCP when the worktree does not contain the source. They must not probe shell commands, other worktrees or credential paths. Use the existing native Multica issue commands for handoffs. Routine read-only shell commands for listing the worktree and inspecting Git status, diff, history and tracked files are explicitly allowed. Use native read for file content and glob for path discovery. Use the role-scoped GitHub integration for remote source reads. Revision-pinned contents GET requests with a quoted `?ref=` URL and optional `--jq .content` or `--jq .sha` are supported for assigned repositories. Avoid shell command substitution and local source edits.

## Verification

Compare installed files with the reviewed Git revision. In fresh role sessions, verify a permitted repository read and an assigned MCP read where applicable. Verify that local edits and external directory access are denied, and that read-only roles cannot write repository content. Preserve existing independent review and release permissions.

Install only from the reviewed merged revision, retaining the previous role files for rollback. Existing sessions may retain their loaded configuration. Verify new sessions without interrupting healthy runs. Roll back the role files if positive or negative checks fail.
