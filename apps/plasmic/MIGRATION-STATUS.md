# Plasmic self-host source — migration status

Upstream target: `plasmicapp/plasmic` @ `ce8093f8faeb1a8d2af259a0c4ffe063a52a27b0`.
The exact pin is enforced by `bootstrap-source.sh`; the public upstream is stored
as the `apps/plasmic/upstream` Git submodule. The WAB Dockerfile is taken directly
from that pin, avoiding drift in copied workspace build inputs. Local deployment
files and the narrow GitHub App devflags patch are applied by the bootstrap step.

This source pin and successful context materialization do not prove image build,
artifact provenance, release authorization, migration safety or production
readiness. Those remain explicitly gated in `release-contract.json`.

From a clean clone of this repository, run:

```bash
bash apps/plasmic/bootstrap-source.sh
```

This generates `.build/plasmic/` from the exact upstream pin plus local overlays.
**Do not directly point Coolify at `apps/plasmic/`**: the deployable source tree is
generated, and release remains blocked pending independent build, review, E2E and
rollback proof. Source changes do not mutate deployments or persistent databases.
Preserve upstream AGPL-3.0 license obligations.
