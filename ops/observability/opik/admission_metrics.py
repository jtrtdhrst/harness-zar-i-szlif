#!/usr/bin/env python3
"""Safe enum-only classification of Multica native run admission failures.

Never export exception bodies, provider credentials, run messages or model prompts.
This classifies native terminal admission error text; it does NOT prove root cause.
"""
def classify_run(run):
    status = run.get("status")
    if status == "completed":
        return {"run_failure_class": "none"}
    if status == "cancelled":
        # Audit-only enum: cancellation actor and execution phase. Do not export
        # any native error, identity, message body or provider response.
        actor_obj = run.get("cancelled_by")
        actor = actor_obj.get("type") if isinstance(actor_obj, dict) else None
        actor = actor if actor in {"member", "agent", "system"} else "unknown"
        phase = "running" if run.get("started_at") else "before_start"
        return {"run_failure_class": "cancelled_" + actor + "_" + phase}
    if status != "failed":
        return {"run_failure_class": "unavailable"}
    error = run.get("error")
    if not isinstance(error, str):
        return {"run_failure_class": "failed_unclassified"}
    # Only literal known error-code families: NO raw string or provider key ever exported.
    if "model_resolution_failed" in error:
        family = "model_resolution_failed"
    elif "admitted_turn_failed" in error:
        family = "admitted_turn_failed"
    elif "unknown_execution" in error and ("session/resume" in error or "session/prompt" in error):
        family = "session_unknown_execution"
    elif "No usable credentials" in error:
        family = "provider_credentials_unavailable"
    else:
        family = "failed_unclassified"
    return {"run_failure_class": family}

def admission_scores(meta):
    cls = meta.get("run_failure_class")
    if cls == "session_unknown_execution":
        # The previous turn may have persisted effects; do not blindly retry.
        return {"multica_admission_failure_detected": 0.0,
                "multica_session_reconcile_required": 1.0}
    return {"multica_admission_failure_detected": 1.0} if cls in {
        "model_resolution_failed", "admitted_turn_failed",
        "provider_credentials_unavailable"
    } else {}

if __name__ == "__main__":
    vectors = {
        "hermes model_resolution_failed: secret-value-must-not-leak": "model_resolution_failed",
        "hermes session/prompt: admitted_turn_failed": "admitted_turn_failed",
        "hermes session/resume error unknown_execution": "session_unknown_execution",
        "hermes session/prompt error unknown_execution (state uncertain)": "session_unknown_execution",
        "No usable credentials found for provider": "provider_credentials_unavailable",
        "Unhandled internal exception sensitive-data": "failed_unclassified",
    }
    for raw, expected in vectors.items():
        out = classify_run({"status":"failed", "error":raw})
        assert out["run_failure_class"] == expected
        assert raw not in str(out)
        if expected == "session_unknown_execution":
            assert admission_scores(out) == {
                "multica_admission_failure_detected":0.0,
                "multica_session_reconcile_required":1.0}
        elif expected != "failed_unclassified":
            assert admission_scores(out) == {"multica_admission_failure_detected":1.0}
        else:
            assert admission_scores(out) == {}
    assert classify_run({"status":"completed"}) == {"run_failure_class":"none"}
    assert classify_run({"status":"cancelled"}) == {"run_failure_class":"cancelled_unknown_before_start"}
    for actor in ("member", "system", "agent"):
        for running in (False, True):
            datum = {"status":"cancelled","cancelled_by":{"type":actor,"id":"PRIVATE"}}
            if running:
                datum["started_at"]="2026-11-21T10:00:00Z"
            out = classify_run(datum)
            assert out == {"run_failure_class":"cancelled_" + actor + ("_running" if running else "_before_start")}
            assert "PRIVATE" not in str(out)
            assert admission_scores(out) == {}
    assert classify_run({"status":"cancelled","cancelled_by":"malformed"}) == {"run_failure_class":"cancelled_unknown_before_start"}
    assert admission_scores(classify_run({"status":"cancelled"})) == {}
    assert classify_run({"status":"failed", "error":None})["run_failure_class"] == "failed_unclassified"
    print("ADMISSION_SAFE_ENUM_TESTS PASS")
