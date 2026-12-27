from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
ROADMAP = (ROOT / "research" / "M3_PREFLIGHT.md").read_text(encoding="utf-8")


class M3PreflightRoadmapTests(unittest.TestCase):
    def test_internal_network_and_container_owned_evaluator_contract_are_recorded(self):
        for expected in (
            "per-job Docker internal network",
            "172.30.0.0/28",
            "172.30.0.2:5432",
            "no host-published port",
            "container-owned evaluator",
            "sanitized score and custody attestations",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, ROADMAP)

    def test_owner_provisioning_and_remote_wireguard_are_not_current_prerequisites(self):
        self.assertIn("requires no owner-provisioned database", ROADMAP)
        self.assertIn("not required for the current design", ROADMAP)
        self.assertIn("digest-pinned evaluator container", ROADMAP)
        self.assertIn("short-lived packages:read", ROADMAP)
        self.assertNotIn("Owner-provision the private PostgreSQL service/dataset", ROADMAP)
        self.assertNotIn("provision a reachable WireGuard gateway", ROADMAP)

    def test_host_never_receives_database_dsn_and_cohort_remains_fail_closed(self):
        self.assertIn("host passes an ephemeral admin password but no DSN", ROADMAP)
        self.assertIn("Host runner never receives a DSN or database route", ROADMAP)
        self.assertIn("qualification_eligible=false", ROADMAP)
        self.assertIn("no real qualification cohort dispatched", ROADMAP)
        self.assertIn("No paid API/GPU workload is authorized", ROADMAP)

    def test_current_topology_supersedes_legacy_wireguard_contract(self):
        self.assertIn("current active policy supersedes the loopback host path", ROADMAP)
        self.assertIn("per-job Docker internal network and container-owned DSNs", ROADMAP)
        self.assertNotIn("M3_EVALUATOR_WIREGUARD_CONFIG", ROADMAP)
        self.assertNotIn("M3_EVALUATOR_DATABASE_CIDR", ROADMAP)


if __name__ == "__main__":
    unittest.main()
