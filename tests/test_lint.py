"""Tests for rdf-construct lint module."""

import json
from pathlib import Path
import pytest
from click.testing import CliRunner
from rdflib import Graph, Namespace, RDF, RDFS, Literal
from rdflib.namespace import OWL

from rdf_construct.cli import cli
from rdf_construct.lint import (
    Severity,
    LintIssue,
    get_all_rules,
    list_rules,
    LintConfig,
    LintEngine,
    LintResult,
)
from rdf_construct.lint.rules import (
    check_orphan_class,
    check_dangling_reference,
    check_circular_subclass,
    check_property_no_type,
    check_empty_ontology,
    check_missing_label,
    check_missing_comment,
    check_redundant_subclass,
    check_property_no_domain,
    check_property_no_range,
    check_inconsistent_naming,
)


# Test namespace
EX = Namespace("http://example.org/")


class TestRuleRegistry:
    """Tests for the rule registry."""

    def test_rules_registered(self):
        """Check that all expected rules are registered."""
        rules = list_rules()
        expected = [
            "orphan-class",
            "dangling-reference",
            "circular-subclass",
            "property-no-type",
            "empty-ontology",
            "missing-label",
            "missing-comment",
            "redundant-subclass",
            "property-no-domain",
            "property-no-range",
            "inconsistent-naming",
        ]
        for rule_id in expected:
            assert rule_id in rules, f"Rule '{rule_id}' not registered"

    def test_get_all_rules(self):
        """Check that get_all_rules returns specs."""
        rules = get_all_rules()
        assert len(rules) >= 10  # Minimum 10 rules as per spec
        for rule_id, spec in rules.items():
            assert spec.rule_id == rule_id
            assert spec.description
            assert spec.category in ("structural", "documentation", "best-practice")


class TestOrphanClassRule:
    """Tests for orphan-class rule."""

    def test_detects_orphan_class(self):
        """Class without rdfs:subClassOf should be flagged."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))
        g.add((EX.Building, RDFS.label, Literal("Building")))

        issues = check_orphan_class(g)
        assert len(issues) == 1
        assert issues[0].rule_id == "orphan-class"
        assert issues[0].entity == EX.Building

    def test_ignores_class_with_superclass(self):
        """Class with rdfs:subClassOf should not be flagged."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))
        g.add((EX.Building, RDFS.subClassOf, OWL.Thing))

        issues = check_orphan_class(g)
        assert len(issues) == 0

    def test_ignores_owl_thing(self):
        """owl:Thing should not be flagged as orphan."""
        g = Graph()
        g.add((OWL.Thing, RDF.type, OWL.Class))

        issues = check_orphan_class(g)
        assert len(issues) == 0


