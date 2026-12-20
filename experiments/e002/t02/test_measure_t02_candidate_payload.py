import unittest

from measure_t02_candidate_payload import CANDIDATES, SOURCE_SHA, validate_probe


class CandidatePayloadEvidenceTests(unittest.TestCase):
    def fixture(self):
        files = {}
        for index, (name, item) in enumerate(CANDIDATES.items()):
            component = {
                "path": item["path"],
                "size_bytes": 1000 + index,
                "sha256": ("%064x" % (index + 1)),
                "mode": "0555",
                "elf_class": 64,
                "elf_machine": "EM_X86_64",
            }
            dependencies = []
            if name == "Rust/Tokio + Hyper":
                dependencies = [{
                    "path": "/lib/x86_64-linux-gnu/libc.so.6",
                    "size_bytes": 500,
                    "sha256": "a" * 64,
                    "mode": "0755",
                }]
            dependency_size = sum(entry["size_bytes"] for entry in dependencies)
            files[name] = {
                "component": component,
                "runtime_dependencies": dependencies,
                "component_size_bytes": component["size_bytes"],
                "runtime_dependency_size_bytes": dependency_size,
                "payload_size_bytes": component["size_bytes"] + dependency_size,
                "payload_sha256": "b" * 64,
            }
        return {
            "source": {
                "source_sha": SOURCE_SHA,
                "accepted_rust_sha": CANDIDATES["Rust/Tokio + Hyper"]["source_sha"],
                "accepted_go_sha": CANDIDATES["Go/net/http"]["source_sha"],
            },
            "files": files,
        }

    def image(self):
        return {
            "Os": "linux",
            "Architecture": "amd64",
            "Config": {"Labels": {"org.opencontainers.image.revision": SOURCE_SHA}},
        }

    def test_exact_pins_and_platform_are_accepted(self):
        validate_probe(self.fixture(), self.image())

    def test_wrong_image_source_is_rejected(self):
        probe = self.fixture()
        probe["source"]["source_sha"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "image_source_sha_mismatch"):
            validate_probe(probe, self.image())

    def test_wrong_candidate_pin_is_rejected(self):
        probe = self.fixture()
        probe["source"]["accepted_go_sha"] = "0" * 40
        with self.assertRaisesRegex(ValueError, "candidate_source_pins_mismatch"):
            validate_probe(probe, self.image())

    def test_wrong_platform_is_rejected(self):
        image = self.image()
        image["Architecture"] = "arm64"
        with self.assertRaisesRegex(ValueError, "linux_amd64"):
            validate_probe(self.fixture(), image)

    def test_missing_candidate_is_rejected(self):
        probe = self.fixture()
        del probe["files"]["Go/net/http"]
        with self.assertRaisesRegex(ValueError, "exact_rust_go_payload_inventory_required"):
            validate_probe(probe, self.image())

    def test_non_positive_component_size_is_rejected(self):
        probe = self.fixture()
        probe["files"]["Rust/Tokio + Hyper"]["component"]["size_bytes"] = 0
        with self.assertRaisesRegex(ValueError, "positive_component_size_required"):
            validate_probe(probe, self.image())

    def test_malformed_component_digest_is_rejected(self):
        probe = self.fixture()
        probe["files"]["Go/net/http"]["component"]["sha256"] = "not-a-digest"
        with self.assertRaisesRegex(ValueError, "component_sha256_required"):
            validate_probe(probe, self.image())

    def test_runtime_dependency_bytes_are_included(self):
        probe = self.fixture()
        rust = probe["files"]["Rust/Tokio + Hyper"]
        self.assertEqual(rust["payload_size_bytes"], rust["component_size_bytes"] + rust["runtime_dependency_size_bytes"])
        self.assertGreater(rust["payload_size_bytes"], rust["component_size_bytes"])

    def test_incomplete_dependency_size_is_rejected(self):
        probe = self.fixture()
        probe["files"]["Rust/Tokio + Hyper"]["runtime_dependency_size_bytes"] = 0
        with self.assertRaisesRegex(ValueError, "runtime_dependency_size_mismatch"):
            validate_probe(probe, self.image())


if __name__ == "__main__":
    unittest.main()
