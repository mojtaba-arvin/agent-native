from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "deploy" / "agent-native-site"


class AgentNativeWebsiteTests(unittest.TestCase):
    def test_entry_point_and_canonical_domain(self):
        html = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn('<link rel="canonical" href="https://agentnative.cv/">', html)
        self.assertIn('href="styles.css?v=3"', html)

    def test_local_brand_assets_exist(self):
        for relative in (
            "styles.css",
            "brand/app-icon-rounded-256.svg",
            "brand/favicon-32x32.png",
            "brand/apple-touch-icon.png",
            "brand/banner-1200x630.png",
            "brand/logo-1024.png",
        ):
            with self.subTest(asset=relative):
                self.assertTrue((SITE / relative).is_file(), relative)

    def test_custom_domain_file(self):
        self.assertEqual((SITE / "CNAME").read_text(encoding="utf-8").strip(), "agentnative.cv")


if __name__ == "__main__":
    unittest.main()
