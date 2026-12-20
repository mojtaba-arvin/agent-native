import unittest
from measure_t02_candidate_payload import CANDIDATES, SOURCE_SHA, validate_probe

class CandidatePayloadEvidenceTests(unittest.TestCase):
    def fixture(self):
        return {"source":{"source_sha":SOURCE_SHA,"accepted_rust_sha":CANDIDATES["Rust/Tokio + Hyper"]["source_sha"],"accepted_go_sha":CANDIDATES["Go/net/http"]["source_sha"]},
                "files":{name:{"path":item["path"],"size_bytes":1000+i,"sha256":("%064x"%(i+1)),"elf_class":64,"elf_machine":"EM_X86_64"} for i,(name,item) in enumerate(CANDIDATES.items())}}
    def image(self):
        return {"Os":"linux","Architecture":"amd64","Config":{"Labels":{"org.opencontainers.image.revision":SOURCE_SHA}}}
    def test_exact_pins_and_platform_are_accepted(self): validate_probe(self.fixture(),self.image())
    def test_wrong_image_source_is_rejected(self):
        p=self.fixture(); p["source"]["source_sha"]="0"*40
        with self.assertRaisesRegex(ValueError,"image_source_sha_mismatch"): validate_probe(p,self.image())
    def test_wrong_candidate_pin_is_rejected(self):
        p=self.fixture(); p["source"]["accepted_go_sha"]="0"*40
        with self.assertRaisesRegex(ValueError,"candidate_source_pins_mismatch"): validate_probe(p,self.image())
    def test_wrong_platform_is_rejected(self):
        i=self.image(); i["Architecture"]="arm64"
        with self.assertRaisesRegex(ValueError,"linux_amd64"): validate_probe(self.fixture(),i)
    def test_missing_candidate_is_rejected(self):
        p=self.fixture(); del p["files"]["Go/net/http"]
        with self.assertRaisesRegex(ValueError,"exact_rust_go_payload_inventory_required"): validate_probe(p,self.image())
    def test_non_positive_size_is_rejected(self):
        p=self.fixture(); p["files"]["Rust/Tokio + Hyper"]["size_bytes"]=0
        with self.assertRaisesRegex(ValueError,"positive_payload_size_required"): validate_probe(p,self.image())
    def test_malformed_digest_is_rejected(self):
        p=self.fixture(); p["files"]["Go/net/http"]["sha256"]="not-a-digest"
        with self.assertRaisesRegex(ValueError,"payload_sha256_required"): validate_probe(p,self.image())

if __name__=="__main__": unittest.main()
