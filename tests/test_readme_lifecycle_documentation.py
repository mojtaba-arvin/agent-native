from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_readme_links_to_existing_runtime_and_branch_lifecycle_guides():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for relative_path in (
        "docs/V01_RUNTIME_COMPLETION.md",
        "docs/BRANCH_HYGIENE.md",
    ):
        assert f"({relative_path})" in readme
        assert (ROOT / relative_path).is_file()
