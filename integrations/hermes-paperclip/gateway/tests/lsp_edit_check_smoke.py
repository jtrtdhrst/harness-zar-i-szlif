"""Exercise Hermes' native LSP edit-check path with an isolated stdio peer.

The peer is a deterministic protocol fixture, not a language server or semantic
analysis claim. Real language-server availability is a separate runtime gate.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile

from agent.lsp.manager import LSPService
from agent.lsp.servers import ServerDef, SpawnSpec


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="zari506-lsp-") as temporary:
        workspace = Path(temporary)
        source = workspace / "sample.py"
        source.write_text("value = 1\n", encoding="utf-8")
        subprocess.run(["git", "init", "--quiet", str(workspace)], check=True)
        peer = Path("/tests/lsp_protocol_server.py")

        server = ServerDef(
            server_id="zari506-protocol-smoke",
            extensions=(".py",),
            resolve_root=lambda _file, root: root,
            build_spawn=lambda root, _context: SpawnSpec(
                command=[sys.executable, str(peer)],
                workspace_root=root,
                cwd=root,
                env={"PATH": os.environ.get("PATH", "")},
            ),
            description="deterministic gateway CI protocol fixture",
        )
        service = LSPService(
            enabled=True,
            wait_mode="document",
            wait_timeout=8,
            install_strategy="off",
            extra_servers=[server],
            trusted_workspaces=[str(workspace)],
            exclude_roots=[],
        )
        try:
            future = service.start_edit_check(
                str(source), pre_text="value = 0\n", post_text="value = 1\n"
            )
            if future is None:
                raise AssertionError("native LSP edit check did not select the fixture server")
            result = future.result(timeout=30)
            diagnostics = getattr(result, "diagnostics", None)
            if diagnostics is None:
                raise AssertionError(f"native LSP edit check returned no verdict: {result!r}")
            if not any("synthetic LSP diagnostic received" in str(item) for item in diagnostics):
                raise AssertionError(f"native LSP diagnostic was not returned: {result!r}")
        finally:
            service.shutdown()


if __name__ == "__main__":
    main()
