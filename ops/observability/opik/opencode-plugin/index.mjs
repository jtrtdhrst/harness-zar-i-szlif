import { Plugin } from "@opencode/plugin";
import { startTelemetry } from "./runtime.mjs";

export default Plugin.define({
  id: "multica-opik-run-telemetry",
  async setup(ctx) {
    const telemetry = startTelemetry(ctx);
    return telemetry.stop;
  },
});