class TestDanglingReferenceRule:
    """Tests for dangling-reference rule."""

    def test_detects_dangling_reference(self):
        """Reference to undefined entity should be flagged."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))
        g.add((EX.Room, RDF.type, OWL.Class))  # two definitions claim the namespace (#69)
        g.add((EX.Building, RDFS.subClassOf, EX.Structure))  # Structure not defined

        issues = check_dangling_reference(g)
        # Should find EX.Structure as dangling
        dangling = [i for i in issues if i.entity == EX.Structure]
        assert len(dangling) == 1

    def test_ignores_defined_entity(self):
        """Reference to defined entity should not be flagged."""
        g = Graph()
        g.add((EX.Structure, RDF.type, OWL.Class))
        g.add((EX.Building, RDF.type, OWL.Class))
        g.add((EX.Building, RDFS.subClassOf, EX.Structure))

        issues = check_dangling_reference(g)
        dangling = [i for i in issues if i.entity == EX.Structure]
        assert len(dangling) == 0


class TestCircularSubclassRule:
    """Tests for circular-subclass rule."""

    def test_detects_direct_circular(self):
        """Class that is subclass of itself should be flagged."""
        g = Graph()
        g.add((EX.Thing, RDF.type, OWL.Class))
        g.add((EX.Thing, RDFS.subClassOf, EX.Thing))

        issues = check_circular_subclass(g)
        assert len(issues) == 1
        assert issues[0].entity == EX.Thing

    def test_detects_transitive_circular(self):
        """Circular inheritance chain should be flagged."""
        g = Graph()
        g.add((EX.A, RDF.type, OWL.Class))
        g.add((EX.B, RDF.type, OWL.Class))
        g.add((EX.C, RDF.type, OWL.Class))
        g.add((EX.A, RDFS.subClassOf, EX.B))
        g.add((EX.B, RDFS.subClassOf, EX.C))
        g.add((EX.C, RDFS.subClassOf, EX.A))

        issues = check_circular_subclass(g)
        assert len(issues) >= 1  # At least one class should be flagged


class TestPropertyNoTypeRule:
    """Tests for property-no-type rule."""

    def test_detects_property_without_type(self):
        """Property with domain but no type should be flagged."""
        g = Graph()
        g.add((EX.hasName, RDFS.domain, EX.Person))

        issues = check_property_no_type(g)
        assert len(issues) == 1
        assert issues[0].entity == EX.hasName

    def test_ignores_typed_property(self):
        """Property with explicit type should not be flagged."""
        g = Graph()
        g.add((EX.hasName, RDF.type, OWL.DatatypeProperty))
        g.add((EX.hasName, RDFS.domain, EX.Person))

        issues = check_property_no_type(g)
        assert len(issues) == 0


class TestEmptyOntologyRule:
    """Tests for empty-ontology rule."""

    def test_detects_empty_ontology(self):
        """Ontology without metadata should be flagged."""
        g = Graph()
        g.add((EX.myOnt, RDF.type, OWL.Ontology))

        issues = check_empty_ontology(g)
        assert len(issues) == 1

    def test_ignores_ontology_with_label(self):
        """Ontology with label should not be flagged."""
        g = Graph()
        g.add((EX.myOnt, RDF.type, OWL.Ontology))
        g.add((EX.myOnt, RDFS.label, Literal("My Ontology")))

        issues = check_empty_ontology(g)
        assert len(issues) == 0


class TestMissingLabelRule:
    """Tests for missing-label rule."""

    def test_detects_class_without_label(self):
        """Class without label should be flagged."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))

        issues = check_missing_label(g)
        class_issues = [i for i in issues if i.entity == EX.Building]
        assert len(class_issues) == 1

    def test_ignores_class_with_label(self):
        """Class with label should not be flagged."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))
        g.add((EX.Building, RDFS.label, Literal("Building")))

        issues = check_missing_label(g)
        class_issues = [i for i in issues if i.entity == EX.Building]
        assert len(class_issues) == 0


class TestMissingCommentRule:
    """Tests for missing-comment rule."""

    def test_detects_class_without_comment(self):
        """Class without comment should be flagged."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))

        issues = check_missing_comment(g)
        class_issues = [i for i in issues if i.entity == EX.Building]
        assert len(class_issues) == 1


class TestRedundantSubclassRule:
    """Tests for redundant-subclass rule."""

    def test_detects_redundant_inheritance(self):
        """A -> B -> C with direct A -> C should flag redundancy."""
        g = Graph()
        g.add((EX.A, RDF.type, OWL.Class))
        g.add((EX.B, RDF.type, OWL.Class))
        g.add((EX.C, RDF.type, OWL.Class))
        g.add((EX.B, RDFS.subClassOf, EX.A))
        g.add((EX.C, RDFS.subClassOf, EX.B))
        g.add((EX.C, RDFS.subClassOf, EX.A))  # Redundant!

        issues = check_redundant_subclass(g)
        assert len(issues) >= 1


class TestPropertyNoDomainRule:
    """Tests for property-no-domain rule."""

    def test_detects_property_without_domain(self):
        """Object property without domain should be flagged."""
        g = Graph()
        g.add((EX.hasPart, RDF.type, OWL.ObjectProperty))
        g.add((EX.hasPart, RDFS.range, EX.Part))

        issues = check_property_no_domain(g)
        assert len(issues) == 1
        assert issues[0].entity == EX.hasPart


