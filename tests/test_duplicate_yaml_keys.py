"""Every YAML reader refuses a duplicate mapping key (#466).

PyYAML's ``yaml.safe_load`` silently keeps the last value when a mapping states a key twice, so
a repeated rename or profile name disappeared at exit 0 with no warning. Every config and
translation reader now loads through ``core.yaml_loader.safe_load``, which raises
``DuplicateKeyError`` naming the key and both line numbers, and every command refuses that at
exit 2 with nothing written.
"""

from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from rdf_construct.cli import cli
from rdf_construct.core.config import load_ordering_spec
from rdf_construct.core.config import load_yaml as load_core_config
from rdf_construct.core.profile import OrderingConfig
from rdf_construct.core.profile import load_yaml as load_profile_yaml
from rdf_construct.core.yaml_loader import DuplicateKeyError, safe_load
from rdf_construct.cq import load_test_suite
from rdf_construct.docs.config import DocsConfig
from rdf_construct.lint import load_lint_config
from rdf_construct.localise import LocaliseConfig, TranslationFile
from rdf_construct.merge import MergeConfig, SplitConfig
from rdf_construct.puml2rdf import load_import_config
from rdf_construct.refactor import RefactorConfig
from rdf_construct.shacl import ShaclConfig
from rdf_construct.uml.context import UMLConfig
from rdf_construct.uml.uml_layout import LayoutConfigManager
from rdf_construct.uml.uml_style import StyleConfig

REPO = Path(__file__).resolve().parent.parent
EXAMPLE_PUML = str(REPO / "examples" / "puml2rdf" / "building.puml")
EXAMPLE_UML_CONTEXTS = str(REPO / "examples" / "uml" / "uml_contexts.yml")

DUPLICATE_MESSAGE = "duplicate key 'a': first defined on line 1, repeated on line 2"

PREFIXES = """\
@prefix ex: <http://e/#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""

SOURCE_TTL = (
    PREFIXES
    + """\
ex:A a owl:Class ; rdfs:label "A" .
ex:X a owl:Class ; rdfs:label "X" .
"""
)

ORDER_DUPLICATE = """\
profiles:
  main:
    description: "first"
    sections:
      - classes:
          select: classes
          sort: topological
  main:
    description: "second"
    sections:
      - classes:
          select: classes
          sort: alpha
"""

RENAME_DUPLICATE = """\
rename:
  entities:
    "http://e/#A": "http://e/#B"
    "http://e/#A": "http://e/#C"
    "http://e/#X": "http://e/#Y"
"""

DEPRECATE_DUPLICATE = """\
deprecations:
  - entity: "http://e/#A"
    entity: "http://e/#X"
"""

MERGE_DUPLICATE = """\
sources:
  - path: $SOURCE
output:
  path: $TMP/merged.ttl
output:
  path: $TMP/merged2.ttl
"""

SPLIT_DUPLICATE = """\
split:
  source: $SOURCE
  output_dir: $TMP/mods
  output_dir: $TMP/mods2
"""

LEVEL_DUPLICATE = """\
level: standard
level: relaxed
"""

DOCS_DUPLICATE = """\
output_dir: $TMP/docs
output_dir: $TMP/docs2
"""

PUML_DUPLICATE = """\
language: en
language: de
"""

CQ_DUPLICATE = """\
version: "1"
version: "2"
questions:
  - name: "anything"
    query: "ASK { ?s ?p ?o }"
    expect: true
"""

LOCALISE_CONFIG_DUPLICATE = """\
localise:
  languages:
    source: en
localise:
  languages:
    source: de
"""

TRANSLATION_DUPLICATE = """\
metadata:
  source_language: en
  target_language: de
entities:
  - uri: "http://e/#A"
    type: owl:Class
    labels:
      - property: rdfs:label
        source: A
        translation: A eins
        translation: A zwei
        status: translated
"""

UML_CONTEXT_DUPLICATE = """\
contexts:
  main:
    description: one
  main:
    description: two
"""

UML_STYLE_DUPLICATE = """\
schemes:
  main:
    description: one
  main:
    description: two
"""

UML_LAYOUT_DUPLICATE = """\
layouts:
  main:
    description: one
  main:
    description: two
