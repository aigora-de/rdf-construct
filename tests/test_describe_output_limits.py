"""A shortened list in describe must say how much of the analysis it shows (#213)."""

from rdf_construct.describe.formatters import format_description
from rdf_construct.describe.models import NamespaceInfo, OntologyDescription


def _description(count: int) -> OntologyDescription:
    """Give each length-limited field identifiable entries."""
    result = OntologyDescription(source="sample.ttl")
    result.profile.owl_constructs_found = [f"Construct{i}" for i in range(count)]
    result.profile.violating_constructs = [f"Violation{i}" for i in range(count)]
    result.namespaces.namespaces = [
        NamespaceInfo(uri=f"urn:ns:{i}/", usage_count=i) for i in range(count)
    ]
    result.namespaces.unimported_external = [f"urn:external:{i}/" for i in range(count)]
    result.hierarchy.has_cycles = True
    result.hierarchy.cycle_members = [f":Member{i}" for i in range(count)]
    return result


def test_text_marks_each_partial_list() -> None:
    description = _description(12)
    text = format_description(description, use_colour=False)

    assert "Constructs: 12 (showing 5)" in text
    assert "DL Violations: 12 (showing 3)" in text
    assert "Top namespaces by usage: 12 (showing 5)" in text
    assert "Unimported external: 12 (showing 3)" in text
    assert "Cycles detected: 12 (showing 3)" in text
    assert "Violation2" in text and "Violation3" not in text
    assert "urn:ns:7/" in text and "urn:ns:6/" not in text


def test_markdown_marks_only_the_lists_it_shortens() -> None:
    description = _description(12)
    original = format_description(description, "json")
    markdown = format_description(description, "markdown")

    assert "**OWL Constructs:** 12 (showing 10)" in markdown
    assert "Top Namespaces by Usage: 12 (showing 10)" in markdown
    assert "**Cycles detected in hierarchy:** 12 (showing 5)" in markdown
    assert markdown.count("(showing ") == 3
    assert ":Member4" in markdown and ":Member5" not in markdown
    assert "Violation11" in markdown and "urn:external:11/" in markdown
    assert format_description(description, "json") == original


def test_complete_lists_keep_their_original_headings_at_the_limit() -> None:
    text = format_description(_description(3), use_colour=False)
    assert "DL Violations: Violation0, Violation1, Violation2" in text
    assert "(showing " not in text
    assert "(showing " not in format_description(_description(5), "markdown")
