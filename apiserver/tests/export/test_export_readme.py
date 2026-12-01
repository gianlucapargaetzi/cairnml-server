"""The README written into every archive names every layout pattern, and the operations docs have an Export section."""

from pathlib import Path

from apiserver.export.layout import LAYOUT

REPO = Path(__file__).resolve().parents[3]
README = REPO / "apiserver" / "export" / "README.template.md"
OPERATE = REPO / "docs" / "operations" / "operate.md"


def _readme() -> str:
    return README.read_text(encoding="utf-8")


def test_every_layout_pattern_is_named_in_the_readme():
    text = _readme()
    missing = [pattern for pattern, _ in LAYOUT if f"`{pattern}`" not in text]
    assert not missing, f"README.template.md does not name these layout patterns in backticks: {missing}"


def test_readme_explains_verify_unpack_store_and_not_a_restore():
    text = _readme().lower()
    for phrase in ("sha256sum -c sha256sums", ".store", "tar -xzf", "--with-audit", "not a restore"):
        assert phrase in text, f"README.template.md does not mention {phrase!r}"


def test_operate_doc_has_an_export_section():
    lines = [line.strip() for line in OPERATE.read_text(encoding="utf-8").splitlines()]
    assert "## Export" in lines, "docs/operations/operate.md has no '## Export' section"


def test_readme_has_no_attribution_and_no_template_markers():
    text = _readme()
    lowered = text.lower()
    assert "claude" not in lowered, "README.template.md mentions Claude"
    assert "anthropic" not in lowered, "README.template.md mentions Anthropic"
    assert "{{" not in text, "README.template.md contains a template marker '{{'"
