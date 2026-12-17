from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
import unittest


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "deploy" / "agent-native-site"


class LocalAssetParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name not in {"href", "src"} or not value:
                continue
            parsed = urlsplit(value)
            if parsed.scheme or value.startswith(("//", "#")):
                continue
            if parsed.path:
                self.references.append(parsed.path)


class AgentNativeSiteTests(unittest.TestCase):
    def test_canonical_url_and_custom_domain_are_exact(self):
        html = (SITE / "index.html").read_text(encoding="utf-8")
        self.assertIn(
            '<link rel="canonical" href="https://agentnative.cv/">',
            html,
        )
        self.assertEqual((SITE / "CNAME").read_text(encoding="utf-8").strip(), "agentnative.cv")

    def test_all_referenced_local_assets_exist(self):
        html = (SITE / "index.html").read_text(encoding="utf-8")
        parser = LocalAssetParser()
        parser.feed(html)
        self.assertTrue(parser.references, "the page should reference local assets")
        for reference in parser.references:
            with self.subTest(reference=reference):
                self.assertTrue((SITE / reference).is_file(), f"missing local asset: {reference}")

    def test_stylesheet_and_brand_assets_are_present(self):
        self.assertTrue((SITE / "styles.css").is_file())
        self.assertTrue((SITE / "brand" / "app-icon-rounded-256.svg").is_file())
        self.assertTrue((SITE / "brand" / "logo-1024.png").is_file())
        self.assertTrue((SITE / "brand" / "banner-1200x630.png").is_file())


if __name__ == "__main__":
    unittest.main()