class TestPropertyNoRangeRule:
    """Tests for property-no-range rule."""

    def test_detects_property_without_range(self):
        """Object property without range should be flagged."""
        g = Graph()
        g.add((EX.hasPart, RDF.type, OWL.ObjectProperty))
        g.add((EX.hasPart, RDFS.domain, EX.Whole))

        issues = check_property_no_range(g)
        assert len(issues) == 1


class TestInconsistentNamingRule:
    """Tests for inconsistent-naming rule."""

    def test_detects_lowercase_class(self):
        """Class starting with lowercase should be flagged."""
        g = Graph()
        g.add((EX.building, RDF.type, OWL.Class))

        issues = check_inconsistent_naming(g)
        assert len(issues) == 1
        assert "uppercase" in issues[0].message

    def test_detects_uppercase_property(self):
        """Property starting with uppercase should be flagged."""
        g = Graph()
        g.add((EX.HasPart, RDF.type, OWL.ObjectProperty))

        issues = check_inconsistent_naming(g)
        assert len(issues) == 1
        assert "lowercase" in issues[0].message


class TestLintConfig:
    """Tests for LintConfig."""

    def test_default_config(self):
        """Default config should have standard level."""
        config = LintConfig()
        assert config.level == "standard"
        assert len(config.enabled_rules) == 0
        assert len(config.disabled_rules) == 0

    def test_effective_rules_with_disabled(self):
        """Disabled rules should be excluded."""
        config = LintConfig(disabled_rules={"orphan-class"})
        rules = config.get_effective_rules()
        rule_ids = [r.rule_id for r in rules]
        assert "orphan-class" not in rule_ids

    def test_strict_level_severity(self):
        """Strict level should upgrade warnings to errors."""
        config = LintConfig(level="strict")
        # missing-label has default severity WARNING
        severity = config.get_effective_severity("missing-label")
        assert severity == Severity.ERROR

    def test_relaxed_level_severity(self):
        """Relaxed level should downgrade warnings to info."""
        config = LintConfig(level="relaxed")
        severity = config.get_effective_severity("missing-label")
        assert severity == Severity.INFO


INFO_RULES = {
    "redundant-subclass",
    "property-no-domain",
    "property-no-range",
    "inconsistent-naming",
}


