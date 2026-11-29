# Native Multica daemon task capacity — zar-prod

The native Hermes runtime is registered with `max_concurrent_tasks=10`, but the running `multica-daemon-zar-prod.service` may still have `MULTICA_DAEMON_MAX_CONCURRENT_TASKS=6` in the existing `10-runtime-safety.conf`. The Git-backed `60-concurrency.conf` is a **narrowly scoped** systemd user-unit override; it changes neither Multica/Hermes application source nor the release/security policy. The daemon's real task limit is authoritative for admission.

## Admission

1. Confirm the exact reviewed commit is merged to `main`, required CI passes and current checkout contains the same file/SHA. Do not use an unreviewed local copy.
2. Check active task count with `multica --profile zar-prod daemon status --output json`; **do not restart if any tasks are active** or task handoffs cannot be recovered. Verify RAM/swap/disk headroom and current release/security HOLD. The registered runtime limit must still be 10.
3. Install the reviewed file as the service-user-owned `~/.config/systemd/user/multica-daemon-zar-prod.service.d/60-concurrency.conf` (systemd user unit; no host networking or privileged daemon bridge). Verify the installed file equals Git HEAD byte for byte. Do not modify `10-runtime-safety.conf` or other overrides.
4. With active task count zero and all gates satisfied, use native `systemctl --user daemon-reload` then `systemctl --user restart multica-daemon-zar-prod.service`. Verify `systemctl --user is-active`, native daemon `status`, effective daemon process environment **only for the non-secret concurrency key**, and a real task admission/read-only run with native run IDs.
5. Roll back by removing only this Git-backed override, reloading/restarting the native user service in a safe zero-active-task window, verifying that the old value 6 is effective, and restoring the service's previous healthy state. Keep the reviewed SHA and recorded live revision in the release receipt.

No custom watchdog, timer, source patch, forced release, status-only unblock or task cancellation is authorized by this change.
