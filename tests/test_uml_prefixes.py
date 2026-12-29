"""CLI contexts must resolve prefixes declared by the ontology (#456)."""

from pathlib import Path

import pytest
from click.testing import CliRunner

from rdf_construct.cli import cli

EXAMPLES = Path(__file__).parent.parent / "examples"


@pytest.mark.parametrize("selection", ["root_classes", "focus_classes"])
@pytest.mark.parametrize("supporting_source", [False, True])
def test_uml_uses_source_org_prefix(
    tmp_path: Path, selection: str, supporting_source: bool
) -> None:
    ontology = EXAMPLES / "organisation_ontology.ttl"
    sources = [EXAMPLES / "animal_ontology.ttl", ontology] if supporting_source else [ontology]
    config = tmp_path / "contexts.yml"
    config.write_text(
        f"""contexts:
  org:
    {selection}: [org:Person]
    include_descendants: true
""",
        encoding="utf-8",
    )
    out = tmp_path / "out"

    result = CliRunner().invoke(cli, ["uml", *map(str, sources), "-C", str(config), "-o", str(out)])
    assert result.exit_code == 0, result.output
    diagram = (out / f"{sources[0].stem}-org.puml").read_text(encoding="utf-8")
    for name in ("Person", "Employee", "Manager", "Executive", "CEO"):
        assert f"class org.{name} << (C, #FFFFFF) owl:Class >>" in diagram
    assert "org.Employee -u-|> org.Person : <<rdfs:subClassOf>>" in diagram
    assert "class org.Person << (C, #FFFFFF) rdfs:Class >>" not in diagram
    assert "class org.Organisation " not in diagram