class TestRuleSelection:
    """Rule selection refuses what it cannot honour (#203, #293); level never selects (#208)."""

    @pytest.mark.parametrize(
        ("kwargs", "where"),
        [
            ({"enabled_rules": {"orphan-class", "orpahn-class"}}, "LintConfig.enabled_rules"),
            ({"disabled_rules": {"orpahn-class"}}, "LintConfig.disabled_rules"),
            (
                {"severity_overrides": {"orpahn-class": Severity.INFO}},
                "LintConfig.severity_overrides",
            ),
        ],
    )
    def test_unknown_rule_raises(self, kwargs, where):
        with pytest.raises(ValueError, match=f"Unknown rule 'orpahn-class' in {where}"):
            LintConfig(**kwargs).get_effective_rules()

    def test_empty_selection_raises_from_lint_graph(self):
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))
        config = LintConfig(enabled_rules={"orphan-class"}, disabled_rules={"orphan-class"})
        with pytest.raises(ValueError, match="No lint rules left to run"):
            LintEngine(config).lint_graph(g)

    def test_empty_selection_raises_before_parsing(self, tmp_path):
        broken = tmp_path / "broken.ttl"
        broken.write_text("this is not turtle .\n")
        config = LintConfig(disabled_rules=set(list_rules()))
        with pytest.raises(ValueError, match="enabled all rules; disabled "):
            LintEngine(config).lint_file(broken)

    def test_empty_enable_means_all_rules(self):
        assert len(LintConfig(enabled_rules=set()).get_effective_rules()) == len(list_rules())

    def test_rules_identical_at_every_level(self):
        ids = {
            level: sorted(r.rule_id for r in LintConfig(level=level).get_effective_rules())
            for level in ("strict", "standard", "relaxed")
        }
        assert ids["strict"] == ids["standard"] == ids["relaxed"] == sorted(list_rules())

    def test_relaxed_runs_info_rules(self):
        rule_ids = {r.rule_id for r in LintConfig(level="relaxed").get_effective_rules()}
        assert INFO_RULES.issubset(rule_ids)

    def test_config_level_relaxed_runs_info_rules(self, tmp_path):
        from rdf_construct.lint import load_lint_config

        path = tmp_path / "lint.yml"
        path.write_text("level: relaxed\n")
        config = load_lint_config(path)
        assert config.level == "relaxed"
        assert INFO_RULES.issubset({r.rule_id for r in config.get_effective_rules()})

    def test_relaxed_demotes_warning_findings(self):
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))  # orphan-class is a warning by default
        result = LintEngine(LintConfig(level="relaxed")).lint_graph(g)
        orphan = [i for i in result.issues if i.rule_id == "orphan-class"]
        assert orphan and all(i.severity == Severity.INFO for i in orphan)
        assert result.warning_count == 0

    def test_severity_override_beats_relaxed(self, tmp_path):
        # LINT_GUIDE's worked example: the override is honoured under relaxed too
        from rdf_construct.lint import load_lint_config

        path = tmp_path / "lint.yml"
        path.write_text("level: relaxed\nseverity:\n  property-no-domain: warning\n")
        g = Graph()
        g.add((EX.hasPart, RDF.type, OWL.ObjectProperty))
        result = LintEngine(load_lint_config(path)).lint_graph(g)
        no_domain = [i for i in result.issues if i.rule_id == "property-no-domain"]
        assert no_domain and all(i.severity == Severity.WARNING for i in no_domain)

    @pytest.mark.parametrize("section", ["enable", "disable", "severity"])
    def test_config_messages_unchanged(self, tmp_path, section):
        from rdf_construct.lint import load_lint_config

        path = tmp_path / "lint.yml"
        body = "  orpahn-class: info\n" if section == "severity" else "  - orpahn-class\n"
        path.write_text(f"{section}:\n{body}")
        with pytest.raises(ValueError) as excinfo:
            load_lint_config(path)
        assert str(excinfo.value) == (
            f"Unknown rule 'orpahn-class' in '{section}' section of {path}. "
            f"Available rules: {', '.join(sorted(list_rules()))}"
        )


class TestLintEngine:
    """Tests for LintEngine."""

    def test_lint_graph(self):
        """Engine should lint an in-memory graph."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))  # Orphan, no label, no comment

        engine = LintEngine()
        result = engine.lint_graph(g)

        assert result.total_issues > 0
        assert result.warning_count > 0  # orphan-class is a warning (#302)

    def test_lint_with_config(self):
        """Engine should respect config."""
        g = Graph()
        g.add((EX.Building, RDF.type, OWL.Class))

        # Disable all structural rules
        config = LintConfig(disabled_rules={"orphan-class"})
        engine = LintEngine(config)
        result = engine.lint_graph(g)

        orphan_issues = [i for i in result.issues if i.rule_id == "orphan-class"]
        assert len(orphan_issues) == 0


class TestLintResult:
    """Tests for LintResult."""

    def test_counts(self):
        """Result should correctly count by severity."""
        result = LintResult(file_path=Path("test.ttl"))
        result.add_issue(LintIssue("r1", Severity.ERROR, None, "Error"))
        result.add_issue(LintIssue("r2", Severity.WARNING, None, "Warning"))
        result.add_issue(LintIssue("r3", Severity.INFO, None, "Info"))

        assert result.error_count == 1
        assert result.warning_count == 1
        assert result.info_count == 1
        assert result.total_issues == 3
        assert result.has_errors
        assert result.has_warnings


class TestLintCommand:
    """Tests for the lint command."""

    def test_json_output_parses(self):
        """--format json writes only the JSON report to stdout (#201)."""
        source = Path(__file__).parent.parent / "examples/lint/example_lint_problematic.ttl"
        result = CliRunner().invoke(cli, ["lint", str(source), "--format", "json"])

        assert result.exit_code == 1, result.output
        data = json.loads(result.stdout)
        assert [f["path"] for f in data["files"]] == [str(source)]
        assert data["summary"]["errors"] > 0
        assert "Scanning 1 file(s)..." in result.stderr


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