"""


# ---------------------------------------------------------------------------
# The loader and every config reader that uses it
# ---------------------------------------------------------------------------

LOADERS = [
    pytest.param(load_core_config, DuplicateKeyError, id="core.config.load_yaml"),
    pytest.param(load_ordering_spec, DuplicateKeyError, id="core.config.load_ordering_spec"),
    pytest.param(load_profile_yaml, DuplicateKeyError, id="core.profile.load_yaml"),
    pytest.param(OrderingConfig, DuplicateKeyError, id="core.profile.OrderingConfig"),
    pytest.param(load_test_suite, DuplicateKeyError, id="cq.loader.load_test_suite"),
    pytest.param(DocsConfig.from_file, DuplicateKeyError, id="docs.config.DocsConfig"),
    pytest.param(load_lint_config, ValueError, id="lint.config.load_lint_config"),
    pytest.param(TranslationFile.from_yaml, DuplicateKeyError, id="localise.TranslationFile"),
    pytest.param(LocaliseConfig.from_yaml, DuplicateKeyError, id="localise.LocaliseConfig"),
    pytest.param(MergeConfig.from_yaml, DuplicateKeyError, id="merge.MergeConfig"),
    pytest.param(SplitConfig.from_yaml, DuplicateKeyError, id="merge.SplitConfig"),
    pytest.param(load_import_config, DuplicateKeyError, id="puml2rdf.load_import_config"),
    pytest.param(RefactorConfig.from_yaml, DuplicateKeyError, id="refactor.RefactorConfig"),
    pytest.param(ShaclConfig.from_yaml, DuplicateKeyError, id="shacl.ShaclConfig"),
    pytest.param(UMLConfig, DuplicateKeyError, id="uml.context.UMLConfig"),
    pytest.param(LayoutConfigManager, DuplicateKeyError, id="uml.layout.LayoutConfigManager"),
    pytest.param(StyleConfig, DuplicateKeyError, id="uml.style.StyleConfig"),
]


def test_duplicate_key_error_is_yaml_and_value_error():
    assert issubclass(DuplicateKeyError, yaml.YAMLError)
    assert issubclass(DuplicateKeyError, ValueError)


def test_nested_duplicate_names_the_key_and_both_lines():
    with pytest.raises(DuplicateKeyError) as caught:
        safe_load("outer:\n  key: 1\n  key: 2\n")
    assert str(caught.value) == "duplicate key 'key': first defined on line 2, repeated on line 3"


def test_a_merge_key_may_be_overridden_without_being_a_duplicate():
    data = safe_load("base: &base\n" "  a: 1\n" "  b: 2\n" "child:\n" "  <<: *base\n" "  b: 3\n")
    assert data["child"] == {"a": 1, "b": 3}


def test_valid_anchors_and_aliases_still_load():
    data = safe_load("defaults: &defaults\n  x: 1\nother: *defaults\n")
    assert data == {"defaults": {"x": 1}, "other": {"x": 1}}


@pytest.mark.parametrize(("loader", "error_type"), LOADERS)
def test_every_config_reader_refuses_a_duplicate_key(tmp_path, loader, error_type):
    path = tmp_path / "config.yml"
    path.write_text("a: 1\na: 2\n")
    with pytest.raises(error_type) as caught:
        loader(path)
    assert DUPLICATE_MESSAGE in str(caught.value)


# ---------------------------------------------------------------------------
# The two reproducers from the issue
# ---------------------------------------------------------------------------


def test_refactor_rename_refuses_duplicate_entity(tmp_path):
    source = tmp_path / "source.ttl"
    source.write_text(SOURCE_TTL)
    config = tmp_path / "renames.yml"
    config.write_text(RENAME_DUPLICATE)
    out = tmp_path / "renamed.ttl"
    result = CliRunner().invoke(
        cli, ["refactor", "rename", str(source), "-c", str(config), "-o", str(out)]
    )
    assert result.exit_code == 2
    assert (
        "duplicate key 'http://e/#A': first defined on line 3, repeated on line 4" in result.stderr
    )
    assert not out.exists()


def test_order_refuses_duplicate_profile(tmp_path):
    source = tmp_path / "source.ttl"
    source.write_text(SOURCE_TTL)
    config = tmp_path / "order.yml"
    config.write_text(ORDER_DUPLICATE)
    outdir = tmp_path / "ordered"
    result = CliRunner().invoke(cli, ["order", str(source), str(config), "-o", str(outdir)])
    assert result.exit_code == 2
    assert "duplicate key 'main': first defined on line 2, repeated on line 8" in result.stderr
    assert not outdir.exists()

    listed = CliRunner().invoke(cli, ["profiles", str(config)])
    assert listed.exit_code == 2
    assert "duplicate key 'main': first defined on line 2, repeated on line 8" in listed.stderr
    assert "Available profiles:" not in listed.output


# ---------------------------------------------------------------------------
# Every command refuses a duplicate config at exit 2, writing nothing
# ---------------------------------------------------------------------------

COMMAND_CASES = [
    pytest.param(
        ORDER_DUPLICATE,
        ("order", "$SOURCE", "$CONFIG", "-o", "$TMP/ordered"),
        "main",
        2,
        8,
        id="order",
    ),
    pytest.param(ORDER_DUPLICATE, ("profiles", "$CONFIG"), "main", 2, 8, id="profiles"),
    pytest.param(
        RENAME_DUPLICATE,
        ("refactor", "rename", "$SOURCE", "-c", "$CONFIG", "-o", "$TMP/renamed.ttl"),
        "http://e/#A",
        3,
        4,
        id="refactor-rename",
    ),
    pytest.param(
        DEPRECATE_DUPLICATE,
        ("refactor", "deprecate", "$SOURCE", "-c", "$CONFIG", "-o", "$TMP/deprecated.ttl"),
        "entity",
        2,
        3,
        id="refactor-deprecate",
    ),
    pytest.param(
        MERGE_DUPLICATE,
        ("merge", "-c", "$CONFIG", "-o", "$TMP/merged.ttl"),
        "output",
        3,
        5,
        id="merge",
    ),
    pytest.param(
        SPLIT_DUPLICATE,
        ("split", "$SOURCE", "-c", "$CONFIG"),
        "output_dir",
        3,
        4,
        id="split",
    ),
    pytest.param(
        LEVEL_DUPLICATE,
        ("lint", "$SOURCE", "-c", "$CONFIG"),
        "level",
        1,
        2,
        id="lint",
    ),
    pytest.param(
        DOCS_DUPLICATE,
        ("docs", "$SOURCE", "-C", "$CONFIG", "-o", "$TMP/docs"),
        "output_dir",
        1,
        2,
        id="docs",
    ),
    pytest.param(
        LEVEL_DUPLICATE,
        ("shacl-gen", "$SOURCE", "-C", "$CONFIG", "-o", "$TMP/shapes.ttl"),
        "level",
        1,
        2,
        id="shacl-gen",
    ),
    pytest.param(
        PUML_DUPLICATE,
        ("puml2rdf", EXAMPLE_PUML, "-C", "$CONFIG", "-o", "$TMP/puml.ttl"),
        "language",
        1,
        2,
        id="puml2rdf",
    ),
    pytest.param(
        CQ_DUPLICATE,
        ("cq-test", "$SOURCE", "$CONFIG"),
        "version",
        1,
        2,
        id="cq-test",
    ),
    pytest.param(
        LOCALISE_CONFIG_DUPLICATE,
        ("localise", "extract", "$SOURCE", "-l", "de", "-c", "$CONFIG", "-o", "$TMP/de.yml"),
        "localise",
        1,
        4,
        id="localise-extract",
    ),
    pytest.param(
        TRANSLATION_DUPLICATE,
        ("localise", "merge", "$SOURCE", "$CONFIG", "-o", "$TMP/localised.ttl"),
        "translation",
        10,
        11,
        id="localise-merge",
    ),
    pytest.param(
        UML_CONTEXT_DUPLICATE,
        ("uml", "$SOURCE", "-C", "$CONFIG", "-o", "$TMP/uml"),
        "main",
        2,
        4,
        id="uml-contexts",
    ),
    pytest.param(UML_CONTEXT_DUPLICATE, ("contexts", "$CONFIG"), "main", 2, 4, id="contexts"),
    pytest.param(
        UML_STYLE_DUPLICATE,
        (
            "uml",
            "$SOURCE",
            "-C",
            EXAMPLE_UML_CONTEXTS,
            "--style-config",
            "$CONFIG",
            "-s",
            "main",
            "-o",
            "$TMP/uml",
        ),
        "main",
        2,
        4,
        id="uml-style",
    ),
    pytest.param(
        UML_LAYOUT_DUPLICATE,
        (
            "uml",
            "$SOURCE",
            "-C",
            EXAMPLE_UML_CONTEXTS,
            "--layout-config",
            "$CONFIG",
            "-l",
            "main",
            "-o",
            "$TMP/uml",
        ),
        "main",
        2,
        4,
        id="uml-layout",
    ),
]


def _expand(text: str, source: Path, config: Path, tmp_path: Path) -> str:
    return (
        text.replace("$CONFIG", str(config))
        .replace("$SOURCE", str(source))
        .replace("$TMP", str(tmp_path))
    )


@pytest.mark.parametrize(("config_text", "args", "key", "first", "last"), COMMAND_CASES)
def test_command_refuses_duplicate_config(
    tmp_path: Path,
    config_text: str,
    args: tuple[str, ...],
    key: str,
    first: int,
    last: int,
):
    source = tmp_path / "source.ttl"
    source.write_text(SOURCE_TTL)
    config = tmp_path / "config.yml"
    config.write_text(_expand(config_text, source, config, tmp_path))
    before = sorted(tmp_path.rglob("*"))
    argv = [_expand(arg, source, config, tmp_path) for arg in args]

    result = CliRunner().invoke(cli, argv)

    assert result.exit_code == 2, result.output
    assert "flatlined" not in result.output
    assert "Traceback" not in result.output
    expected = f"duplicate key {key!r}: first defined on line {first}, repeated on line {last}"
    assert expected in result.stderr, result.stderr
    assert sorted(tmp_path.rglob("*")) == before


def test_localise_extract_refuses_duplicate_key_in_destination(tmp_path):
    source = tmp_path / "source.ttl"
    source.write_text(SOURCE_TTL)
    dest = tmp_path / "de.yml"
    dest.write_text(TRANSLATION_DUPLICATE)
    before = dest.read_text()

    result = CliRunner().invoke(
        cli, ["localise", "extract", str(source), "-l", "de", "-o", str(dest)]
    )

    assert result.exit_code == 2
    assert (
        "is not a translation file: duplicate key 'translation': "
        "first defined on line 10, repeated on line 11" in result.stderr
    )
    assert dest.read_text() == before
