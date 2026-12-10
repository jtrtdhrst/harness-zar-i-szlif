#!/usr/bin/env python3
"""Offline regression tests for the owned Alpha Moves Shorts intake."""
import json
import re
import sqlite3
import tempfile
import types
import unittest
from pathlib import Path

SOURCE = Path(__file__).with_name("owner_video_job.py")
OLD = "11111111-2222-3333-4444-555555555555"
NEW = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SHA = "f" * 64
VIDEO = "QA9MRGM7R10"
SHORT = "XYZabc12345"

class FakeHTTPError(Exception):
    def __init__(self, status):
        super().__init__(str(status))
        self.response = types.SimpleNamespace(status_code=status)

class FakeResponse:
    def raise_for_status(self): pass
    def json(self):
        return {"job_id": NEW, "status": "queued"}

def load(root):
    source = SOURCE.read_text(encoding="utf-8")
    source = source.replace("import requests\n", "", 1)
    source = source.replace(
        "imp=mod('own_media_importer','/home/n8n-dl/bin/youtube_r2_ingest.py')",
        "imp=FAKE_IMP", 1)
    source = source.replace(
        "transfer=mod('r2_owned_transfer','/home/n8n-dl/bin/r2_to_openshorts.py')",
        "transfer=FAKE_TRANSFER", 1)
    imported = types.SimpleNamespace(
        CHANNEL="expected-channel", VIDEO_RE=re.compile(r"^[A-Za-z0-9_-]{11}$"),
        inspect_owned_video=lambda _: {
            "channel_id": "expected-channel", "durationSeconds": 580},
        existing=lambda _: {"sha256": SHA, "size": 1_500_000})
    calls = {"posts": 0, "transfers": 0}
    def transfer(_):
        calls["transfers"] += 1
        return {"sha256": SHA, "sizeBytes": 1_500_000, "upload_id": OLD}
    def post(*_, **__):
        calls["posts"] += 1
        return FakeResponse()
    ns = {
        "__name__": "owner_video_job_test", "FAKE_IMP": imported,
        "FAKE_TRANSFER": types.SimpleNamespace(transfer=transfer),
        "requests": types.SimpleNamespace(HTTPError=FakeHTTPError, post=post),
    }
    exec(compile(source, str(SOURCE), "exec"), ns)
    ns["ROOT"] = root
    ns["DELIVERY_DB"] = root / "delivery.sqlite"
    ns["verify_official_feed"] = lambda _: {"channel_id": "expected-channel", "durationSeconds": 580}
    ns["get_job"] = lambda _: {"status": "completed"}
    return types.SimpleNamespace(ns=ns, importer=imported, calls=calls)

class OwnerVideoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "skipped").mkdir()
        self.fx = load(self.root)
        self.n = self.fx.ns

    def skipped(self, video, duration):
        (self.root / "skipped" / (video + ".json")).write_text(json.dumps({
            "video_id": video, "channel_id": "expected-channel",
            "durationSeconds": duration}))

    def test_short_under_seven_minutes_stays_excluded(self):
        self.skipped(SHORT, 360)
        result = self.n["ensure"](SHORT, "chart")
        self.assertEqual(result["status"], "ignored_short")
        self.assertEqual(self.fx.calls["posts"], 0)

    def test_historical_580_second_video_becomes_eligible(self):
        self.skipped(VIDEO, 580)
        result = self.n["ensure"](VIDEO, "chart")
        self.assertEqual(result["status"], "ready_for_dispatch")
        self.assertEqual(self.fx.calls["posts"], 1)
        self.assertTrue((self.root / (VIDEO + ".json")).is_file())

    def test_dispatch_is_idempotent(self):
        self.skipped(VIDEO, 580)
        first = self.n["ensure"](VIDEO, "chart")
        self.n["mark"](VIDEO, first["existing_job_id"])
        again = self.n["ensure"](VIDEO, "chart")
        self.assertEqual(again["status"], "already_dispatched")
        self.assertEqual(self.fx.calls["posts"], 1)

    def test_foreign_source_denied(self):
        self.fx.importer.inspect_owned_video = lambda _: {
            "channel_id": "wrong-channel", "durationSeconds": 580}
        self.n["verify_official_feed"] = lambda _: {"channel_id": "wrong-channel", "durationSeconds": 580}
        with self.assertRaisesRegex(ValueError, "ownership mismatch"):
            self.n["ensure"](VIDEO, "chart")

    def test_expired_acknowledged_source_has_one_bounded_retry(self):
        path = self.root / (VIDEO + ".json")
        path.write_text(json.dumps({
            "video_id": VIDEO, "job_id": OLD, "r2_sha256": SHA,
            "r2_size": 1_500_000, "delivered_at": "2026-12-08T11:03:58Z",
            "quality_retry_generation": 0}))
        self.n["get_job"] = lambda _: (_ for _ in ()).throw(FakeHTTPError(404))
        self.assertEqual(self.n["retry_quality"](VIDEO)["status"], "quality_retry_queued")
        self.assertEqual(self.n["retry_quality"](VIDEO)["status"], "quality_retry_already_issued")
        data = json.loads(path.read_text())
        self.assertEqual(data["job_id"], NEW)
        self.assertEqual(data["previous_job_id"], OLD)
        self.assertEqual(self.fx.calls["transfers"], 1)

    def test_expired_unacknowledged_source_fails_closed(self):
        path = self.root / (VIDEO + ".json")
        path.write_text(json.dumps({
            "video_id": VIDEO, "job_id": OLD, "r2_sha256": SHA,
            "r2_size": 1_500_000, "delivered_at": None,
            "quality_retry_generation": 0}))
        self.n["get_job"] = lambda _: (_ for _ in ()).throw(FakeHTTPError(404))
        with self.assertRaises(FakeHTTPError):
            self.n["retry_quality"](VIDEO)
        self.assertEqual(self.fx.calls["transfers"], 0)

    def test_delivery_receipt_not_equal_to_dispatch(self):
        no_batch = self.n["inspect_downstream_delivery"](VIDEO)
        self.assertEqual(no_batch["status"], "unverified_missing_delivery_db")
        db = sqlite3.connect(self.n["DELIVERY_DB"])
        db.executescript(
            "CREATE TABLE batches(source TEXT PRIMARY KEY,target INTEGER);"
            "CREATE TABLE items(source TEXT,state TEXT);")
        url = "https://www.youtube.com/watch?v=" + VIDEO
        db.execute("INSERT INTO batches VALUES (?,3)", (url,))
        db.executemany("INSERT INTO items VALUES (?,?)",
                       [(url, v) for v in ("rejected", "rejected", "rejected")])
        db.commit()
        self.assertEqual(self.n["inspect_downstream_delivery"](VIDEO)["status"], "shortfall")
        db.execute("DELETE FROM items")
        db.executemany("INSERT INTO items VALUES (?,?)",
                       [(url, "delivered") for _ in range(3)])
        db.commit()
        db.close()
        verified = self.n["inspect_downstream_delivery"](VIDEO)
        self.assertEqual(verified["status"], "verified_complete")
        self.assertEqual(verified["delivered"], 3)

if __name__ == "__main__":
    unittest.main(verbosity=2)
