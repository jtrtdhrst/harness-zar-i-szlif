"""ZARI-321 offline regression for the root-owned Hindsight backend egress unit.

No network, privileged commands, credentials, containers or production writes.
"""
from pathlib import Path
import re
import shlex
import unittest

UNIT = Path(__file__).resolve().parents[2] / "systemd" / "zari-agent-hindsight-egress.service"


class HindsightEgressUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = UNIT.read_text(encoding="utf-8")
        cls.lines = [x.strip() for x in cls.raw.splitlines() if x.strip() and not x.lstrip().startswith("#")]

    def test_systemd_replays_rule_on_boot_and_is_idempotent(self):
        self.assertIn("Type=oneshot", self.lines)
        self.assertIn("RemainAfterExit=yes", self.lines)
        self.assertIn("WantedBy=multi-user.target", self.lines)
        self.assertIn("Before=docker.service", self.lines)
        self.assertNotIn("ExecStop=", self.raw)
        self.assertNotIn("ExecStopPost=", self.raw)

    def test_exact_egress_deny_rules_only(self):
        starts = [s.removeprefix("ExecStart=") for s in self.lines if s.startswith("ExecStart=")]
        self.assertEqual(len(starts), 2, "Exactly two independent rule checks are required")
        ports = set()
        for line in starts:
            self.assertTrue(line.startswith("/bin/sh -c '") and line.endswith("'"))
            probe, insert = line[len("/bin/sh -c '"):-1].split(" || ")
            left = shlex.split(probe)
            right = shlex.split(insert)
            self.assertEqual(left[:3], ["/usr/sbin/iptables", "-C", "OUTPUT"])
            self.assertEqual(right[:4], ["/usr/sbin/iptables", "-I", "OUTPUT", "1"])
            self.assertEqual(left[3:], right[4:], "Inserted rule must equal probed rule")
            tail = left[3:]
            self.assertEqual(tail[:4], ["-m", "owner", "--uid-owner", "997"])
            self.assertEqual(tail[4:6], ["-p", "tcp"])
            self.assertEqual(tail[6], "--dport")
            self.assertEqual(tail[8:], ["-j", "REJECT"])
            self.assertTrue(re.fullmatch(r"[0-9]{1,5}", tail[7]))
            ports.add(int(tail[7]))
        self.assertEqual(ports, {8888, 9999}, "Backend and control-plane must be blocked")

    def test_no_firewall_flush_allow_or_global_identity_change(self):
        for forbidden in ("iptables -F", "iptables -X", "iptables -P", "-j ACCEPT",
                          "--uid-owner 0", "ExecStartPre=", "EnvironmentFile=",
                          "curl ", "wget ", "chmod ", "chown ", "User=multica-zar"):
            with self.subTest(token=forbidden):
                self.assertNotIn(forbidden, self.raw)


if __name__ == "__main__":
    unittest.main()
