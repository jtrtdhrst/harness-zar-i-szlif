# OpenCode Opik telemetry

This server plugin emits allowlisted session, message and tool lifecycle metadata to the existing private Opik project `multica-zar-i-szlif`. It never sends prompts, responses, tool arguments, errors or filesystem paths. The plugin checks the native Multica run identity and session location before writing. Missing identity, an unknown project or a trace ownership mismatch causes it to drop telemetry.

## Build and installation

The existing GitHub Actions workflow runs tests and builds an npm package on pull requests and pushes to main. Run `npm test` in this directory to reproduce the tests and package build. Run `npm run build` for packaging alone. The tarball is a CI build output; OpenCode installs the same JavaScript source through its native Git plugin loader.

Merge the `plugins` entry from [opencode.json](../opencode.json) into the existing Multica agent's `OPENCODE_CONFIG_CONTENT`. Preserve all other configuration and plugins. The fragment does not change agent settings by itself. OpenCode checks Git branch plugins at startup and periodically for updates. The entry follows protected `main`; use a full commit SHA instead of `main` to pin or roll back. Loading requires access to the repository and npm registry. The plugin creates no service or credential.

## Verification

After merging, enable the entry for one OpenCode-backed agent through native Multica configuration. Check a fresh task's trace and span ownership in Opik, and check that a session without the Multica identity produces no spans. Expand the configuration only after the canary passes. Roll back by removing the entry or pinning a known-good full commit, preserving other agent configuration.
