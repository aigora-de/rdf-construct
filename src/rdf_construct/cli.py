"""Command-line interface for rdf-construct."""

import shlex
import sys
import traceback
import warnings
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

import click
from click.core import ParameterSource
import yaml
from rdflib import BNode, Graph, RDF, URIRef
from rdflib.namespace import OWL
from rdflib.term import Node

# Safe despite rdf_construct/__init__.py importing this module: __version__ is
# assigned there before the `from .cli import cli` line, so it is bound by the
# time this import runs. Keep it that way — moving __version__ below those
# imports would make this circular (#66).
from rdf_construct import __version__
from rdf_construct.core import (
    OrderingConfig,
    Stamp,
    WAS_DERIVED_FROM,
    bnode_closure,
    build_section_graph,
    extract_prefix_map,
    BUILTIN_SELECTOR_KEYS,
    UnknownSelectorError,
    TOPOLOGICAL_MODES,
    UnknownSortModeError,
    check_roots,
    is_known_selector,
    normalise_sort_mode,
    resolve_roots,
    select_subjects,
    serialise_turtle,
    sort_subjects,
    unknown_selector_error,
    expand_curie,
    CurieError,
    missing_triples,
    nested_rules,
    stamp_extract,
)
from rdf_construct.core.formats import (
    CAST_FORMAT_CHOICES,
    default_cast_formats,
    infer_format as infer_rdf_format,
    normalise_format,
)
from rdf_construct.core.literal_forms import preserve_literal_forms
from rdf_construct.core.yaml_loader import DuplicateKeyError, safe_load
from rdf_construct.core.utils import parse_failure_message
from rdf_construct.core.outdir import OUTPUT_MARKER, foreign_entries, mark_output_dir, read_marker
from rdf_construct.core.output_paths import (
    PlannedOutput,
    colliding_outputs,
    is_same_file,
    outputs_over_inputs,
)

from rdf_construct.cast import CastConverter
from rdf_construct.cast.converter import (
    formats_other_than,
    nothing_to_cast,
    nothing_to_cast_message,
)

from rdf_construct.uml import (
    load_uml_config,
    collect_diagram_entities,
    render_plantuml,
)

from rdf_construct.uml.uml_style import load_style_config
from rdf_construct.uml.uml_layout import load_layout_config
from rdf_construct.uml.odm_renderer import render_odm_plantuml

from rdf_construct.lint import (
    LintEngine,
    LintConfig,
    LintSummary,
    load_lint_config,
    find_config_file,
    get_formatter as get_lint_formatter,
    list_rules,
    get_all_rules,
)
from rdf_construct.lint.engine import check_rule_ids

LINT_LEVELS = ["strict", "standard", "relaxed"]
LINT_FORMATS = ["text", "json"]
LINT_FAIL_ON = ["error", "warning", "info", "never"]

from rdf_construct.diff import (
    CHANGE_TYPE_NAMES,
    ENTITY_TYPE_NAMES,
    UnknownFilterError,
    build_filter,
    compare_files,
    filter_diff,
    format_diff,
    normalise_change_types,
    normalise_entity_types,
)
from rdf_construct.docs.config import (
    ENTITY_TYPE_NAMES as DOCS_ENTITY_TYPE_NAMES,
    ENTITY_TYPE_TOGGLES as DOCS_ENTITY_TYPE_TOGGLES,
    EntityFilterError,
    apply_entity_filter,
    normalise_entity_types as normalise_docs_entity_types,
)

from rdf_construct.puml2rdf import (
    ConversionConfig,
    NamespaceMapping,
    PlantUMLParser,
    PumlToRdfConverter,
    OntologyMerger as PumlOntologyMerger,
    load_import_config,
    validate_puml,
    validate_rdf,
)

from rdf_construct.cq import load_test_suite, CQTestRunner, CQTestSuite, format_results

from rdf_construct.stats import (
    collect_stats,
    compare_stats,
    format_stats,
    format_comparison,
)

from rdf_construct.merge import (
    MergeConfig,
    SourceConfig,
    OutputConfig,
    ConflictConfig,
    ConflictStrategy,
    ImportsStrategy,
    DataMigrationConfig,
    OntologyMerger,
    MergeResult,
    MergeIdentity,
    NamespaceConfig,
    load_merge_config,
    create_default_config,
    get_formatter,
    migrate_data_graphs,
    resolve_rules,
    RuleError,
    parse_declaring,
    # Split imports
    OntologySplitter,
    SplitConfig,
    SplitResult,
    ModuleDefinition,
    UnmatchedStrategy,
    SplitDataConfig,
    SplitOutputError,
    check_split_outputs,
    split_by_namespace,
    create_default_split_config,
)
from rdf_construct.merge.prefixes import fill_table_gaps

from rdf_construct.refactor import (
    RenameConfig,
    DeprecationSpec,
    RefactorConfig,
    OntologyRenamer,
    OntologyDeprecator,
    TextFormatter as RefactorTextFormatter,
    load_refactor_config,
    create_default_rename_config,
    create_default_deprecation_config,
    rename_file,
    rename_files,
    deprecate_file,
    RenameCollision,
    find_collisions,
    find_references,
    InertRename,
    inert_renames,
)
from rdf_construct.refactor.config import AmbiguousCurieError, RenameMapping
from rdf_construct.merge import DataMigrator

from rdf_construct.localise import (
    StringExtractor,
    TranslationMerger,
    CoverageReporter,
    ExtractConfig,
    MergeConfig as LocaliseMergeConfig,
    TranslationFile,
    TranslationStatus,
    ExistingStrategy,
    create_default_config as create_default_localise_config,
    load_localise_config,
    get_formatter as get_localise_formatter,
)

# Valid rendering modes
RENDERING_MODES = ["default", "odm"]


class Refusal(click.ClickException):
    """The command did not do what was asked: the input was refused or the run failed.

    Exit code 2 under the convention decided on #286: 0 the command did what you
    asked, 1 it finished and has something to report, 2 it did not do it. Raise
    this where a command refuses its input. Click's standalone ``main`` turns it
    into the process exit, so it is defined here in the CLI layer and never raised
    by the library.

    The message names the value and what it was checked against. ``accepted``,
    when given, lists what would have been accepted instead.

    Args:
        message: What was refused, and why.
        accepted: Values that would have been accepted, if the set is known.
    """

    exit_code = 2

    def __init__(self, message: str, *, accepted: Iterable[str] | None = None) -> None:
        super().__init__(message)
        self.accepted = list(accepted) if accepted is not None else None

    def show(self, file: IO[Any] | None = None) -> None:
        """Write the refusal to stderr: the message, then what is accepted."""
        click.secho(f"Error: {self.format_message()}", file=file, fg="red", err=True)
        if self.accepted is not None:
            click.echo(f"Accepted: {', '.join(self.accepted) or '(none)'}", file=file, err=True)


def flag_given(name: str) -> bool:
    """Whether the user supplied the current command's option ``name``.

    The precedence decided on #160: an option given on the command line overrides the
    config file, and the config file overrides the option's default. Click fills in a
    default whenever a flag is absent, so a command that copies its options over a loaded
    config must apply each one only when this is true. Testing the value instead cannot
    tell ``--level standard`` from no ``--level`` at all.

    Given means the value came from the command line, the environment or a prompt. A
    default, including one from Click's ``default_map``, is not given: an explicit config
    file outranks both. Like ``Refusal``, this is defined here in the CLI layer, because
    only a command knows where its values came from.

    Args:
        name: The option's parameter name, as the command function receives it
            (``output_format``, not ``--format``).

    Returns:
        True if the value was supplied rather than defaulted.

    Raises:
        LookupError: The current command has no parameter called ``name``. A misspelt
            name would otherwise read as "not given" and the guard would never fire.
    """
    source = click.get_current_context().get_parameter_source(name)
    if source is None:
        raise LookupError(f"The current command has no parameter named {name!r}.")
    return source not in (ParameterSource.DEFAULT, ParameterSource.DEFAULT_MAP)


def parse_into(graph: Graph, source: Path, rdf_format: str) -> None:
    """Parse one source into ``graph``, or refuse it (#301).

    rdflib raises a different exception for each format's syntax error (``BadSyntax``,
    ``SAXParseException``, ``JSONDecodeError`` and more) and they share no base class, so the
    ``except`` is broad. It wraps the one ``parse`` call and nothing else, so a crash anywhere
    after it still reaches the top-level handler (#325).

    The message names the file and the format it was read as, then rdflib's own text, which
    carries the line and an excerpt pointing at the column. Defined here, beside ``Refusal``,
    so ``split`` (#180), ``order`` (#249), ``uml`` (#321) and ``lint`` (#322) can share one
    wording when they gain a parse refusal.

    Args:
        graph: The graph to parse into. Several sources may be merged into one.
        source: The file to parse.
        rdf_format: The rdflib format name to parse it as.

    Raises:
        Refusal: The source could not be parsed as ``rdf_format``.
    """
    try:
        graph.parse(str(source), format=rdf_format)
    except Exception as exc:
        raise Refusal(parse_failure_message(source, rdf_format, exc)) from exc


def check_outputs(
    outputs: Sequence[tuple[str, Path]],
    inputs: Sequence[Path],
    *,
    named_in: Mapping[Path, str] | None = None,
) -> None:
    """Refuse a run whose outputs are one file, or would replace one of its inputs (#412).

    Call it once every output path and input is known, before the first byte is written. Two
    outputs are one file when their resolved paths match, ignoring case; an output replaces an
    input when they are the same existing file, however either is spelled. Both checks are
    ``core.output_paths``'s. Here neither is ever allowed: a report written over an ontology,
    or a result over a file it was not made from, is never an in-place rewrite. A command that
    lets an output replace one of its inputs on purpose leaves that input out of ``inputs``.

    Args:
        outputs: Each file the run would write, with the option that names it (``-o``,
            ``--report``), in the order it would write them.
        inputs: Every file the run reads that no output may replace.
        named_in: For an input the user did not name on the command line, where it came from,
            keyed by the path in ``inputs``. It is added to that input's line, after
            ``, which`` (``cq-test``'s ``data:`` files, #439).

    Raises:
        Refusal: When any output collides with another or would replace an input. The message
            lists every problem, one per line.
    """
    planned = [PlannedOutput(path) for _, path in outputs]
    # Two outputs on one path are equal PlannedOutputs, so each is told apart by identity
    flags = {id(output): flag for output, (flag, _) in zip(planned, outputs, strict=True)}

    problems: list[str] = []
    for group in colliding_outputs(planned):
        named = " and ".join(flags[id(output)] for output in group)
        problems.append(f"{named} name one file, {group[0].path}. Choose different paths.")
    for output, existing in outputs_over_inputs(planned, inputs):
        source = (named_in or {}).get(existing)
        where = f", which {source}" if source else ""
        problems.append(
            f"{flags[id(output)]} {output.path} would replace the input {existing}{where}. "
            "Choose another path."
        )

    if problems:
        raise Refusal("Nothing was written:\n  " + "\n  ".join(problems))


def check_default_output_dir(
    path: Path, param_name: str, command: str, *, overwrite: bool, named: bool = False
) -> None:
    """Refuse to write into a default output directory that holds someone else's files (#261).

    Only a directory that came from the option's default is checked. A path from the command
    line, the environment, a ``default_map`` or a config file is one the user named, and an
    explicit path never refuses. So the test is ``ParameterSource.DEFAULT`` alone, not
    ``flag_given``, which counts a ``default_map`` value as not given.

    Call it before anything is parsed or written. What counts as someone else's is decided by
    ``core.outdir.foreign_entries``.

    Args:
        path: The output directory the command will write to.
        param_name: The output option's parameter name, as the command function receives it.
        command: The command's name, as its marker records it.
        overwrite: Whether ``--overwrite`` was given.
        named: Whether something other than the option named the directory, such as a config
            file's ``output_dir``.

    Raises:
        Refusal: The directory exists, is not empty, and holds no marker from ``command``.
        LookupError: The current command has no parameter called ``param_name``.
    """
    source = click.get_current_context().get_parameter_source(param_name)
    if source is None:
        raise LookupError(f"The current command has no parameter named {param_name!r}.")
    if named or overwrite or source is not ParameterSource.DEFAULT:
        return

    entries = foreign_entries(path, command)
    if not entries:
        return

    def label(entry: Path) -> str:
        if entry.name == OUTPUT_MARKER:
            owner = read_marker(path)
            return f"{entry.name} from {owner}" if owner else f"{entry.name}, unreadable"
        return f"{entry.name}/" if entry.is_dir() else entry.name

    shown = [label(entry) for entry in entries[:5]]
    if len(entries) > 5:
        shown.append(f"and {len(entries) - 5} more")
    raise Refusal(
        f"{path}/ already holds files that rdf-construct {command} did not write "
        f"({', '.join(shown)}). "
        f"Leaving it untouched. Pass -o <dir> to write somewhere else, "
        f"or --overwrite to write into {path}/ anyway."
    )


INVOCATION = "rdf_construct.invocation"
"""``ctx.meta`` key for the arguments the program was run with, as given (#171)."""


def rerun_command(*extra: str) -> str:
    """The command the user ran, shell-quoted, with ``extra`` appended.

    Read from the root context, so it is the same under a shell and under ``CliRunner``; a
    command invoked without the root group falls back to ``sys.argv``.

    Args:
        *extra: Arguments to append.

    Returns:
        A command line that can be pasted into a shell.
    """
    given = click.get_current_context().meta.get(INVOCATION) or sys.argv[1:]
    return shlex.join(["rdf-construct", *given, *extra])


class CrashHandlingGroup(click.Group):
    """The top-level group: an exception no command handled exits 2, with its traceback (#320).

    Without this, an uncaught exception exits 1, Python's default, which under #286 reads as
    "finished, with findings". A crash is a run that did not do what was asked, so it exits 2.

    The handler wraps ``main`` rather than ``invoke``. In standalone mode Click's own ``main``
    has already turned ``ClickException`` (and so ``Refusal``), ``Abort``, ``Exit``,
    ``KeyboardInterrupt`` and a broken pipe into ``SystemExit`` before anything escapes it, and
    ``SystemExit`` is not an ``Exception``. So nothing Click handles can be caught here.
    ``CliRunner.invoke`` calls ``main``, so the tests exercise this path.

    A crash stays distinguishable from a refusal at the same code: the traceback always goes to
    stderr, and the ``SystemExit`` is raised ``from`` the original exception, so it is the
    ``__cause__``. Outside standalone mode every exception propagates unchanged.

    It is also where typed literals stop being normalised (#377). Every command runs inside
    :func:`~rdf_construct.core.literal_forms.preserve_literal_forms`, so it reads and writes each
    literal in the lexical form it was given. It is set here, not on import, so that a program
    importing ``rdf_construct`` keeps rdflib's defaults, and it is restored on every way out, so a
    ``CliRunner`` test leaves it as it found it.
    """

    def main(
        self,
        args: Sequence[str] | None = None,
        prog_name: str | None = None,
        complete_var: str | None = None,
        standalone_mode: bool = True,
        **extra: Any,
    ) -> Any:
        """Run the CLI, turning an unhandled exception into exit 2 with its traceback.

        Args:
            args: The arguments to parse; ``sys.argv[1:]`` when omitted.
            prog_name: The program name shown in usage messages.
            complete_var: The environment variable that drives shell completion.
            standalone_mode: Whether Click handles exceptions and exits itself.
            **extra: Passed through to ``click.Group.main``.

        Returns:
            Whatever ``click.Group.main`` returns outside standalone mode.

        Raises:
            SystemExit: With code 2, chained from the exception no command handled.
        """
        try:
            with preserve_literal_forms():
                return super().main(args, prog_name, complete_var, standalone_mode, **extra)
        except Exception as exc:
            if not standalone_mode:
                raise
            click.secho(
                "Error: rdf-construct flatlined: an error no command handled. If it isn't your "
                "environment (a path, permissions, disk), please report it with the traceback "
                "below at https://github.com/aigora-de/rdf-construct/issues",
                fg="red",
                err=True,
            )
            traceback.print_exception(exc, file=sys.stderr)
            raise SystemExit(2) from exc

    def make_context(
        self,
        info_name: str | None,
        args: list[str],
        parent: click.Context | None = None,
        **extra: Any,
    ) -> click.Context:
        """Make the root context, keeping the arguments as given for a command to quote back.

        Args:
            info_name: The program name.
            args: The arguments to parse.
            parent: The parent context, if any.
            **extra: Passed through to ``click.Group.make_context``.

        Returns:
            The context, with the arguments under ``ctx.meta[INVOCATION]``.
        """
        given = list(args)
        ctx = super().make_context(info_name, args, parent=parent, **extra)
        ctx.meta[INVOCATION] = given
        return ctx


@click.group(cls=CrashHandlingGroup)
@click.version_option(__version__, prog_name="rdf-construct")
def cli():
    """rdf-construct: Semantic RDF manipulation toolkit.

    Tools for working with RDF ontologies:

    \b
    - lint: Check ontology quality (structural issues, documentation, best practices)
    - uml: Generate PlantUML class diagrams
    - order: Reorder Turtle files with semantic awareness

    Use COMMAND --help for detailed options.
    """
    pass


@cli.command()
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--format",
    "-f",
    "formats",
    multiple=True,
    type=click.Choice(CAST_FORMAT_CHOICES, case_sensitive=False),
    help=(
        "Output format (repeatable). Omit for all standard formats except source. "
        "Single format writes to stdout (pipe-friendly)."
    ),
)
@click.option(
    "--output-dir",
    "-o",
    type=click.Path(path_type=Path),
    default=None,
    help="Output directory (default: same directory as source file)",
)
@click.option(
    "--allow-flatten",
    is_flag=True,
    help=(
        "Allow a source with named graphs to be written to a single-graph "
        "format by merging every graph into one. Lossy: graph names are "
        "discarded. TriG and N-Quads output always keeps the graphs."
    ),
)
def cast(
    source: Path,
    formats: tuple[str, ...],
    output_dir: Path | None,
    allow_flatten: bool,
) -> None:
    """Convert an RDF file to one or more serialisation formats.

    SOURCE: Input RDF file (any format rdflib can parse).

    \b
    Pipe-friendly: a single --format writes to stdout; all diagnostics go to
    stderr so the output can be piped cleanly:

        rdf-construct cast ontology.ttl --format n3 | grep rdf:type

    \b
    Multiple --format flags write files to the output directory:

        rdf-construct cast ontology.ttl --format xml --format nt

    \b
    Omitting --format converts to ttl, xml, and json-ld (excluding source format):

        rdf-construct cast ontology.rdf

    \b
    Prefix bindings are preserved for Turtle and N3 sources. Other source
    formats will use rdflib default prefix bindings in the output.

    \b
    Exit codes:
        0 - Every requested format was written
        1 - Finished with something to report: a format was skipped (the
            source's own) or failed, and at least one was written
        2 - Not done: refused (every format the source's own, a source
            with named graphs without --allow-flatten, or an N3 source
            with formulae or variables), a parse error, or every format
            failed
    """
    source_format = infer_rdf_format(source)

    # Normalise the requested formats
    if formats:
        try:
            normalised: list[str] = [normalise_format(f) for f in formats]
        except ValueError as exc:
            click.secho(f"Error: {exc}", fg="red", err=True)
            raise SystemExit(2)
    else:
        normalised = default_cast_formats(source_format)

    # Every requested format is the source's own: refuse before reading anything (#330)
    if nothing_to_cast(source_format, normalised):
        raise Refusal(
            nothing_to_cast_message(source, source_format, allow_flatten=allow_flatten),
            accepted=formats_other_than(source_format),
        )

    # Decide pipe mode: exactly one format AND no explicit output dir → stdout
    pipe_mode = len(normalised) == 1 and output_dir is None

    # Diagnostics always go to stderr so stdout stays clean for piping
    click.echo(f"Casting {source.name}...", err=True)
    if not pipe_mode:
        effective_dir = output_dir or source.parent
        click.echo(f"  Formats: {', '.join(normalised)}", err=True)
        click.echo(f"  Output:  {effective_dir}/", err=True)

    converter = CastConverter()
    result = converter.convert(
        source=source,
        formats=normalised,
        output_dir=output_dir,
        pipe_mode=pipe_mode,
        allow_flatten=allow_flatten,
    )

    # Emit warnings to stderr
    for warning in result.warnings:
        click.secho(f"  \u26a0 {warning}", fg="yellow", err=True)

    if result.success:
        if pipe_mode and result.stdout_content is not None:
            # Write RDF data to stdout — no trailing noise
            click.echo(result.stdout_content, nl=False)
        else:
            effective_dir = output_dir or source.parent
            click.echo("", err=True)
            for path in result.written_files:
                click.secho(f"  \u2713 {path.name}", fg="green", err=True)
            summary = f"\nCast {len(result.written_files)} file(s) to {effective_dir}/"
            if result.skipped_formats:
                summary += (
                    f"; skipped {', '.join(result.skipped_formats)} (the source's own format)."
                )
            click.secho(summary, fg="cyan", err=True)
        # A skipped format is something to report (#330)
        raise SystemExit(1 if result.skipped_formats else 0)

    elif result.partial_failure:
        click.secho(
            f"\u2717 Partial failure: {', '.join(result.failed_formats)} could not be converted.",
            fg="red",
            err=True,
        )
        effective_dir = output_dir or source.parent
        for path in result.written_files:
            click.secho(f"  \u2713 {path.name}", fg="green", err=True)
        raise SystemExit(1)

    else:
        click.secho(f"\u2717 {result.error}", fg="red", err=True)
        raise SystemExit(2)


# Selector keys understood by select_subjects(), most specific first, used to tell a
# user which section they are missing. Keys defined in the config are appended to
# these, so a profile with custom selector names still gets a usable suggestion.
_SELECTOR_KEYS = BUILTIN_SELECTOR_KEYS

# How many unclaimed subjects to name before summarising the rest.
_UNCLAIMED_SHOWN = 3


def _term_label(graph: Graph, term: Node) -> str:
    """Render a term as a QName using only the bindings the graph already has.

    ``namespace_manager.qname()`` invents and binds prefixes for unknown
    namespaces, which would alter the prefixes of the file being ordered.
    This is read-only: it falls back to the full URI in angle brackets.

    Args:
        graph: RDF graph whose namespace bindings to use
        term: RDF term to render

    Returns:
        QName string, or the bracketed URI when no prefix matches
    """
    if isinstance(term, URIRef):
        best_prefix, best_uri = "", ""
        for prefix, uri in graph.namespace_manager.namespaces():
            if prefix and str(term).startswith(str(uri)) and len(str(uri)) > len(best_uri):
                best_prefix, best_uri = prefix, str(uri)
        if best_prefix:
            return f"{best_prefix}:{str(term)[len(best_uri):]}"
    return f"<{term}>"


def _selector_hints(
    graph: Graph, unclaimed: list[Node], selectors: dict[str, str]
) -> dict[Node, str]:
    """Map each unclaimed subject to the selector key that would have claimed it.

    Args:
        graph: RDF graph being ordered
        unclaimed: Subjects no section of the profile claimed
        selectors: Selector definitions from the ordering config

    Returns:
        Dictionary of subject to selector key, omitting subjects no selector claims
    """
    keys = list(_SELECTOR_KEYS) + [k for k in selectors if k not in _SELECTOR_KEYS]
    remaining = set(unclaimed)
    hints: dict[Node, str] = {}

    for key in keys:
        if not remaining:
            break
        # The config may define keys that resolve to nothing — since #89 those
        # raise rather than returning empty, and this loop is probing on
        # purpose, so skip them instead.
        if not is_known_selector(key, selectors):
            continue
        claimed = select_subjects(graph, key, selectors)
        for subject in list(remaining):
            if subject in claimed:
                hints[subject] = key
                remaining.discard(subject)

    return hints


def _warn_unclaimed(
    graph: Graph, unclaimed: list[Node], prof_name: str, selectors: dict[str, str]
) -> None:
    """Report subjects that no section of a profile claimed.

    Names the terms and the section that would have claimed them: a bare count
    tells the user something is wrong but not what to do about it.

    Args:
        graph: RDF graph being ordered
        unclaimed: Subjects no section claimed, in output order
        prof_name: Profile the loss occurred in
        selectors: Selector definitions from the ordering config
    """
    named = [s for s in unclaimed if not isinstance(s, BNode)]
    anonymous = len(unclaimed) - len(named)
    dropped = sum(1 for s, _, _ in graph if s in set(unclaimed))

    subject_word = "subject" if len(unclaimed) == 1 else "subjects"
    triple_word = "triple" if dropped == 1 else "triples"
    click.secho(
        f"  ⚠ profile '{prof_name}': {len(unclaimed)} {subject_word} claimed by no "
        f"section — {dropped} {triple_word} dropped.",
        fg="yellow",
        err=True,
    )

    hints = _selector_hints(graph, named, selectors)
    for subject in named[:_UNCLAIMED_SHOWN]:
        types = sorted(_term_label(graph, t) for t in graph.objects(subject, RDF.type))
        type_str = f"  ({', '.join(types)})" if types else ""
        click.secho(f"      {_term_label(graph, subject)}{type_str}", fg="yellow", err=True)

    if len(named) > _UNCLAIMED_SHOWN:
        click.secho(f"      … and {len(named) - _UNCLAIMED_SHOWN} more", fg="yellow", err=True)
    if anonymous:
        node_word = "node" if anonymous == 1 else "nodes"
        click.secho(
            f"      + {anonymous} anonymous {node_word} reachable from nothing claimed",
            fg="yellow",
            err=True,
        )

    wanted = sorted(set(hints.values()))
    if wanted:
        selects = ", ".join(f"`select: {key}`" for key in wanted)
        click.secho(f"    add a section with {selects},", fg="yellow", err=True)
        click.secho(
            "    or set `unclaimed: emit` to keep them, or `unclaimed: ignore` if this "
            "profile filters deliberately.",
            fg="yellow",
            err=True,
        )
    else:
        click.secho(
            "    set `unclaimed: emit` to keep them, or `unclaimed: ignore` if this "
            "profile filters deliberately.",
            fg="yellow",
            err=True,
        )


def _report_stamps(graph: Graph, out_graph: Graph, stamps: list[Stamp], header_kept: bool) -> None:
    """Say that a profile wrote an extract, and what its header now claims (#90).

    Printed whatever the ``unclaimed`` policy: ``ignore`` silences the report of what was
    dropped, not a change to what the written file says about itself.

    Args:
        graph: RDF graph being ordered
        out_graph: The stamped graph about to be written
        stamps: What ``stamp_extract`` did to each header
        header_kept: False if the profile omits the header
    """
    total = len(graph)
    kept = total - missing_triples(graph, out_graph)
    lead = f"  \u25c7 extract: {kept} of {total} source triples written."

    def label(term: Node) -> str:
        return _term_label(out_graph, term) if isinstance(term, URIRef) else "an anonymous ontology"

    def changes(stamp: Stamp) -> list[str]:
        lines = [f"owl:versionIRI {_term_label(out_graph, v)} removed" for v in stamp.removed]
        for target in stamp.derived_from:
            done = "added" if target in stamp.added else "already present"
            if target == stamp.ontology:
                done += ": the source has no owl:versionIRI, so it names the ontology's own IRI"
            lines.append(f"prov:wasDerivedFrom {_term_label(out_graph, target)} {done}")
        return lines or ["nothing names the source: not stamped"]

    if not stamps:
        reason = (
            "No owl:Ontology in the source"
            if header_kept
            else "The profile omits the header (header: false)"
        )
        click.secho(f"{lead} {reason}: nothing stamped.", fg="cyan")
    elif len(stamps) == 1:
        click.secho(f"{lead} Stamped {label(stamps[0].ontology)}:", fg="cyan")
        for line in changes(stamps[0]):
            click.secho(f"      {line}", fg="cyan")
    else:
        click.secho(f"{lead} Stamped {len(stamps)} ontology headers:", fg="cyan")
        for stamp in stamps:
            click.secho(f"      {label(stamp.ontology)}", fg="cyan")
            for line in changes(stamp):
                click.secho(f"          {line}", fg="cyan")


def _warn_roots(
    graph: Graph,
    where: str,
    sort_mode: str,
    roots: list[str],
    selected: set[Node],
    placed_by: dict[Node, str],
) -> None:
    """Report the ``roots:`` entries of one section that anchor nothing (#241).

    A root may legitimately miss: a config shared between ontologies names roots that only
    some of them have. So each is reported and the run carries on, exit 0. An entry that is
    not a CURIE or an IRI at all was refused before anything was parsed.

    Args:
        graph: RDF graph being ordered
        where: "profile 'p', section 's'", for the message
        sort_mode: The section's ``sort:``, already checked
        roots: The section's ``roots:``, already checked
        selected: What the section's selector chose, before earlier sections took theirs
        placed_by: The section that placed each subject already written
    """
    if normalise_sort_mode(sort_mode) not in TOPOLOGICAL_MODES:
        click.secho(
            f"  \u26a0 {where}: roots ignored \u2014 sort is {sort_mode!r}; only a topological"
            " sort has branches to lead with.",
            fg="yellow",
            err=True,
        )
        return

    # One line per root, except that roots sharing an undeclared prefix share a line: the
    # list of declared prefixes is the same for each.
    lines: list[str] = []
    undeclared: dict[str, tuple[int, list[str], tuple[str, ...]]] = {}
    ignored = 0
    for root in resolve_roots(graph, roots):
        if root.iri is None:
            if root.error is None:
                continue
            ignored += 1
            prefix = root.error.prefix or ""
            if prefix not in undeclared:
                undeclared[prefix] = (len(lines), [], root.error.bound)
                lines.append("")
            undeclared[prefix][1].append(root.text)
            continue
        named = f"{root.text} \u2192 {root.iri}"
        iri = root.iri
        if all(
            pattern not in graph
            for pattern in ((iri, None, None), (None, iri, None), (None, None, iri))
        ):
            lines.append(f"{named} \u2014 not in this ontology")
        elif iri not in selected:
            lines.append(f"{named} \u2014 in this ontology, but not selected by this section")
        elif iri in placed_by:
            lines.append(f"{named} \u2014 already placed by section '{placed_by[iri]}'")
        else:
            continue
        ignored += 1
    for prefix, (at, texts, bound) in undeclared.items():
        declared = ", ".join(f"{p}:" for p in bound)
        lines[at] = (
            f"{', '.join(texts)} \u2014 prefix '{prefix}:' is not declared by this source"
            f" (declared: {declared})"
        )

    if lines:
        word = "root" if ignored == 1 else "roots"
        click.secho(f"  \u26a0 {where}: {ignored} {word} ignored", fg="yellow", err=True)
        for line in lines:
            click.secho(f"      {line}", fg="yellow", err=True)


def _check_order_sections(ordering_config: OrderingConfig, profile_names: list[str]) -> list[str]:
    """Find every section whose ``select:``, ``sort:`` or ``roots:`` cannot be honoured.

    All three depend on the config alone, so ``order`` checks them for every requested profile
    before it parses the source or writes anything: a refusal found while generating the
    second profile would leave the first one's file behind (#242). Sections are walked as
    ``order`` walks them, and a missing ``sort:`` key means the default, ``qname_alpha``;
    an explicit empty value does not.

    Args:
        ordering_config: The loaded ordering configuration
        profile_names: The profiles about to be generated

    Returns:
        One line per problem, naming the profile and section; empty if there are none
    """
    problems: list[str] = []
    for prof_name in profile_names:
        for sec in ordering_config.get_profile(prof_name).sections:
            if not isinstance(sec, dict) or not sec:
                continue
            sec_name, sec_cfg = next(iter(sec.items()))
            if sec_name == "header":
                continue
            cfg: dict[str, Any] = sec_cfg or {}
            where = f"profile '{prof_name}', section '{sec_name}'"
            select_key: Any = cfg.get("select", sec_name)  # a YAML value, not yet checked
            if not is_known_selector(select_key, ordering_config.selectors):
                problems.append(
                    f"{where}: {unknown_selector_error(select_key, ordering_config.selectors)}"
                )
            try:
                normalise_sort_mode(cfg.get("sort", "qname_alpha"))
            except UnknownSortModeError as exc:
                problems.append(f"{where}: {exc}")
            # Whether a root is a CURIE or an IRI at all needs no prefixes (#241).
            problems.extend(f"{where}: {problem}" for problem in check_roots(cfg.get("roots")))
    return problems


@cli.command()
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.argument("config", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--profile",
    "-p",
    multiple=True,
    help="Profile(s) to generate (default: all profiles in config)",
)
@click.option(
    "--outdir",
    "-o",
    type=click.Path(path_type=Path),
    default="ordered",
    help="Output directory (default: ordered)",
)
@click.option(
    "--overwrite",
    is_flag=True,
    help=(
        "Write into the default output directory even if it holds files "
        "this command did not write"
    ),
)
def order(source: Path, config: Path, profile: tuple[str, ...], outdir: Path, overwrite: bool):
    """Reorder RDF Turtle files according to semantic profiles.

    SOURCE: Input RDF Turtle file (.ttl)
    CONFIG: YAML configuration file defining ordering profiles

    Examples:

        # Generate all profiles defined in config
        rdf-construct order ontology.ttl order.yml

        # Generate only specific profiles
        rdf-construct order ontology.ttl order.yml -p alpha -p logical_topo

        # Custom output directory
        rdf-construct order ontology.ttl order.yml -o output/
    """
    # Load configuration
    try:
        ordering_config = OrderingConfig(config)
    except DuplicateKeyError as e:
        raise Refusal(f"Could not load config {config}: {e}") from e

    # Determine which profiles to generate
    if profile:
        profiles_to_gen = list(profile)
    else:
        profiles_to_gen = ordering_config.list_profiles()

    # Validate requested profiles exist
    for prof_name in profiles_to_gen:
        if prof_name not in ordering_config.profiles:
            raise Refusal(
                f"Profile '{prof_name}' not found in {config}.",
                accepted=ordering_config.list_profiles(),
            )

    # Resolve the unclaimed-subject and header policies before writing anything: a typo in
    # one profile should not surface only after the earlier profiles have been written.
    try:
        unclaimed_policies = {
            prof_name: ordering_config.get_unclaimed_policy(prof_name)
            for prof_name in profiles_to_gen
        }
        header_policies = {
            prof_name: ordering_config.get_header_policy(prof_name) for prof_name in profiles_to_gen
        }
    except ValueError as exc:
        raise Refusal(str(exc)) from exc

    # Every requested section's select:, sort: and roots: too, for the same reason (#242, #241).
    problems = _check_order_sections(ordering_config, profiles_to_gen)
    # And prefix_order's shape: a string would be read a character at a time (#238).
    prefix_order: Any = ordering_config.prefix_order  # a YAML value, not yet checked
    if not isinstance(prefix_order, list) or not all(isinstance(p, str) for p in prefix_order):
        problems.append(
            "prefix_order: expected a list of prefix names, such as [rdf, rdfs, owl];"
            f" got {prefix_order!r}"
        )
    if problems:
        raise Refusal("Nothing was written:\n  " + "\n  ".join(problems))

    check_default_output_dir(outdir, "outdir", "order", overwrite=overwrite)

    # Create output directory
    outdir.mkdir(parents=True, exist_ok=True)

    # Parse source RDF
    click.echo(f"Loading {source}...")
    # The source's own prefixes plus rdf, rdfs, owl, xsd and xml, never rdflib's extended
    # table: under that table a source's `org:` or `dc:` comes back as `org1:` (#239). It is
    # also what `roots:` and `predicate_order` CURIEs resolve against.
    graph = Graph(bind_namespaces="core")
    graph.parse(source.as_posix(), format="turtle")

    # Generate each profile
    for prof_name in profiles_to_gen:
        click.echo(f"Constructing profile: {prof_name}")
        prof = ordering_config.get_profile(prof_name)

        ordered_subjects: list = []
        seen: set = set()
        placed_by: dict[Node, str] = {}  # the section that placed each subject (#241)

        # The header is not a section's to lose (#90): without a header section it still
        # leads the file, and a profile omits it only by saying `header: false`. An omitted
        # header is dropped deliberately, so it is never reported as unclaimed.
        if not header_policies[prof_name]:
            seen.update(graph.subjects(RDF.type, OWL.Ontology))
        elif not prof.has_header_section:
            for s in graph.subjects(RDF.type, OWL.Ontology):
                ordered_subjects.append(s)
                seen.add(s)

        # Process each section
        for sec in prof.sections:
            if not isinstance(sec, dict) or not sec:
                continue

            sec_name, sec_cfg = next(iter(sec.items()))

            # Handle header section - ontology metadata
            if sec_name == "header":
                ontology_subjects = [
                    s for s in graph.subjects(RDF.type, OWL.Ontology) if s not in seen
                ]
                for s in ontology_subjects:
                    ordered_subjects.append(s)
                    seen.add(s)
                    placed_by[s] = sec_name
                continue

            # Regular sections
            sec_cfg = sec_cfg or {}
            select_key = sec_cfg.get("select", sec_name)
            sort_mode = sec_cfg.get("sort", "qname_alpha")
            roots_cfg = sec_cfg.get("roots")

            # Select and sort subjects
            try:
                chosen = select_subjects(graph, select_key, ordering_config.selectors)
            except UnknownSelectorError as exc:
                click.secho(
                    f"\u2717 profile '{prof_name}', section '{sec_name}': {exc}",
                    fg="red",
                    err=True,
                )
                raise SystemExit(2)
            if roots_cfg:
                _warn_roots(
                    graph,
                    f"profile '{prof_name}', section '{sec_name}'",
                    sort_mode,
                    roots_cfg,
                    set(chosen),
                    placed_by,
                )
            chosen = [s for s in chosen if s not in seen]

            ordered = sort_subjects(graph, set(chosen), sort_mode, roots_cfg)

            for s in ordered:
                if s not in seen:
                    ordered_subjects.append(s)
                    seen.add(s)
                    placed_by[s] = sec_name

        # The stamp's property travels with the header it annotates (#90), as the source
        # describes it: a stamped extract read back through the same profile then loses
        # nothing, and a source that types it otherwise keeps that type.
        headers = [s for s in ordered_subjects if (s, RDF.type, OWL.Ontology) in graph]
        if headers and WAS_DERIVED_FROM not in seen and (WAS_DERIVED_FROM, None, None) in graph:
            ordered_subjects.insert(ordered_subjects.index(headers[-1]) + 1, WAS_DERIVED_FROM)
            seen.add(WAS_DERIVED_FROM)

        # Blank nodes carry no identity a section could select them by — they belong
        # to the description of whatever references them. Pull in the ones reachable
        # from the selected subjects whatever the policy says, so a restriction cannot
        # collapse to an empty "[ ]" and assert something the source never did.
        for s in bnode_closure(graph, ordered_subjects):
            ordered_subjects.append(s)
            seen.add(s)

        # Handle the named subjects no section claimed
        unclaimed = [s for s in {s for (s, _, _) in graph} if s not in seen]
        if unclaimed:
            policy = unclaimed_policies[prof_name]
            if policy == "emit":
                for s in sort_subjects(graph, set(unclaimed), "qname_alpha"):
                    ordered_subjects.append(s)
                    seen.add(s)
            elif policy == "warn":
                _warn_unclaimed(
                    graph,
                    sort_subjects(graph, set(unclaimed), "qname_alpha"),
                    prof_name,
                    ordering_config.selectors,
                )

        # Build output graph
        out_graph = build_section_graph(graph, ordered_subjects)

        # A run that dropped anything wrote an extract, not the source, so its header may not
        # claim the source's version (#90). Measured on the graph about to be written, not on
        # the profile's options: a `warn` profile that loses triples is an extract too.
        if missing_triples(graph, out_graph):
            stamps = stamp_extract(graph, out_graph)
            stamped = [st.ontology for st in stamps if st.derived_from]
            if stamped and WAS_DERIVED_FROM not in seen:
                # The stamp's declaration sits with the header it annotates.
                at = max(ordered_subjects.index(o) for o in stamped) + 1
                ordered_subjects.insert(at, WAS_DERIVED_FROM)
                seen.add(WAS_DERIVED_FROM)
            _report_stamps(graph, out_graph, stamps, header_policies[prof_name])

        # Get predicate ordering for this profile
        predicate_order = ordering_config.get_predicate_order(prof_name)

        # Serialise with predicate ordering, declaring prefix_order's prefixes first (#238)
        out_file = outdir / f"{source.stem}-{prof_name}.ttl"
        mark_output_dir(outdir, "order")
        serialise_turtle(
            out_graph, ordered_subjects, out_file, predicate_order, ordering_config.prefix_order
        )
        click.secho(f"  \u2713 {out_file}", fg="green")

    click.secho(f"\nConstructed {len(profiles_to_gen)} profile(s) in {outdir}/", fg="cyan")


@cli.command()
@click.argument("config", type=click.Path(exists=True, path_type=Path))
def profiles(config: Path):
    """List available profiles in a configuration file.

    CONFIG: YAML configuration file to inspect
    """
    try:
        ordering_config = OrderingConfig(config)
    except DuplicateKeyError as e:
        raise Refusal(f"Could not load config {config}: {e}") from e

    click.secho("Available profiles:", fg="cyan", bold=True)
    click.echo()

    for prof_name in ordering_config.list_profiles():
        prof = ordering_config.get_profile(prof_name)
        click.secho(f"  {prof_name}", fg="green", bold=True)
        if prof.description:
            click.echo(f"    {prof.description}")
        click.echo(f"    Sections: {len(prof.sections)}")
        click.echo()


def _docs_entity_filter(
    ctx: click.Context, param: click.Parameter, value: str | None
) -> tuple[str, ...] | None:
    """Read ``--include`` or ``--exclude`` into canonical entity types, or refuse it (#252).

    Refused during argument processing, so before the config is read or anything is written.
    """
    if value is None:
        return None
    try:
        # Split in order, not into a set, so the message names bad values in the order given
        return normalise_docs_entity_types(value.split(","))
    except EntityFilterError as e:
        raise click.BadParameter(str(e), ctx=ctx, param=param) from e


_DOCS_ENTITY_HELP = (
    f"comma-separated: {', '.join(DOCS_ENTITY_TYPE_NAMES)}; "
    "concept_schemes and skos are spellings of concepts"
)


@cli.command()
@click.argument("sources", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
@click.option(
    "--config",
    "-C",
    required=True,
    type=click.Path(exists=True, path_type=Path),
    help="YAML configuration file defining UML contexts",
)
@click.option(
    "--context",
    "-c",
    multiple=True,
    help="Context(s) to generate (default: all contexts in config)",
)
@click.option(
    "--outdir",
    "-o",
    type=click.Path(path_type=Path),
    default="diagrams",
    help="Output directory (default: diagrams)",
)
@click.option(
    "--overwrite",
    is_flag=True,
    help=(
        "Write into the default output directory even if it holds files "
        "this command did not write"
    ),
)
@click.option(
    "--style-config",
    type=click.Path(exists=True, path_type=Path),
    help="Path to style configuration YAML (e.g., examples/uml_styles.yml)",
)
@click.option("--style", "-s", help="Style scheme name to use (e.g., 'default', 'ies_semantic')")
@click.option(
    "--layout-config",
    type=click.Path(exists=True, path_type=Path),
    help="Path to layout configuration YAML (e.g., examples/uml_layouts.yml)",
)
@click.option("--layout", "-l", help="Layout name to use (e.g., 'hierarchy', 'compact')")
@click.option(
    "--rendering-mode",
    "-r",
    type=click.Choice(RENDERING_MODES, case_sensitive=False),
    default="default",
    help="Rendering mode: 'default' (custom stereotypes) or 'odm' (OMG ODM RDF Profile compliant)",
)
def uml(
    sources,
    config,
    context,
    outdir,
    overwrite,
    style_config,
    style,
    layout_config,
    layout,
    rendering_mode,
):
    """Generate UML class diagrams from RDF ontologies.

    SOURCES: One or more RDF Turtle files (.ttl). The first file is the primary
    source; additional files provide supporting definitions (e.g., imported
    ontologies for complete class hierarchies).

    Examples:

        # Basic usage - single source
        rdf-construct uml ontology.ttl -C contexts.yml

        # Multiple sources - primary + supporting ontology
        rdf-construct uml building.ttl ies4.ttl -C contexts.yml

        # Multiple sources with styling (hierarchy inheritance works!)
        rdf-construct uml building.ttl ies4.ttl -C contexts.yml \\
            --style-config ies_colours.yml --style ies_full

        # Generate specific context with ODM mode
        rdf-construct uml building.ttl ies4.ttl -C contexts.yml -c core -r odm
    """
    # Load style if provided
    style_scheme = None
    if style_config and style:
        try:
            style_cfg = load_style_config(style_config)
        except DuplicateKeyError as e:
            raise Refusal(f"Could not load config {style_config}: {e}") from e
        try:
            style_scheme = style_cfg.get_scheme(style)
            click.echo(f"Using style: {style}")
        except KeyError as e:
            raise Refusal(
                f"Style scheme '{style}' not found in {style_config}.",
                accepted=style_cfg.list_schemes(),
            ) from e

    # Load layout if provided
    layout_cfg = None
    if layout_config and layout:
        try:
            layout_mgr = load_layout_config(layout_config)
        except DuplicateKeyError as e:
            raise Refusal(f"Could not load config {layout_config}: {e}") from e
        try:
            layout_cfg = layout_mgr.get_layout(layout)
            click.echo(f"Using layout: {layout}")
        except KeyError as e:
            raise Refusal(
                f"Layout '{layout}' not found in {layout_config}.",
                accepted=layout_mgr.list_layouts(),
            ) from e

    # Display rendering mode
    if rendering_mode == "odm":
        click.echo("Using rendering mode: ODM RDF Profile (OMG compliant)")
    else:
        click.echo("Using rendering mode: default")

    # Load UML configuration
    try:
        uml_config = load_uml_config(config)
    except DuplicateKeyError as e:
        raise Refusal(f"Could not load config {config}: {e}") from e

    # Determine which contexts to generate
    if context:
        contexts_to_gen = list(context)
    else:
        contexts_to_gen = uml_config.list_contexts()

    # Validate requested contexts exist
    for ctx_name in contexts_to_gen:
        if ctx_name not in uml_config.contexts:
            raise Refusal(
                f"Context '{ctx_name}' not found in {config}.",
                accepted=uml_config.list_contexts(),
            )

    check_default_output_dir(outdir, "outdir", "uml", overwrite=overwrite)

    # Create output directory
    # ToDo - handle exceptions properly
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    # Parse source RDF files into a single graph
    # The first source is considered the "primary" (used for output naming)
    primary_source = sources[0]
    graph = Graph()

    for source in sources:
        click.echo(f"Loading {source}...")
        # Guess format from extension
        suffix = source.suffix.lower()
        if suffix in (".ttl", ".turtle"):
            fmt = "turtle"
        elif suffix in (".rdf", ".xml", ".owl"):
            fmt = "xml"
        elif suffix in (".nt", ".ntriples"):
            fmt = "nt"
        elif suffix in (".n3",):
            fmt = "n3"
        elif suffix in (".jsonld", ".json"):
            fmt = "json-ld"
        else:
            fmt = "turtle"  # Default to turtle

        graph.parse(source.as_posix(), format=fmt)

    if len(sources) > 1:
        click.echo(f"  Merged {len(sources)} source files ({len(graph)} triples total)")

    # Get selectors from defaults (if any)
    selectors = uml_config.defaults.get("selectors", {})

    # Generate each context
    for ctx_name in contexts_to_gen:
        click.echo(f"Generating diagram: {ctx_name}")
        ctx = uml_config.get_context(ctx_name)

        # Select entities
        entities = collect_diagram_entities(graph, ctx, selectors)

        # Build output filename (include mode suffix for ODM)
        if rendering_mode == "odm":
            out_file = outdir / f"{primary_source.stem}-{ctx_name}-odm.puml"
        else:
            out_file = outdir / f"{primary_source.stem}-{ctx_name}.puml"

        # Render with optional style and layout
        mark_output_dir(outdir, "uml")
        if rendering_mode == "odm":
            render_odm_plantuml(graph, entities, out_file, style_scheme, layout_cfg)
        else:
            render_plantuml(graph, entities, out_file, style_scheme, layout_cfg)

        click.secho(f"  \u2713 {out_file}", fg="green")
        click.echo(
            f"    Classes: {len(entities['classes'])}, "
            f"Properties: {len(entities['object_properties']) + len(entities['datatype_properties'])}, "
            f"Instances: {len(entities['instances'])}"
        )

    click.secho(f"\nGenerated {len(contexts_to_gen)} diagram(s) in {outdir}/", fg="cyan")


@cli.command()
@click.argument("config", type=click.Path(exists=True, path_type=Path))
def contexts(config: Path):
    """List available UML contexts in a configuration file.

    CONFIG: YAML configuration file to inspect
    """
    try:
        uml_config = load_uml_config(config)
    except DuplicateKeyError as e:
        raise Refusal(f"Could not load config {config}: {e}") from e

    click.secho("Available UML contexts:", fg="cyan", bold=True)
    click.echo()

    for ctx_name in uml_config.list_contexts():
        ctx = uml_config.get_context(ctx_name)
        click.secho(f"  {ctx_name}", fg="green", bold=True)
        if ctx.description:
            click.echo(f"    {ctx.description}")

        # Show selection strategy
        if ctx.root_classes:
            click.echo(f"    Roots: {', '.join(ctx.root_classes)}")
        elif ctx.focus_classes:
            click.echo(f"    Focus: {', '.join(ctx.focus_classes)}")
        elif ctx.selector:
            click.echo(f"    Selector: {ctx.selector}")

        if ctx.include_descendants:
            depth_str = f"depth={ctx.max_depth}" if ctx.max_depth else "unlimited"
            click.echo(f"    Includes descendants ({depth_str})")

        click.echo(f"    Properties: {ctx.property_mode}")
        click.echo()


@cli.command()
@click.argument("sources", nargs=-1, type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--level",
    "-l",
    type=click.Choice(["strict", "standard", "relaxed"], case_sensitive=False),
    default="standard",
    help="Strictness level (default: standard)",
)
@click.option(
    "--format",
    "-f",
    "output_format",  # Renamed to avoid shadowing builtin
    type=click.Choice(["text", "json"], case_sensitive=False),
    default="text",
    help="Output format (default: text)",
)
@click.option(
    "--config",
    "-c",
    type=click.Path(exists=True, path_type=Path),
    help="Path to .rdf-lint.yml configuration file",
)
@click.option(
    "--enable",
    "-e",
    multiple=True,
    help="Enable specific rules (can be used multiple times)",
)
@click.option(
    "--disable",
    "-d",
    multiple=True,
    help="Disable specific rules (can be used multiple times)",
)
@click.option(
    "--no-colour",
    "--no-color",
    is_flag=True,
    help="Disable coloured output",
)
@click.option(
    "--list-rules",
    "list_rules_flag",
    is_flag=True,
    help="List available rules and exit",
)
@click.option(
    "--init",
    "init_config",
    is_flag=True,
    help="Generate a default .rdf-lint.yml config file and exit",
)
@click.option(
    "--fail-on",
    type=click.Choice(LINT_FAIL_ON),
    default="error",
    show_default=True,
    help=(
        "Lowest severity that makes the run exit 1 ('never' exits 0 unless a file "
        "could not be parsed)"
    ),
)
def lint(
    sources: tuple[Path, ...],
    level: str,
    output_format: str,
    config: Path | None,
    enable: tuple[str, ...],
    disable: tuple[str, ...],
    no_colour: bool,
    list_rules_flag: bool,  # Must match the name above
    init_config: bool,
    fail_on: str,
):
    """Check RDF ontologies for quality issues.

    Performs static analysis to detect structural problems, missing
    documentation, and best practice violations.

    \b
    SOURCES: One or more RDF files to check (.ttl, .rdf, .owl, etc.)

    \b
    Exit codes:
      0 - No findings at or above --fail-on (default: error)
      1 - Findings at or above --fail-on
      2 - Input refused, a file could not be parsed, or run failed

    \b
    Examples:
      # Basic usage
      rdf-construct lint ontology.ttl

      # Multiple files
      rdf-construct lint core.ttl domain.ttl

      # Strict mode (warnings become errors)
      rdf-construct lint ontology.ttl --level strict

      # Fail CI on warnings as well as errors
      rdf-construct lint ontology.ttl --fail-on warning

      # JSON output for CI
      rdf-construct lint ontology.ttl --format json

      # Use config file
      rdf-construct lint ontology.ttl --config .rdf-lint.yml

      # Enable/disable specific rules
      rdf-construct lint ontology.ttl --enable orphan-class --disable missing-comment

      # List available rules
      rdf-construct lint --list-rules
    """
    if init_config and list_rules_flag:
        raise Refusal("--init and --list-rules cannot be combined; run them separately.")

    # Handle --init flag
    if init_config:
        from .lint import create_default_config

        config_path = Path(".rdf-lint.yml")
        if config_path.exists():
            raise Refusal(f"Config file already exists: {config_path}")

        config_content = create_default_config()
        config_path.write_text(config_content)
        click.secho(f"Created {config_path}", fg="green")
        return

    # Handle --list-rules flag
    if list_rules_flag:
        from .lint import get_all_rules

        rules = get_all_rules()
        click.secho("Available lint rules:", fg="cyan", bold=True)
        click.echo()

        # Group by category
        categories: dict[str, list] = {}
        for rule_id, spec in sorted(rules.items()):
            cat = spec.category
            if cat not in categories:
                categories[cat] = []
            categories[cat].append(spec)

        for category, specs in sorted(categories.items()):
            click.secho(f"  {category.title()}", fg="yellow", bold=True)
            for spec in specs:
                severity_color = {
                    "error": "red",
                    "warning": "yellow",
                    "info": "blue",
                }[spec.default_severity.value]
                click.echo(
                    f"    {spec.rule_id}: "
                    f"{click.style(spec.default_severity.value, fg=severity_color)} - "
                    f"{spec.description}"
                )
            click.echo()

        return

    # Validate we have sources for actual linting
    if not sources:
        raise Refusal("No source files specified.")

    lint_config: LintConfig
    config_used: Path | None = None

    if config:
        # Load from specified config file
        try:
            lint_config = load_lint_config(config)
            config_used = config
            click.echo(f"Using config: {config}")
        except (FileNotFoundError, ValueError) as e:
            raise Refusal(f"Could not load config {config}: {e}") from e
    else:
        # Try to find config file automatically
        found_config = find_config_file()
        if found_config:
            try:
                lint_config = load_lint_config(found_config)
                config_used = found_config
                click.echo(f"Using config: {found_config}")
            except (FileNotFoundError, ValueError) as e:
                raise Refusal(f"Could not load config {found_config}: {e}") from e
        else:
            lint_config = LintConfig()

    # Apply CLI overrides
    if flag_given("level"):
        lint_config.level = level

    try:
        check_rule_ids(enable, "--enable")
        check_rule_ids(disable, "--disable")
    except ValueError as e:
        raise Refusal(str(e)) from e

    # Whether the loaded config selects rules itself, before the flags overwrite it
    config_selects = bool(lint_config.enabled_rules or lint_config.disabled_rules)

    if enable:
        lint_config.enabled_rules = set(enable)
    if disable:
        lint_config.disabled_rules.update(disable)

    # Refuse an empty selection before any file is read (#293)
    try:
        lint_config.get_effective_rules()
    except ValueError as e:
        message = str(e)
        if config_used is not None and config_selects and (enable or disable):
            message += (
                f"\n--enable replaces the enable: list in {config_used}; "
                "--disable adds to its disable: list."
            )
        raise Refusal(message) from e

    # Create engine and run
    engine = LintEngine(lint_config)

    click.echo(f"Scanning {len(sources)} file(s)...")
    click.echo()

    # An external_namespaces CURIE a file does not bind is refused before any finding is shown
    try:
        summary = engine.lint_files(list(sources))
    except ValueError as e:
        raise Refusal(str(e)) from e

    # Format and output results
    use_colour = not no_colour and output_format == "text"
    formatter = get_lint_formatter(output_format, use_colour=use_colour)

    output = formatter.format_summary(summary)
    click.echo(output)

    raise SystemExit(_lint_exit_code(summary, fail_on))


def _lint_exit_code(summary: LintSummary, fail_on: str) -> int:
    """Map a lint summary to an exit code (#286).

    The engine reports severities; this decides what they mean for the process.

    Args:
        summary: The completed lint run.
        fail_on: Lowest severity that counts as a finding: error, warning, info or never.

    Returns:
        2 if any file could not be parsed, whatever ``fail_on`` says (#322); otherwise 1 if any
        finding is at or above ``fail_on``, and 0 if none is.
    """
    if summary.unparsed:
        return 2
    counts = {
        "error": summary.total_errors,
        "warning": summary.total_errors + summary.total_warnings,
        "info": summary.total_errors + summary.total_warnings + summary.total_info,
        "never": 0,
    }
    return 1 if counts[fail_on] > 0 else 0


def _change_type_filter(
    ctx: click.Context, param: click.Parameter, value: str | None
) -> tuple[str, ...] | None:
    """Read ``--show`` or ``--hide`` into canonical change types, or refuse it (#144).

    Refused during argument processing, so before ``-o`` is checked or a file is parsed.
    """
    if value is None:
        return None
    try:
        # Split in order, not into a set, so the message names bad values in the order given
        return normalise_change_types(value.split(","))
    except UnknownFilterError as e:
        raise click.BadParameter(str(e), ctx=ctx, param=param) from e


def _entity_type_filter(
    ctx: click.Context, param: click.Parameter, value: str | None
) -> tuple[str, ...] | None:
    """Read ``--entities`` into canonical entity types, or refuse it (#144)."""
    if value is None:
        return None
    try:
        return normalise_entity_types(value.split(","))
    except UnknownFilterError as e:
        raise click.BadParameter(str(e), ctx=ctx, param=param) from e


@cli.command()
@click.argument("old_file", type=click.Path(exists=True, path_type=Path))
@click.argument("new_file", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Write output to file instead of stdout",
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["text", "markdown", "md", "json"], case_sensitive=False),
    default="text",
    help="Output format (default: text)",
)
@click.option(
    "--show",
    type=str,
    callback=_change_type_filter,
    help=f"Show only these change types (comma-separated: {','.join(CHANGE_TYPE_NAMES)}). "
    "Changes only what is shown, never the exit code",
)
@click.option(
    "--hide",
    type=str,
    callback=_change_type_filter,
    help="Hide these change types (comma-separated); not with --show",
)
@click.option(
    "--entities",
    type=str,
    callback=_entity_type_filter,
    help=f"Show only these entity types (comma-separated: {', '.join(ENTITY_TYPE_NAMES)})",
)
@click.option(
    "--ignore-predicates",
    type=str,
    help="Ignore these predicates in comparison (comma-separated CURIEs)",
)
def diff(
    old_file: Path,
    new_file: Path,
    output: Path | None,
    output_format: str,
    show: tuple[str, ...] | None,
    hide: tuple[str, ...] | None,
    entities: tuple[str, ...] | None,
    ignore_predicates: str | None,
):
    """Compare two RDF files and show semantic differences.

    Compares OLD_FILE to NEW_FILE and reports changes, ignoring cosmetic
    differences like statement order, prefix bindings, and whitespace.

    \b
    Examples:
        rdf-construct diff v1.0.ttl v1.1.ttl
        rdf-construct diff v1.0.ttl v1.1.ttl --format markdown -o CHANGELOG.md
        rdf-construct diff old.ttl new.ttl --show added,removed
        rdf-construct diff old.ttl new.ttl --entities classes

    \b
    Exit codes:
        0 - Graphs are semantically identical (a filter never changes the exit code)
        1 - Differences were found
        2 - Error occurred
    """
    # A filter that can show nothing is refused before anything is read or written (#144)
    try:
        build_filter(show, hide, entities, labels=("--show", "--hide", "--entities"))
    except UnknownFilterError as e:
        raise click.UsageError(str(e), ctx=click.get_current_context()) from e

    if output:
        check_outputs([("-o", output)], [old_file, new_file])

    try:
        # Parse ignored predicates
        ignore_preds: set[URIRef] | None = None
        ignored: list[str] = []
        if ignore_predicates:
            temp_graph = Graph()
            temp_graph.parse(str(old_file), format="turtle")

            ignore_preds = set()
            for pred_str in ignore_predicates.split(","):
                pred_str = pred_str.strip()
                uri = expand_curie(temp_graph, pred_str)
                if uri:
                    ignore_preds.add(uri)
                    ignored.append(pred_str)
                else:
                    click.secho(
                        f"Warning: Could not expand predicate '{pred_str}'",
                        fg="yellow",
                        err=True,
                    )

        # Perform comparison
        click.echo(f"Comparing {old_file.name} \u2192 {new_file.name}...", err=True)
        diff_result = compare_files(old_file, new_file, ignore_predicates=ignore_preds)

        # Apply filters. The filtered diff counts what it leaves out, so its is_identical,
        # and with it the exit code, still describes the graphs (#144)
        if show or hide or entities:
            diff_result = filter_diff(
                diff_result,
                show_types=set(show) if show else None,
                hide_types=set(hide) if hide else None,
                entity_types=set(entities) if entities else None,
            )

        # Load graph for CURIE formatting
        graph_for_format = None
        if output_format in ("text", "markdown", "md"):
            graph_for_format = Graph()
            graph_for_format.parse(str(new_file), format="turtle")

        # Format output
        formatted = format_diff(diff_result, format_name=output_format, graph=graph_for_format)

        # Write output
        if output:
            output.write_text(formatted)
            click.secho(f"\u2713 Wrote diff to {output}", fg="green", err=True)
        else:
            click.echo(formatted)

        # Exit code: 0 if identical, 1 if different
        if diff_result.is_identical:
            # Identical under the comparison asked for: say which predicates it ignored (#144)
            ignoring = f", ignoring {', '.join(dict.fromkeys(ignored))}" if ignored else ""
            click.secho(f"Graphs are semantically identical{ignoring}.", fg="green", err=True)
            sys.exit(0)
        else:
            sys.exit(1)

    except FileNotFoundError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)
    except ValueError as e:
        click.secho(f"Error parsing RDF: {e}", fg="red", err=True)
        sys.exit(2)
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)


@cli.command()
@click.argument(
    "sources", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False, path_type=Path)
)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    default="docs",
    help="Output directory (default: docs)",
)
@click.option(
    "--overwrite",
    is_flag=True,
    help=(
        "Write into the default output directory even if it holds files "
        "this command did not write"
    ),
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["html", "markdown", "md", "json"], case_sensitive=False),
    default="html",
    help="Output format (default: html)",
)
@click.option(
    "--config",
    "-C",
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Path to configuration YAML file",
)
@click.option(
    "--template",
    "-t",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Path to custom template directory",
)
@click.option(
    "--single-page",
    is_flag=True,
    help="Generate single-page documentation",
)
@click.option(
    "--title",
    help="Override ontology title",
)
@click.option(
    "--no-search",
    is_flag=True,
    help="Disable search index generation (HTML only)",
)
@click.option(
    "--no-instances",
    is_flag=True,
    help="Exclude instances from documentation",
)
@click.option(
    "--no-shapes",
    is_flag=True,
    help="Exclude SHACL shapes from documentation",
)
@click.option(
    "--no-skos",
    is_flag=True,
    help="Exclude SKOS concepts and concept schemes from documentation",
)
@click.option(
    "--include",
    type=str,
    callback=_docs_entity_filter,
    help=f"Include only these entity types ({_DOCS_ENTITY_HELP})",
)
@click.option(
    "--exclude",
    type=str,
    callback=_docs_entity_filter,
    help=f"Exclude these entity types ({_DOCS_ENTITY_HELP})",
)
def docs(
    sources: tuple[Path, ...],
    output: Path,
    overwrite: bool,
    output_format: str,
    config: Path | None,
    template: Path | None,
    single_page: bool,
    title: str | None,
    no_search: bool,
    no_instances: bool,
    no_shapes: bool,
    no_skos: bool,
    include: tuple[str, ...] | None,
    exclude: tuple[str, ...] | None,
):
    """Generate documentation from RDF ontologies.

    SOURCES: One or more RDF files to generate documentation from.

    \b
    Examples:
        # Basic HTML documentation
        rdf-construct docs ontology.ttl

        # Markdown output to custom directory
        rdf-construct docs ontology.ttl --format markdown -o api-docs/

        # Single-page HTML with custom title
        rdf-construct docs ontology.ttl --single-page --title "My Ontology"

        # JSON output for custom rendering
        rdf-construct docs ontology.ttl --format json

        # Use custom templates
        rdf-construct docs ontology.ttl --template my-templates/

        # Generate from multiple sources (merged)
        rdf-construct docs domain.ttl foundation.ttl -o docs/

    \b
    Output formats:
        html      - Navigable HTML pages with search (default)
        markdown  - GitHub/GitLab compatible Markdown
        json      - Structured JSON for custom rendering
    """
    from rdflib import Graph

    from rdf_construct.docs import DocsConfig, DocsGenerator, load_docs_config

    # Load or create configuration
    if config:
        try:
            doc_config = load_docs_config(config)
        except (OSError, yaml.YAMLError, ValueError) as e:
            raise Refusal(f"Could not read config {config}: {e}") from e
    else:
        doc_config = DocsConfig()

    # Whether the config itself switched an entity type off, for the refusal below (#252)
    config_switched_off = config is not None and not all(
        getattr(doc_config, toggle)
        for toggles in DOCS_ENTITY_TYPE_TOGGLES.values()
        for toggle in toggles
    )

    # Apply CLI overrides
    if flag_given("output"):
        doc_config.output_dir = output
    if flag_given("output_format"):
        doc_config.format = "markdown" if output_format == "md" else output_format
    if flag_given("single_page"):
        doc_config.single_page = single_page
    if flag_given("no_search"):
        doc_config.include_search = not no_search
    if flag_given("no_instances"):
        doc_config.include_instances = not no_instances
    if flag_given("no_shapes"):
        doc_config.include_shapes = not no_shapes
    if flag_given("no_skos"):
        doc_config.include_skos = not no_skos

    if template:
        doc_config.template_dir = template
    if title:
        doc_config.title = title

    # Entity filters (#252). The names were checked by the option callbacks; what is left is
    # whether they contradict a --no- flag, and whether anything is left to document. Both
    # are refused here, before anything is written.
    if include is not None:
        for flag_name, option, entity_type in (
            ("no_instances", "--no-instances", "instances"),
            ("no_shapes", "--no-shapes", "shapes"),
            ("no_skos", "--no-skos", "concepts"),
        ):
            if flag_given(flag_name) and entity_type in include:
                raise click.UsageError(
                    f"{option} and --include {entity_type} contradict each other; drop one.",
                    ctx=click.get_current_context(),
                )
    try:
        apply_entity_filter(doc_config, include, exclude)
    except EntityFilterError as e:
        # Name what switched the types off. --include sets every toggle, so after it only
        # --exclude counts; without it, the --no- flags and the config count too.
        switched_off = []
        if include is not None:
            switched_off.append(f"--include {','.join(include)}")
        else:
            for flag_name, option in (
                ("no_instances", "--no-instances"),
                ("no_shapes", "--no-shapes"),
                ("no_skos", "--no-skos"),
            ):
                if flag_given(flag_name):
                    switched_off.append(option)
            if config_switched_off:
                switched_off.append(f"the include_* keys in {config}")
        if exclude is not None:
            switched_off.append(f"--exclude {','.join(exclude)}")
        named = " and ".join(
            [", ".join(switched_off[:-1]), switched_off[-1]] if switched_off[1:] else switched_off
        )
        # "the include_* keys" is plural on its own; a single option is not
        plural = len(switched_off) > 1 or (include is None and exclude is None)
        verb = "leave" if plural else "leaves"
        raise Refusal(f"Nothing to document: {named} {verb} no entity type switched on.") from e

    # Refuse what would fail before anything is written (#301). The generator creates the
    # output directory, so every check, the parse included, comes before it runs: a refusal
    # leaves no directory behind for a later run to mistake for its own (#261).
    template_dir = doc_config.template_dir
    if doc_config.format.lower() == "html" and template_dir and template_dir.exists():
        entry = "single_page.html.jinja" if doc_config.single_page else "index.html.jinja"
        if not (template_dir / "html" / entry).is_file():
            raise Refusal(f"Template directory {template_dir} has no html/{entry}.")

    for path in (doc_config.output_dir, *doc_config.output_dir.parents):
        if path.is_symlink() and not path.exists():
            raise Refusal(
                f"Cannot write to {doc_config.output_dir}: {path} is a broken symbolic link."
            )
        if path.exists():
            if not path.is_dir():
                raise Refusal(
                    f"Cannot write to {doc_config.output_dir}: {path} is a file, not a directory."
                )
            break

    # A config's output_dir names the directory as surely as -o does. DocsConfig keeps no
    # record of which keys it was given, so read the key from the file itself.
    config_named_output = False
    if config:
        config_data = safe_load(config.read_text())
        config_named_output = isinstance(config_data, dict) and "output_dir" in config_data
    check_default_output_dir(
        doc_config.output_dir, "output", "docs", overwrite=overwrite, named=config_named_output
    )

    # Load RDF sources
    click.echo(f"Loading {len(sources)} source file(s)...")
    graph = Graph()

    for source in sources:
        click.echo(f"  Parsing {source.name}...")

        # Determine format from extension
        suffix = source.suffix.lower()
        format_map = {
            ".ttl": "turtle",
            ".turtle": "turtle",
            ".rdf": "xml",
            ".xml": "xml",
            ".owl": "xml",
            ".nt": "nt",
            ".ntriples": "nt",
            ".n3": "n3",
            ".jsonld": "json-ld",
            ".json": "json-ld",
        }
        rdf_format = format_map.get(suffix, "turtle")

        parse_into(graph, source, rdf_format)

    click.echo(f"  Total: {len(graph)} triples")
    click.echo()

    # Generate documentation
    click.echo(f"Generating {doc_config.format} documentation...")

    generator = DocsGenerator(doc_config)
    result = generator.generate(graph)

    # Summary
    click.echo()
    click.secho(f"\u2713 Generated {result.total_pages} files to {result.output_dir}/", fg="green")
    click.echo(f"  Classes: {result.classes_count}")
    click.echo(f"  Properties: {result.properties_count}")
    click.echo(f"  Instances: {result.instances_count}")
    if result.shapes_count:
        click.echo(f"  Shapes: {result.shapes_count}")
    if result.concepts_count or result.concept_schemes_count:
        click.echo(f"  Concepts: {result.concepts_count}")
        click.echo(f"  Concept schemes: {result.concept_schemes_count}")

    # Show entry point
    if doc_config.format == "html":
        index_path = result.output_dir / "index.html"
        click.echo()
        click.secho(f"Open {index_path} in your browser to view the documentation.", fg="cyan")


@cli.command("shacl-gen")
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Output file path (default: <source>-shapes.ttl)",
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["turtle", "ttl", "json-ld", "jsonld"], case_sensitive=False),
    default="turtle",
    help="Output format (default: turtle)",
)
@click.option(
    "--level",
    "-l",
    type=click.Choice(["minimal", "standard", "strict"], case_sensitive=False),
    default="standard",
    help="Strictness level for constraint generation (default: standard; strict is "
    "currently the same as standard)",
)
@click.option(
    "--config",
    "-C",
    type=click.Path(exists=True, path_type=Path),
    help="YAML configuration file",
)
@click.option(
    "--classes",
    type=str,
    help="Comma-separated classes to generate shapes for: CURIEs (ex:Dog), <IRI>s, full "
    "IRIs, or bare local names (Dog). A name that matches no class, or more than one, "
    "is refused.",
)
@click.option(
    "--closed",
    is_flag=True,
    help="Generate closed shapes, at any level: a node may carry only the properties its "
    "class's hierarchy declares, rdf:type and ignored_properties",
)
@click.option(
    "--default-severity",
    type=click.Choice(["violation", "warning", "info"], case_sensitive=False),
    default="violation",
    help="sh:severity for every generated shape (default: none written, which SHACL "
    "reads as violation)",
)
@click.option(
    "--no-labels",
    is_flag=True,
    help="Don't include rdfs:label as sh:name",
)
@click.option(
    "--no-descriptions",
    is_flag=True,
    help="Don't include rdfs:comment as sh:description",
)
@click.option(
    "--no-inherit",
    is_flag=True,
    help="Don't inherit constraints from superclasses",
)
def shacl_gen(
    source: Path,
    output: Path | None,
    output_format: str,
    level: str,
    config: Path | None,
    classes: str | None,
    closed: bool,
    default_severity: str,
    no_labels: bool,
    no_descriptions: bool,
    no_inherit: bool,
):
    """Generate SHACL validation shapes from OWL ontology.

    Converts OWL class definitions to SHACL NodeShapes, extracting
    constraints from domain/range declarations, cardinality restrictions,
    functional properties, and other OWL patterns.

    SOURCE: Input RDF ontology file (.ttl, .rdf, .owl, etc.)

    \b
    Strictness levels:
      minimal   - Basic type constraints only (sh:class, sh:datatype)
      standard  - Adds cardinality, functional property and enumeration
                  (sh:in) constraints
      strict    - Currently the same as standard

    \b
    Examples:
        # Basic generation
        rdf-construct shacl-gen ontology.ttl

        # Generate closed shapes
        rdf-construct shacl-gen ontology.ttl --closed

        # Custom output path and format
        rdf-construct shacl-gen ontology.ttl -o shapes.ttl --format turtle

        # Focus on specific classes
        rdf-construct shacl-gen ontology.ttl --classes "ex:Building,ex:Floor"

        # Use configuration file
        rdf-construct shacl-gen ontology.ttl --config shacl-config.yml

        # Generate warnings instead of violations
        rdf-construct shacl-gen ontology.ttl --default-severity warning
    """
    from rdflib import Graph

    from rdf_construct.core.utils import extract_prefix_map
    from rdf_construct.shacl import (
        ShaclSelectionError,
        ShapeGenerator,
        load_shacl_config,
        ShaclConfig,
        StrictnessLevel,
        Severity,
    )
    from rdf_construct.shacl.selection import display

    # Determine output path
    if output is None:
        suffix = ".json" if "json" in output_format.lower() else ".ttl"
        output = source.with_stem(f"{source.stem}-shapes").with_suffix(suffix)

    # Normalise format string
    if output_format.lower() in ("ttl", "turtle"):
        output_format = "turtle"
    elif output_format.lower() in ("json-ld", "jsonld"):
        output_format = "json-ld"

    check_outputs([("-o", output)], [source, *([config] if config else [])])

    try:
        # Load configuration from file or build from CLI options
        if config:
            shacl_config = load_shacl_config(config)
            click.echo(f"Loaded configuration from {config}")
        else:
            shacl_config = ShaclConfig()

        # Apply CLI overrides
        if flag_given("level"):
            shacl_config.level = StrictnessLevel(level.lower())

        if classes:
            shacl_config.target_classes = [c.strip() for c in classes.split(",")]

        if closed:
            shacl_config.closed = True

        if flag_given("default_severity"):
            shacl_config.default_severity = Severity(default_severity.lower())

        if no_labels:
            shacl_config.include_labels = False

        if no_descriptions:
            shacl_config.include_descriptions = False

        if no_inherit:
            shacl_config.inherit_constraints = False

        # Generate shapes
        click.echo(f"Generating SHACL shapes from {source}...")
        click.echo(f"  Level: {shacl_config.level.value}")

        source_graph = Graph(bind_namespaces="core")
        source_graph.parse(str(source), format="turtle")
        generator = ShapeGenerator(source_graph, shacl_config)
        selection = generator.selection

        if selection.targets:
            prefixes = extract_prefix_map(source_graph)
            shown = ", ".join(display(t, prefixes) for t in selection.targets)
            click.echo(f"  Target classes: {shown}")

        if selection.notes:
            click.secho("Notes:", err=True)
            for note in selection.notes:
                click.echo(f"  {note}", err=True)

        shapes_graph = generator.generate()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(shapes_graph.serialize(format=output_format))

        # Count generated shapes
        from rdf_construct.shacl import SH

        num_shapes = len(list(shapes_graph.subjects(predicate=None, object=SH.NodeShape)))
        num_closed = len(set(shapes_graph.subjects(SH.closed, None)))

        click.secho(f"\u2713 Generated {num_shapes} shape(s) to {output}", fg="green")

        # Derived from what was written, not from the flag (#224)
        if num_closed:
            click.echo(f"  (closed shapes enabled: {num_closed} closed)")

    except ShaclSelectionError as e:
        raise Refusal(f"Selection refused, nothing written:\n{e}") from e
    except FileNotFoundError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        raise SystemExit(2)
    except ValueError as e:
        click.secho(f"Configuration error: {e}", fg="red", err=True)
        raise SystemExit(2)
    except Exception as e:
        click.secho(f"Error generating shapes: {e}", fg="red", err=True)
        raise SystemExit(2)


# Output format choices
OUTPUT_FORMATS = ["turtle", "ttl", "xml", "rdfxml", "jsonld", "json-ld", "nt", "ntriples"]


@cli.command()
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Output file path (default: source name with .ttl extension)",
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(OUTPUT_FORMATS, case_sensitive=False),
    default="turtle",
    help="Output RDF format (default: turtle)",
)
@click.option(
    "--namespace",
    "-n",
    help="Default namespace URI for the ontology",
)
@click.option(
    "--config",
    "-C",
    type=click.Path(exists=True, path_type=Path),
    help="Path to YAML configuration file",
)
@click.option(
    "--merge",
    "-m",
    type=click.Path(exists=True, path_type=Path),
    help="Existing ontology file to merge with",
)
@click.option(
    "--validate",
    "-v",
    is_flag=True,
    help="Check the diagram and the RDF it converts to, without writing output",
)
@click.option(
    "--strict",
    is_flag=True,
    help="Treat warnings as errors: exit 1 and write nothing",
)
@click.option(
    "--language",
    "-l",
    default="en",
    help="Language tag for labels/comments (default: en)",
)
@click.option(
    "--no-labels",
    is_flag=True,
    help="Don't auto-generate rdfs:label triples",
)
def puml2rdf(
    source: Path,
    output: Path | None,
    output_format: str,
    namespace: str | None,
    config: Path | None,
    merge: Path | None,
    validate: bool,
    strict: bool,
    language: str,
    no_labels: bool,
):
    """Convert PlantUML class diagram to RDF ontology.

    Parses a PlantUML file and generates an RDF/OWL ontology.
    Supports classes, attributes, inheritance, and associations.

    SOURCE: PlantUML file (.puml or .plantuml)

    \b
    Examples:
        # Basic conversion
        rdf-construct puml2rdf design.puml

        # Custom output and namespace
        rdf-construct puml2rdf design.puml -o ontology.ttl -n http://example.org/ont#

        # Check the diagram and its RDF without writing anything
        rdf-construct puml2rdf design.puml --validate

        # Merge with existing ontology
        rdf-construct puml2rdf design.puml --merge existing.ttl

        # Use configuration file
        rdf-construct puml2rdf design.puml -C import-config.yml

    \b
    Exit codes:
        0 - Success, or warnings without --strict
        1 - Warnings, with --strict (nothing written); or --merge
            replaced or refused a value the ontology held (written,
            unless --strict)
        2 - Refused or failed: not a whole diagram (no @startuml or
            @enduml), a parse or model error, a -C config with an
            unknown, removed or mistyped key or a mapping the diagram
            contradicts, an ontology to merge with that cannot be
            parsed, or RDF that cannot be written
    """
    # Normalise output format
    format_map = {
        "ttl": "turtle",
        "rdfxml": "xml",
        "json-ld": "json-ld",
        "jsonld": "json-ld",
        "ntriples": "nt",
    }
    rdf_format = format_map.get(output_format.lower(), output_format.lower())

    # Determine output path
    if output is None and not validate:
        ext_map = {"turtle": ".ttl", "xml": ".rdf", "json-ld": ".jsonld", "nt": ".nt"}
        ext = ext_map.get(rdf_format, ".ttl")
        output = source.with_suffix(ext)

    # -o may name the --merge ontology: updating it from the diagram is what --merge is for
    if output is not None:
        check_outputs([("-o", output)], [source, *([config] if config else [])])

    # Load configuration if provided
    namespace_mappings: list[NamespaceMapping] = []
    if config:
        try:
            import_config = load_import_config(config)
            conversion_config = import_config.to_conversion_config()
        except Exception as e:
            click.secho(f"Error loading config {config.name}: {e}", fg="red", err=True)
            sys.exit(2)
        namespace_mappings = import_config.namespace_mappings
        # What the config chose that is worth saying; never fatal
        if import_config.notes:
            click.secho("Config notes:", err=True)
            for config_note in import_config.notes:
                click.echo(f"  {config_note}", err=True)
    else:
        conversion_config = ConversionConfig()

    # Override config with CLI options
    if namespace:
        conversion_config.default_namespace = namespace
    if language:
        conversion_config.language = language
    if no_labels:
        conversion_config.generate_labels = False

    # Parse PlantUML file
    click.echo(f"Parsing {source.name}...")
    # The parser applies the config's namespace mappings, under the diagram's prefix checks
    parser = PlantUMLParser(namespace_mappings, conversion_config.default_namespace)

    try:
        parse_result = parser.parse_file(source)
    except Exception as e:
        click.secho(f"Error reading file: {e}", fg="red", err=True)
        sys.exit(2)

    # Report parse errors
    if parse_result.errors:
        click.secho("Parse errors:", fg="red", err=True)
        for error in parse_result.errors:
            where = source.name if error.line_number is None else f"Line {error.line_number}"
            click.echo(f"  {where}: {error.message}", err=True)
        sys.exit(2)

    # Report what the parser chose on the author's behalf; never fatal
    if parse_result.notes:
        click.secho("Parse notes:", err=True)
        for note in parse_result.notes:
            click.echo(f"  {note}", err=True)

    # Report what the parser read but did not convert; fatal under --strict
    if parse_result.warnings:
        click.secho("Parse warnings:", fg="yellow", err=True)
        # Lines not understood, and lines outside the diagram (#400), are summarised by number
        folded: dict[str, list[int]] = {"not-understood": [], "outside-diagram": []}
        # So are boxes drawn as properties or individuals, by kind, and lines naming one (#395)
        boxes: dict[str, list[int]] = {
            kind: []
            for kind in (
                "object property",
                "datatype property",
                "annotation property",
                "property",
                "individual",
                "relationship",
            )
        }
        for parse_warning in parse_result.warnings:
            if parse_warning.line_number is None:
                click.echo(f"  {parse_warning}", err=True)
            elif parse_warning.code in folded:
                folded[parse_warning.code].append(parse_warning.line_number)
            elif parse_warning.kind in boxes:
                boxes[parse_warning.kind].append(parse_warning.line_number)
            else:
                click.echo(f"  {parse_warning}", err=True)
        summaries = [
            (folded["not-understood"], "line", "lines", "not understood"),
            (folded["outside-diagram"], "line", "lines", "outside @startuml \u2026 @enduml"),
        ]
        summaries.extend(
            (numbers, f"{kind} box", f"{kind} boxes", "not converted, only classes are")
            for kind, numbers in boxes.items()
            if kind != "relationship"
        )
        summaries.append(
            (boxes["relationship"], "line", "lines", "naming a box that is not converted")
        )
        for numbers, one, many, why in summaries:
            if not numbers:
                continue
            shown = ", ".join(str(number) for number in numbers[:10])
            if len(numbers) > 10:
                shown += f", … {len(numbers) - 10} more"
            click.echo(
                f"  \u26a0 {len(numbers)} {many if len(numbers) != 1 else one} {why} "
                f"({shown}) \u2014 {'they are' if len(numbers) != 1 else 'it is'} not in the output.",
                err=True,
            )

    model = parse_result.model
    click.echo(
        f"  Found: {len(model.classes)} classes, " f"{len(model.relationships)} relationships"
    )

    # Validate model
    # The validator reads the converter's one datatype map, so they agree on every type (#155)
    model_validation = validate_puml(model, conversion_config.datatypes)

    if model_validation.has_errors:
        click.secho("Model validation errors:", fg="red", err=True)
        for issue in model_validation.errors():
            click.echo(f"  {issue}", err=True)
        sys.exit(2)

    if model_validation.has_warnings:
        click.secho("Model validation warnings:", fg="yellow", err=True)
        for issue in model_validation.warnings():
            click.echo(f"  {issue}", err=True)

    if strict and (parse_result.warnings or model_validation.has_warnings):
        click.secho("Aborting due to --strict mode", fg="red", err=True)
        sys.exit(1)

    # Convert to RDF; --validate goes this far too, and checks the RDF (#290)
    click.echo("Converting to RDF...")
    converter = PumlToRdfConverter(conversion_config)
    conversion_result = converter.convert(model)

    if conversion_result.warnings:
        click.secho("Conversion warnings:", fg="yellow", err=True)
        for warning in conversion_result.warnings:
            click.echo(f"  {warning}", err=True)

    graph = conversion_result.graph
    click.echo(f"  Generated: {len(graph)} triples")

    # Validate generated RDF
    rdf_validation = validate_rdf(graph)
    if rdf_validation.has_warnings:
        click.secho("RDF validation warnings:", fg="yellow", err=True)
        for issue in rdf_validation.warnings():
            click.echo(f"  {issue}", err=True)

    if strict and (conversion_result.warnings or rdf_validation.has_warnings):
        click.secho("Aborting due to --strict mode", fg="red", err=True)
        sys.exit(1)

    # If validate-only mode, serialise in memory and stop: no merge, nothing written
    if validate:
        try:
            graph.serialize(format=rdf_format)
        except Exception as e:
            click.secho(f"Validation failed: the RDF cannot be written: {e}", fg="red", err=True)
            sys.exit(2)
        warning_count = (
            len(parse_result.warnings)
            + model_validation.warning_count
            + len(conversion_result.warnings)
            + rdf_validation.warning_count
        )
        if warning_count:
            click.secho(
                f"Validation complete: {warning_count} warning{'s' if warning_count != 1 else ''}",
                fg="yellow",
            )
        else:
            click.secho("Validation complete: no issues found", fg="green")
        sys.exit(0)

    # Merge with existing if requested
    merge_conflicts = 0
    if merge:
        click.echo(f"Merging with {merge.name}...")
        # Read in its own format, binding only the prefixes it declares (#417, #354)
        existing = Graph(bind_namespaces="core")
        parse_into(existing, merge, infer_rdf_format(merge))
        try:
            merge_result = PumlOntologyMerger().merge_graphs(graph, existing)
        except Exception as e:
            click.secho(f"Error merging: {e}", fg="red", err=True)
            sys.exit(2)
        graph = merge_result.graph
        click.echo(
            f"  Added: {merge_result.added_count}, "
            f"Preserved: {merge_result.preserved_count}, "
            f"Replaced: {merge_result.updated_count}"
        )
        # Every value the diagram disagreed with, because the target may be the only copy
        merge_conflicts = len(merge_result.conflicts)
        if merge_conflicts:
            click.secho("Merge conflicts:", fg="yellow", err=True)
            for conflict in merge_result.conflicts:
                click.echo(f"  \u26a0 {conflict}", err=True)
            if strict:
                click.secho("Aborting due to --strict mode", fg="red", err=True)
                sys.exit(1)

    # Serialise output
    try:
        graph.serialize(str(output), format=rdf_format)
        click.secho(f"\u2713 Wrote {output}", fg="green")
        click.echo(
            f"  Classes: {len(set(conversion_result.class_uris.values()))}, "
            f"Properties: {len(conversion_result.property_uris)}"
        )
    except Exception as e:
        click.secho(f"Error writing output: {e}", fg="red", err=True)
        sys.exit(2)

    # Written, with findings: the diagram disagreed with the merged ontology (#286)
    if merge_conflicts:
        sys.exit(1)


@cli.command("cq-test")
@click.argument("ontology", type=click.Path(exists=True, path_type=Path))
@click.argument("test_file", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--data",
    "-d",
    multiple=True,
    type=click.Path(exists=True, path_type=Path),
    help="Additional data file(s) to load alongside the ontology",
)
@click.option(
    "--tag",
    "-t",
    multiple=True,
    help="Only run tests with these tags (can specify multiple)",
)
@click.option(
    "--exclude-tag",
    "-x",
    multiple=True,
    help="Exclude tests with these tags (can specify multiple)",
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["text", "json", "junit"], case_sensitive=False),
    default="text",
    help="Output format (default: text)",
)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Write output to file instead of stdout",
)
@click.option(
    "--verbose",
    "-v",
    is_flag=True,
    help="Show verbose output (query text, timing details)",
)
@click.option(
    "--fail-fast",
    is_flag=True,
    help="Stop after the first question that fails or errors; the rest are reported as not run",
)
def cq_test(
    ontology: Path,
    test_file: Path,
    data: tuple[Path, ...],
    tag: tuple[str, ...],
    exclude_tag: tuple[str, ...],
    output_format: str,
    output: Path | None,
    verbose: bool,
    fail_fast: bool,
):
    """Run competency question tests against an ontology.

    Validates whether an ontology can answer competency questions expressed
    as SPARQL queries with expected results.

    ONTOLOGY: RDF file containing the ontology to test
    TEST_FILE: YAML file containing competency question tests

    \b
    Examples:
        # Run all tests
        rdf-construct cq-test ontology.ttl cq-tests.yml

        # Run with additional sample data
        rdf-construct cq-test ontology.ttl cq-tests.yml --data sample-data.ttl

        # Run only tests tagged 'core'
        rdf-construct cq-test ontology.ttl cq-tests.yml --tag core

        # Generate JUnit XML for CI
        rdf-construct cq-test ontology.ttl cq-tests.yml --format junit -o results.xml

        # Verbose output with timing
        rdf-construct cq-test ontology.ttl cq-tests.yml --verbose

    \b
    Exit codes:
        0 - All tests passed
        1 - One or more tests failed
        2 - Error occurred (invalid file, parse error, no questions to run, etc.)
    """
    if output:
        check_outputs([("-o", output)], [ontology, test_file, *data])

    try:
        # Load ontology
        click.echo(f"Loading ontology: {ontology.name}...", err=True)
        graph = Graph()
        graph.parse(str(ontology), format=_infer_format(ontology))

        # Load additional data files
        if data:
            for data_file in data:
                click.echo(f"Loading data: {data_file.name}...", err=True)
                graph.parse(str(data_file), format=_infer_format(data_file))

        # Load test suite
        click.echo(f"Loading tests: {test_file.name}...", err=True)
        suite = load_test_suite(test_file)

        # The files the test file's data: names are known only now; nothing is written yet (#439)
        if output:
            check_outputs(
                [("-o", output)],
                suite.data_files,
                named_in={p: f"{test_file} loads through 'data:'" for p in suite.data_files},
            )

        # An empty selection is refused: a run that checked nothing didn't do it (#135)
        suite = _cq_selection(suite, test_file, tag, exclude_tag)

        # Run tests
        click.echo(f"Running {len(suite.questions)} test(s)...", err=True)
        click.echo("", err=True)

        runner = CQTestRunner(fail_fast=fail_fast, verbose=verbose)
        results = runner.run(graph, suite, ontology_file=ontology)

        # Format output
        formatted = format_results(results, format_name=output_format, verbose=verbose)

        # Write output
        if output:
            output.write_text(formatted)
            click.secho(f"\u2713 Results written to {output}", fg="green", err=True)
        else:
            click.echo(formatted)

        # Exit code based on results
        if results.has_errors:
            sys.exit(2)
        elif results.has_failures:
            sys.exit(1)
        else:
            sys.exit(0)

    except click.ClickException:
        # A Refusal is the command's own answer, not an unexpected error
        raise
    except FileNotFoundError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)
    except ValueError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)
    except Exception as e:
        click.secho(f"Error: {type(e).__name__}: {e}", fg="red", err=True)
        sys.exit(2)


def _cq_selection(
    suite: CQTestSuite,
    test_file: Path,
    tag: tuple[str, ...],
    exclude_tag: tuple[str, ...],
) -> CQTestSuite:
    """Apply ``--tag``/``--exclude-tag`` and refuse a selection with nothing to check (#135).

    Args:
        suite: The suite as loaded from ``test_file``
        test_file: The test file, for the message
        tag: Tags to include, from ``--tag``
        exclude_tag: Tags to exclude, from ``--exclude-tag``

    Returns:
        The selected suite, holding at least one question that is not ``skip: true``

    Raises:
        Refusal: When the file has no questions, the filters leave none, or every
            selected question has ``skip: true``. A filter refusal names the tags the
            suite defines.
    """
    name = test_file.name
    if not suite.questions:
        raise Refusal(f"no questions to run: 'questions:' in {name} is an empty list")

    selected = suite
    if tag or exclude_tag:
        selected = suite.filter_by_tags(set(tag) or None, set(exclude_tag) or None)

    if not selected.questions:
        defined = sorted({t for q in suite.questions for t in q.tags})
        unmatched = [t for t in tag if not any(t in q.tags for q in suite.questions)]
        matched = [t for t in tag if t not in unmatched]
        reasons = []
        if unmatched:
            named = ", ".join(f"--tag {t}" for t in unmatched)
            verb = "matches" if len(unmatched) == 1 else "match"
            reasons.append(f"{named} {verb} no question in {name}")
        if matched or not tag:
            # What a matching tag (or the whole file) selected, the exclusions removed
            excluded = " ".join(f"--exclude-tag {t}" for t in exclude_tag)
            if matched:
                requested = " ".join(f"--tag {t}" for t in matched)
                reasons.append(f"{excluded} removes every question {requested} selected")
            else:
                reasons.append(f"{excluded} removes every question in {name}")
        why = "; ".join(reasons)
        raise Refusal(f"no questions to run: {why}\nTags defined: {', '.join(defined) or '(none)'}")

    if all(q.skip for q in selected.questions):
        raise Refusal("no questions to run: every selected question has skip: true")

    return selected


def _infer_format(path: Path) -> str:
    """Infer RDF format from file extension.

    Note: This private helper is kept for backward compatibility with commands
    that pre-date the core.formats module. New commands should use
    ``rdf_construct.core.formats.infer_format`` directly.
    """
    suffix = path.suffix.lower()
    format_map = {
        ".ttl": "turtle",
        ".turtle": "turtle",
        ".rdf": "xml",
        ".xml": "xml",
        ".owl": "xml",
        ".nt": "nt",
        ".ntriples": "nt",
        ".n3": "n3",
        ".jsonld": "json-ld",
        ".json": "json-ld",
    }
    return format_map.get(suffix, "turtle")


def _union_inputs(files: Sequence[Path]) -> tuple[list[Path], list[str]]:
    """The files a ``stats`` union reads: each file once, however it is named (#140).

    Parsing one file twice into a graph doubles every blank-node structure in it, so a file
    named again, by another spelling or through a symbolic link, is read only the first time.

    Args:
        files: The files as given, in order.

    Returns:
        The files to read, in order, and a note for each one left out.
    """
    kept: list[Path] = []
    notes: list[str] = []
    for path in files:
        first = next((k for k in kept if is_same_file(path, k)), None)
        if first is None:
            kept.append(path)
        else:
            same = "is named twice" if str(path) == str(first) else f"is {first}"
            notes.append(f"Note: {path} {same}, read once")
    return kept, notes


@cli.command()
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Write output to file instead of stdout",
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["text", "json", "markdown", "md"], case_sensitive=False),
    default="text",
    help="Output format (default: text)",
)
@click.option(
    "--compare",
    is_flag=True,
    help="Compare two ontology files (requires exactly 2 files)",
)
@click.option(
    "--include",
    type=str,
    help="Include only these metric categories (comma-separated: basic,hierarchy,properties,documentation,complexity,connectivity)",
)
@click.option(
    "--exclude",
    type=str,
    help="Exclude these metric categories (comma-separated)",
)
def stats(
    files: tuple[Path, ...],
    output: Path | None,
    output_format: str,
    compare: bool,
    include: str | None,
    exclude: str | None,
):
    """Compute and display ontology statistics.

    Analyses one or more RDF ontology files and displays comprehensive metrics
    about structure, complexity, and documentation coverage. Several files are
    analysed as one: the figures are for their union (not an owl:imports
    closure), and a file named twice is read once. With --compare, two files
    are analysed separately and compared.

    \b
    Examples:
        # Basic statistics
        rdf-construct stats ontology.ttl

        # JSON output for programmatic use
        rdf-construct stats ontology.ttl --format json -o stats.json

        # Markdown for documentation
        rdf-construct stats ontology.ttl --format markdown >> README.md

        # Compare two versions
        rdf-construct stats v1.ttl v2.ttl --compare

        # Only show specific categories
        rdf-construct stats ontology.ttl --include basic,documentation

        # Exclude some categories
        rdf-construct stats ontology.ttl --exclude connectivity,complexity

    \b
    Metric Categories:
        basic         - Counts (triples, classes, properties, individuals)
        hierarchy     - Structure (depth, branching, orphans)
        properties    - Coverage (domain, range, functional, symmetric)
        documentation - Labels and comments
        complexity    - Multiple inheritance, OWL axioms
        connectivity  - Most connected class, isolated classes

    \b
    Exit codes:
        0 - Success
        2 - Input refused or run failed (invalid options, unreadable file, etc.)
    """
    if output:
        check_outputs([("-o", output)], files)

    try:
        # Validate file count for compare mode
        if compare:
            if len(files) != 2:
                click.secho(
                    "Error: --compare requires exactly 2 files",
                    fg="red",
                    err=True,
                )
                sys.exit(2)

        # Parse include/exclude categories
        include_set: set[str] | None = None
        exclude_set: set[str] | None = None

        if include:
            include_set = {cat.strip().lower() for cat in include.split(",")}
        if exclude:
            exclude_set = {cat.strip().lower() for cat in exclude.split(",")}

        def _load(filepath: Path) -> Graph:
            click.echo(f"Loading {filepath}...", err=True)
            graph = Graph()
            try:
                graph.parse(str(filepath), format="turtle")
            except Exception as e:
                raise ValueError(f"Failed to parse {filepath}: {e}") from e
            click.echo(f"  Loaded {len(graph)} triples", err=True)
            return graph

        # Load graphs: one per file to compare, else one graph holding the union (#140)
        graphs: list[tuple[Graph, Path]] = []
        if compare:
            for filepath in files:
                graphs.append((_load(filepath), filepath))
        else:
            sources, notes = _union_inputs(files)
            for note in notes:
                click.echo(note, err=True)
            # The first file's graph is the union, so one file is read exactly as before
            union = _load(sources[0])
            defaults = set(Graph().namespaces())
            for filepath in sources[1:]:
                part = _load(filepath)
                union += part
                # Each prefix the file declares; the first file's binding wins, a namespace
                # keeps the prefix it was first given, and rdflib numbers a clash (ex1:)
                for prefix, namespace in part.namespaces():
                    if (prefix, namespace) not in defaults:
                        union.bind(prefix, namespace, override=False)
            if len(sources) > 1:
                click.echo(f"Union of {len(sources)} files: {len(union)} triples", err=True)

        if compare:
            # Comparison mode
            old_graph, old_path = graphs[0]
            new_graph, new_path = graphs[1]

            click.echo("Collecting statistics...", err=True)
            old_stats = collect_stats(
                old_graph,
                sources=[old_path],
                include=include_set,
                exclude=exclude_set,
            )
            new_stats = collect_stats(
                new_graph,
                sources=[new_path],
                include=include_set,
                exclude=exclude_set,
            )

            click.echo("Comparing versions...", err=True)
            comparison = compare_stats(old_stats, new_stats)

            # Format output
            formatted = format_comparison(
                comparison,
                format_name=output_format,
                graph=new_graph,
            )
        else:
            # One file, or the union of several (#140)
            graph = union

            click.echo("Collecting statistics...", err=True)
            ontology_stats = collect_stats(
                graph,
                sources=sources,
                include=include_set,
                exclude=exclude_set,
            )

            # Format output
            formatted = format_stats(
                ontology_stats,
                format_name=output_format,
                graph=graph,
            )

        # Write output
        if output:
            output.write_text(formatted)
            click.secho(f"\u2713 Wrote stats to {output}", fg="green", err=True)
        else:
            click.echo(formatted)

        sys.exit(0)

    except ValueError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)
    except FileNotFoundError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)


@cli.command()
@click.argument("file", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Write output to file instead of stdout",
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["text", "json", "markdown", "md"], case_sensitive=False),
    default="text",
    help="Output format (default: text)",
)
@click.option(
    "--brief",
    is_flag=True,
    help="Show brief summary only (metadata, metrics, profile)",
)
@click.option(
    "--no-resolve",
    is_flag=True,
    help="Skip import resolution checks",
)
@click.option(
    "--reasoning",
    is_flag=True,
    help="Deprecated: never ran a reasoner; removed in rdf-construct 0.8.0",
)
@click.option(
    "--no-colour",
    "--no-color",
    is_flag=True,
    help="Disable coloured output (text format only)",
)
def describe(
    file: Path,
    output: Path | None,
    output_format: str,
    brief: bool,
    no_resolve: bool,
    reasoning: bool,
    no_colour: bool,
):
    """Describe an ontology: profile, metrics, imports, and structure.

    Provides a comprehensive analysis of an RDF ontology file, including:
    - Profile detection (RDF, RDFS, OWL DL, OWL Full)
    - Basic metrics (classes, properties, individuals)
    - Import analysis with optional resolvability checking
    - Namespace categorisation
    - Class hierarchy analysis
    - Documentation coverage

    FILE: RDF ontology file to describe (.ttl, .rdf, .owl, etc.)

    \b
    Examples:
        # Basic description
        rdf-construct describe ontology.ttl

        # Brief summary only
        rdf-construct describe ontology.ttl --brief

        # JSON output for programmatic use
        rdf-construct describe ontology.ttl --format json -o description.json

        # Markdown for documentation
        rdf-construct describe ontology.ttl --format markdown -o DESCRIPTION.md

        # Skip slow import resolution
        rdf-construct describe ontology.ttl --no-resolve

    \b
    Exit codes:
        0 - Success
        1 - Success with warnings (unresolvable imports, etc.)
        2 - Error (file not found, parse error)
    """
    from rdf_construct.describe import describe_file, format_description

    # Deprecated (#220): the flag never ran a reasoner. Said once, before anything can refuse,
    # because it is about the invocation; it never changes the exit code. Removed by #299.
    if reasoning:
        keeps_key = output_format.lower() == "json" and not brief
        tail = "its JSON 'reasoning' key is kept until then" if keeps_key else "it does nothing"
        message = (
            "⚠ --reasoning is deprecated and will be removed in rdf-construct 0.8.0: "
            f"it never ran a reasoner, and {tail}"
        )
        click.echo(message if no_colour else click.style(message, fg="yellow"), err=True)

    if output:
        check_outputs([("-o", output)], [file])

    try:
        click.echo(f"Analysing {file}...", err=True)

        # Perform analysis. The line above already told the user; the library's own
        # DeprecationWarning for include_reasoning is for library callers only.
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message="include_reasoning is deprecated",
                category=DeprecationWarning,
            )
            description = describe_file(
                file,
                brief=brief,
                resolve_imports=not no_resolve,
                include_reasoning=reasoning,
            )

        # Format output
        use_colour = not no_colour and output_format == "text" and output is None
        formatted = format_description(
            description,
            format_name=output_format,
            use_colour=use_colour,
        )

        # Write output
        if output:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(formatted)
            click.secho(f"\u2713 Wrote description to {output}", fg="green", err=True)
        else:
            click.echo(formatted)

        # Exit code based on warnings
        if description.imports and description.imports.unresolvable_count > 0:
            sys.exit(1)
        else:
            sys.exit(0)

    except FileNotFoundError as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)
    except ValueError as e:
        click.secho(f"Error parsing RDF: {e}", fg="red", err=True)
        sys.exit(2)
    except Exception as e:
        click.secho(f"Error: {e}", fg="red", err=True)
        sys.exit(2)


def _report_merge_identity(
    identity: MergeIdentity, config_file: Path | None, use_colour: bool
) -> None:
    """Say what the merge did to ontology headers (#171): the summary, notes and warning.

    Args:
        identity: What the merge did.
        config_file: The config the run used, if any, to point at ``namespaces.base``.
        use_colour: Whether to colour the warning.
    """
    from rdf_construct.merge.identity import describe as describe_header

    if identity.kept:
        kept = f"<{identity.ontology}>" if identity.ontology is not None else "a blank-node header"
        click.echo(f"Ontology: {kept} (kept: every source declares this one)")
    elif identity.ontology is not None:
        given_as = "--ontology-iri" if flag_given("ontology_iri") else "namespaces.base"
        click.echo(f"Ontology: <{identity.ontology}> (from: {given_as})")
    elif identity.declined is not None:
        click.echo(f"Ontology: none (<{identity.declined}> not written: nothing to say about it)")
    elif identity.demoted:
        click.echo("Ontology: none")
    for header, name in identity.demoted:
        click.echo(f"  Demoted: {describe_header(header, name)}")
    for name, targets in identity.stamped:
        click.echo(f"  Derived from: {', '.join(f'<{t}>' for t in targets)} ({name})")
    for reason in identity.unstamped:
        click.echo(f"  Not recorded as derived from: {reason}")
    if identity.moved_imports:
        click.echo(f"  Imports kept on the merged header: {len(identity.moved_imports)}")
    if identity.self_imports:
        click.echo(
            f"  Imports dropped, as the merge contains them: "
            f"{', '.join(f'<{t}>' for t in identity.self_imports)}"
        )
    for note in identity.notes:
        click.echo(note, err=True)
    colour = "yellow" if use_colour else None
    if identity.declined is not None:
        click.secho(
            f"\u26a0 No ontology header written: <{identity.declined}> would say nothing but its "
            "type and imports, as no source header can be recorded as derived from.",
            fg=colour,
            err=True,
        )
        _report_dropped_imports(identity.dropped_imports, colour)
        click.secho("  To keep it, give a source a named ontology header.", fg=colour, err=True)
        return
    if not identity.unnamed:
        return
    click.secho(
        f"\u26a0 No ontology header written: {len(identity.demoted)} source header(s) demoted, "
        "and nothing names the merged ontology.",
        fg=colour,
        err=True,
    )
    _report_dropped_imports(identity.dropped_imports, colour)
    click.secho(
        "  To name it, run this again with IRI replaced by the merged ontology's IRI:",
        fg=colour,
        err=True,
    )
    click.echo(f"    {rerun_command('--ontology-iri', 'IRI')}", err=True)
    if config_file is not None:
        click.secho(f"  or set namespaces.base: IRI in {config_file}", fg=colour, err=True)


def _report_dropped_imports(dropped: list[URIRef], colour: str | None) -> None:
    """List the imports a merge could not carry onto a header, five at most.

    Args:
        dropped: The imports not written.
        colour: The warning's colour, or ``None``.
    """
    if not dropped:
        return
    shown = dropped[:5]
    more = len(dropped) - len(shown)
    listed = ", ".join(f"<{t}>" for t in shown) + (f" and {more} more" if more else "")
    click.secho(f"  Their imports are not written: {listed}", fg=colour, err=True)


def _replace_config_sources(config: MergeConfig, sources: Sequence[Path]) -> None:
    """Replace a merge config's sources with the ones given on the command line (#496).

    A config source carries a priority and a ``namespace_remap`` as well as a path. The
    priorities are replaced, and a note on stderr says so. A remap rewrites IRIs, so losing one
    in silence would change the merged graph without a word: a run that would drop one is
    refused instead.

    Args:
        config: The loaded merge config, changed in place.
        sources: The source arguments, in command-line order.

    Raises:
        Refusal: A config source that would be replaced has a ``namespace_remap``.
    """
    remapped = [src.path for src in config.sources if src.namespace_remap]
    if remapped:
        raise Refusal(
            "Sources given on the command line replace the config's sources:, and "
            + ", ".join(str(path) for path in remapped)
            + " there "
            + ("has a namespace_remap" if len(remapped) == 1 else "have namespace_remaps")
            + " that would be dropped. List the sources in the config, or give none on the "
            "command line."
        )
    if config.sources:
        click.echo(
            f"Note: {len(sources)} source(s) from the command line replace the config's "
            f"{len(config.sources)}; their priorities come from -p, or their order.",
            err=True,
        )
    config.sources = [SourceConfig(path=path, priority=i) for i, path in enumerate(sources, 1)]


def _apply_priorities(sources: Sequence[SourceConfig], priority: Sequence[int]) -> None:
    """Give the sources the ``-p`` values in order; a source without one keeps its own.

    A source's own priority is its config ``priority:``, or its position on the command line.
    A value with no source to apply to was dropped in silence; it is refused.

    Args:
        sources: The sources the run merges, changed in place.
        priority: The ``-p`` values, in the order given.

    Raises:
        Refusal: More values than sources.
    """
    if len(priority) > len(sources):
        raise Refusal(
            f"-p gives {len(priority)} priorities for {len(sources)} source(s). "
            "Give at most one per source, in the order of the sources."
        )
    for src, value in zip(sources, priority):
        src.priority = value


def _load_merge_data(
    paths: Sequence[Path],
) -> tuple[list[tuple[Path, Graph]], list[tuple[Path, dict[str, str]]]]:
    """Read every data file a merge migrates, before anything is written (#437).

    Args:
        paths: The data files, from ``--migrate-data`` or the config's ``migrate_data``.

    Returns:
        Each path with its parsed graph, in order; and each path with every prefix it declares,
        which its graph may not keep (#492).

    Raises:
        Refusal: A file is missing or cannot be parsed.
    """
    graphs: list[tuple[Path, Graph]] = []
    declared: list[tuple[Path, dict[str, str]]] = []
    for path in paths:
        # A config's paths are not checked by Click, as --migrate-data's are
        if not path.exists():
            raise Refusal(f"Data file not found: {path}")
        # "core", so the data's own org: is not pushed aside to org1: (#358)
        graph = Graph(bind_namespaces="core")
        try:
            declared.append((path, parse_declaring(graph, path)))
        except Exception as e:
            raise Refusal(f"Could not parse data file {path}: {e}") from e
        graphs.append((path, graph))
    return graphs, declared


def _echo_merge_dry_run(config: MergeConfig, report: Path | None, result: MergeResult) -> None:
    """Say what a merge would have written, after a dry run that wrote nothing (#436).

    Args:
        config: The run's config, after every option is applied.
        report: The ``--report`` path, if one was given.
        result: The merge's result.
    """
    click.echo()
    if result.merged_graph and config.output:
        click.echo(f"Dry run: would write -o {config.output.path}")
    if report and result.conflicts:
        click.echo(f"Dry run: would write --report {report} ({len(result.conflicts)} conflict(s))")
    migration = config.migrate_data
    if migration and migration.data_sources and migration.output_path:
        click.echo(f"Dry run: would write --data-output {migration.output_path}")
    click.echo("Dry run: nothing was written.")


@cli.command()
@click.argument("sources", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Output file for merged ontology",
)
@click.option(
    "--config",
    "-c",
    "config_file",
    type=click.Path(exists=True, path_type=Path),
    help="YAML configuration file; options given override it, and SOURCES replace its sources:",
)
@click.option(
    "--priority",
    "-p",
    multiple=True,
    type=int,
    help="Priority for each source, in order (higher wins); more values than sources is refused",
)
@click.option(
    "--strategy",
    type=click.Choice(["priority", "first", "last", "mark_all"], case_sensitive=False),
    default="priority",
    help="Conflict resolution strategy (default: priority)",
)
@click.option(
    "--report",
    "-r",
    type=click.Path(path_type=Path),
    help="Write conflict report to file",
)
@click.option(
    "--report-format",
    type=click.Choice(["text", "markdown", "md"], case_sensitive=False),
    default="markdown",
    help="Format for conflict report (default: markdown)",
)
@click.option(
    "--imports",
    type=click.Choice(["preserve", "remove", "merge"], case_sensitive=False),
    default="preserve",
    help="How to handle owl:imports (default: preserve)",
)
@click.option(
    "--migrate-data",
    multiple=True,
    type=click.Path(exists=True, path_type=Path),
    help="Data file(s) to migrate",
)
@click.option(
    "--migration-rules",
    type=click.Path(exists=True, path_type=Path),
    help="YAML file with migration rules; not read yet (#172): use the config's migrate_data rules",
)
@click.option(
    "--data-output",
    type=click.Path(path_type=Path),
    help="Output path for migrated data",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Write nothing; list the files that would be written",
)
@click.option(
    "--no-colour",
    is_flag=True,
    help="Disable coloured output",
)
@click.option(
    "--ontology-iri",
    help=(
        "IRI of the merged ontology: its one owl:Ontology header (overrides the config's "
        "namespaces.base). Without one, a merge of headed sources writes no header"
    ),
)
@click.option(
    "--init",
    "init_config",
    is_flag=True,
    help="Generate a default merge configuration file",
)
def merge(
    sources: tuple[Path, ...],
    output: Path,
    config_file: Path | None,
    priority: tuple[int, ...],
    strategy: str,
    report: Path | None,
    report_format: str,
    imports: str,
    migrate_data: tuple[Path, ...],
    migration_rules: Path | None,
    data_output: Path | None,
    dry_run: bool,
    no_colour: bool,
    ontology_iri: str | None,
    init_config: bool,
):
    """Merge multiple RDF ontology files.

    Combines SOURCES into a single output ontology, detecting and handling
    conflicts between definitions.

    \b
    SOURCES: One or more RDF files to merge (.ttl, .rdf, .owl)

    \b
    Exit codes:
      0 - Merged; every conflict was resolved by --strategy, or there were none
      1 - Merged, with conflicts marked in the output for review: always for
          rdfs:domain, rdfs:range and functional properties; for labels under
          mark_all, or when the highest-priority sources are tied; or a data
          migration rule matched nothing, or left a match unchanged
      2 - Input refused or run failed (invalid options or config, parse error,
          a data file or migration rule that cannot be read, etc.)

    \b
    With --config, an option given on the command line overrides the file,
    and SOURCES replace its sources:.

    \b
    The output has at most one owl:Ontology header (#171). --ontology-iri,
    or namespaces.base in a config, names it, and each source is recorded
    with prov:wasDerivedFrom. Without either, sources that share one header
    keep it; otherwise the output has no header and the run warns, showing
    the command that names it. Unless kept, each source header is demoted: it
    loses owl:Ontology, owl:versionIRI, owl:imports, owl:priorVersion,
    owl:backwardCompatibleWith and owl:incompatibleWith, and keeps the rest.

    \b
    Examples:
      # Basic merge of two files
      rdf-construct merge core.ttl ext.ttl -o merged.ttl

      # Name the merged ontology
      rdf-construct merge core.ttl ext.ttl -o merged.ttl \\
          --ontology-iri http://example.org/merged

      # With priorities (higher wins conflicts)
      rdf-construct merge core.ttl ext.ttl -o merged.ttl -p 1 -p 2

      # Generate conflict report
      rdf-construct merge core.ttl ext.ttl -o merged.ttl --report conflicts.md

      # Mark all conflicts for manual review
      rdf-construct merge core.ttl ext.ttl -o merged.ttl --strategy mark_all

      # With data migration
      rdf-construct merge core.ttl ext.ttl -o merged.ttl \\
          --migrate-data split_instances.ttl --data-output migrated.ttl

      # Use configuration file
      rdf-construct merge --config merge.yml -o merged.ttl

      # Generate default config file
      rdf-construct merge --init
    """
    # Handle --init flag
    if init_config:
        config_path = Path("merge.yml")
        if config_path.exists():
            raise Refusal(f"Config file already exists: {config_path}")

        config_content = create_default_config()
        config_path.write_text(config_content)
        click.secho(f"Created {config_path}", fg="green")
        click.echo("Edit this file to configure your merge, then run:")
        click.echo(f"  rdf-construct merge --config {config_path} -o merged.ttl")
        return

    # Validate we have sources
    if not sources and not config_file:
        raise Refusal(
            "No source files specified. "
            "Provide source files or use --config with a configuration file."
        )

    # Build configuration
    if config_file:
        try:
            config = load_merge_config(config_file)
            click.echo(f"Using config: {config_file}")

            # Override output if provided on CLI
            if output:
                config.output = OutputConfig(path=output)
        except (FileNotFoundError, ValueError, yaml.YAMLError) as e:
            raise Refusal(f"Could not load config {config_file}: {e}") from e

        # An option given on the command line overrides the config, and the config overrides
        # the option's default (#160, #351). Source arguments replace the config's sources:,
        # as they replace refactor's source_files: (#496).
        if sources:
            _replace_config_sources(config, sources)
        if flag_given("strategy"):
            config.conflicts.strategy = ConflictStrategy[strategy.upper()]
        if flag_given("imports"):
            config.imports = ImportsStrategy[imports.upper()]
        if flag_given("migrate_data"):
            if config.migrate_data is None:
                config.migrate_data = DataMigrationConfig()
            config.migrate_data.data_sources = list(migrate_data)
        if flag_given("data_output") and config.migrate_data is not None:
            config.migrate_data.output_path = data_output
        if flag_given("ontology_iri"):
            config.namespaces.base = ontology_iri
        _apply_priorities(config.sources, priority)
    else:
        # Build config from CLI arguments: each source's priority is its position, unless -p
        # gives one
        source_configs = [SourceConfig(path=p, priority=i) for i, p in enumerate(sources, 1)]
        _apply_priorities(source_configs, priority)

        conflict_strategy = ConflictStrategy[strategy.upper()]
        imports_strategy = ImportsStrategy[imports.upper()]

        # Data migration config
        data_migration = None
        if migrate_data:
            data_migration = DataMigrationConfig(
                data_sources=list(migrate_data),
                output_path=data_output,
            )

        config = MergeConfig(
            sources=source_configs,
            output=OutputConfig(path=output),
            namespaces=NamespaceConfig(base=ontology_iri),
            conflicts=ConflictConfig(
                strategy=conflict_strategy,
                report_path=report,
            ),
            imports=imports_strategy,
            migrate_data=data_migration,
            dry_run=dry_run,
        )

    # The merged ontology's IRI must be one, before anything is read or written (#171)
    if config.namespaces.base is not None:
        from rdf_construct.merge.identity import check_ontology_iri

        given_as = "--ontology-iri" if flag_given("ontology_iri") else "namespaces.base"
        try:
            check_ontology_iri(config.namespaces.base)
        except ValueError as e:
            raise Refusal(f"{given_as} is not an ontology IRI: {e}") from e

    # A data migration needs data and somewhere to write it, or it does nothing (#497)
    migration = config.migrate_data
    if migration and migration.data_sources:
        if migration.output_path is None:
            raise Refusal(
                "Data migration requires --data-output or migrate_data.output in the config."
            )
    elif data_output is not None or (migration and migration.output_path is not None):
        raise Refusal(
            "A data output requires --migrate-data or migrate_data.sources in the config."
        )

    # Every output is known now, before anything is read or written (#412)
    planned: list[tuple[str, Path]] = []
    if config.output:
        planned.append(("-o", config.output.path))
    if report:
        planned.append(("--report", report))
    if migration and migration.data_sources and migration.output_path:
        planned.append(("--data-output", migration.output_path))
    read = [
        *(src.path for src in config.sources),
        *(migration.data_sources if migration else []),
        *([config_file] if config_file else []),
        *([migration_rules] if migration_rules else []),
    ]
    check_outputs(planned, read)

    # Read every data file before writing anything, so that one that is missing or cannot be
    # parsed refuses the run instead of failing after the ontology is written (#437)
    data_graphs, declared = _load_merge_data(migration.data_sources if migration else [])

    # A rule's CURIE means one IRI across every data file's declarations and the config's
    # preferred_prefixes, and a rule that cannot be read refuses the run before anything is
    # written (#492)
    rule_prefixes: list[tuple[Path, dict[str, str]]] = []
    if config_file and config.namespaces.preferred_prefixes:
        rule_prefixes.append((config_file, dict(config.namespaces.preferred_prefixes)))
    rule_prefixes.extend(declared)
    if migration and migration.rules and data_graphs:
        try:
            resolve_rules(
                migration.rules,
                [*rule_prefixes, *((path, extract_prefix_map(g)) for path, g in data_graphs)],
            )
        except RuleError as e:
            raise Refusal(f"Cannot read {e}") from e

    # Execute merge
    click.echo("Merging ontologies...")
    _note_nested_rules(*(src.namespace_remap for src in config.sources))

    merger = OntologyMerger(config)
    result = merger.merge()

    if not result.success:
        click.secho(f"\u2717 Merge failed: {result.error}", fg="red", err=True)
        raise SystemExit(2)

    # Display results
    use_colour = not no_colour
    text_formatter = get_formatter("text", use_colour=use_colour)
    click.echo(text_formatter.format_merge_result(result, result.merged_graph))
    for note in result.prefix_notes:
        click.echo(note, err=True)
    if result.identity is not None:
        _report_merge_identity(result.identity, config_file, use_colour)

    # Write output (unless dry run)
    if not dry_run and result.merged_graph and config.output:
        merger.write_output(result, config.output.path)
        click.echo()
        click.secho(f"\u2713 Wrote {config.output.path}", fg="green")

    # Generate conflict report if requested; a dry run writes nothing (#436)
    if report and result.conflicts and not dry_run:
        report_formatter = get_formatter(report_format)
        report_content = report_formatter.format_conflict_report(
            result.conflicts, result.merged_graph
        )
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(report_content)
        click.echo(f"  Conflict report: {report}")

    # Handle data migration
    rule_findings = False
    if config.migrate_data and config.migrate_data.data_sources:
        click.echo()
        click.echo("Migrating data...")

        # Build URI map from any namespace remappings
        from rdf_construct.merge import DataMigrator

        migrator = DataMigrator()
        uri_map: dict[URIRef, URIRef] = {}

        # Collect namespace remaps from all sources
        for src in config.sources:
            if src.namespace_remap:
                for old_ns, new_ns in src.namespace_remap.items():
                    # We'd need to scan data files to build complete map
                    # For now, this is a placeholder
                    pass

        # Apply migration
        migration_result = migrate_data_graphs(
            data_graphs,
            uri_map=uri_map if uri_map else None,
            rules=config.migrate_data.rules if config.migrate_data.rules else None,
            output_path=config.migrate_data.output_path if not dry_run else None,
            prefixes=rule_prefixes,
        )

        if migration_result.success:
            click.echo(text_formatter.format_migration_result(migration_result))
            for note in migration_result.prefix_notes:
                click.echo(note, err=True)
            # A rule that did nothing, or left a match alone, is a finding: exit 1 (#492)
            for name in migration_result.unmatched_rules:
                click.secho(
                    f"\u26a0 Matched nothing in any data file: {name}",
                    fg="yellow",
                    err=True,
                )
                rule_findings = True
            for name, kept in migration_result.stats.rules_kept.items():
                click.secho(
                    f"\u26a0 Left {kept} match(es) unchanged, as a construct built no value: "
                    f"{name}",
                    fg="yellow",
                    err=True,
                )
                rule_findings = True
            if config.migrate_data.output_path and not dry_run:
                click.secho(
                    f"\u2713 Wrote migrated data to {config.migrate_data.output_path}",
                    fg="green",
                )
        else:
            # A migration that did not happen is a 2, never the merge's 0 or 1 (#286, #437)
            click.secho(
                f"\u2717 Data migration failed: {migration_result.error}",
                fg="red",
                err=True,
            )
            raise SystemExit(2)

    if dry_run:
        _echo_merge_dry_run(config, report, result)

    # Exit code based on unresolved conflicts
    if result.unresolved_conflicts:
        click.echo()
        click.secho(
            f"\u26a0 {len(result.unresolved_conflicts)} unresolved conflict(s) " "marked in output",
            fg="yellow",
        )
        raise SystemExit(1)
    elif rule_findings:
        raise SystemExit(1)
    else:
        raise SystemExit(0)


@cli.command()
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--output",
    "-o",
    "output_dir",
    type=click.Path(path_type=Path),
    default=Path("modules"),
    help="Output directory for split modules (default: modules/)",
)
@click.option(
    "--overwrite",
    is_flag=True,
    help=(
        "Write into the default output directory even if it holds files "
        "this command did not write"
    ),
)
@click.option(
    "--config",
    "-c",
    "config_file",
    type=click.Path(exists=True, path_type=Path),
    help="YAML configuration file for split",
)
@click.option(
    "--by-namespace",
    is_flag=True,
    help="Automatically split by namespace (auto-detect modules)",
)
@click.option(
    "--migrate-data",
    multiple=True,
    type=click.Path(exists=True, path_type=Path),
    help="Data file(s) to split by instance type",
)
@click.option(
    "--data-output",
    type=click.Path(path_type=Path),
    help=(
        "Output directory for split data files "
        "(default: the config's split_data output_dir, else the output directory)"
    ),
)
@click.option(
    "--unmatched",
    type=click.Choice(["common", "error"], case_sensitive=False),
    default="common",
    help="Strategy for unmatched subjects: collect them in one module, or fail (default: common)",
)
@click.option(
    "--common-name",
    default="unmatched",
    help="Name for the module that collects unmatched subjects (default: unmatched)",
)
@click.option(
    "--no-manifest",
    is_flag=True,
    help="Don't generate manifest.yml",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Show what would happen without writing files",
)
@click.option(
    "--no-colour",
    is_flag=True,
    help="Disable coloured output",
)
@click.option(
    "--init",
    "init_config",
    is_flag=True,
    help="Generate a default split configuration file",
)
def split(
    source: Path,
    output_dir: Path,
    overwrite: bool,
    config_file: Path | None,
    by_namespace: bool,
    migrate_data: tuple[Path, ...],
    data_output: Path | None,
    unmatched: str,
    common_name: str,
    no_manifest: bool,
    dry_run: bool,
    no_colour: bool,
    init_config: bool,
):
    """Split a monolithic ontology into multiple modules.

    SOURCE: RDF ontology file to split (.ttl, .rdf, .owl)

    \b
    Exit codes:
      0 - Split successful
      1 - Split successful, with unmatched subjects in their own module or a module
          left without an ontology header
      2 - Input refused or run failed (invalid options or config, parse error,
          --unmatched error with unmatched subjects, etc.)

    \b
    Examples:
      # Split by namespace (auto-detect modules)
      rdf-construct split large.ttl -o modules/ --by-namespace

      # Split using configuration file
      rdf-construct split large.ttl -o modules/ -c split.yml

      # With data migration
      rdf-construct split large.ttl -o modules/ -c split.yml \\
          --migrate-data split_instances.ttl --data-output data/

      # Dry run - show what would be created
      rdf-construct split large.ttl -o modules/ --by-namespace --dry-run

      # Generate default config file
      rdf-construct split --init
    """
    # Handle --init flag
    if init_config:
        config_path = Path("split.yml")
        if config_path.exists():
            raise Refusal(f"Config file already exists: {config_path}")

        config_content = create_default_split_config()
        config_path.write_text(config_content)
        click.secho(f"Created {config_path}", fg="green")
        click.echo("Edit this file to configure your split, then run:")
        click.echo(f"  rdf-construct split your-ontology.ttl -c {config_path}")
        return

    # Validate we have a source
    if not source:
        raise Refusal("SOURCE is required.")

    # Handle --by-namespace mode
    if by_namespace:
        check_default_output_dir(output_dir, "output_dir", "split", overwrite=overwrite)
        click.echo(f"Splitting {source.name} by namespace...")

        try:
            result = split_by_namespace(
                source,
                output_dir,
                dry_run=dry_run,
                unmatched=UnmatchedStrategy(
                    strategy=unmatched,
                    common_module=common_name,
                    common_output=f"{common_name}.ttl",
                ),
            )
        except SplitOutputError as e:
            raise Refusal(str(e)) from e

        if not result.success:
            click.secho(f"\u2717 Split failed: {result.error}", fg="red", err=True)
            raise SystemExit(2)

        _display_split_result(result, output_dir, dry_run, not no_colour)
        raise SystemExit(1 if result.unmatched_entities or result.warnings else 0)

    # Build configuration from file or CLI
    if config_file:
        try:
            config = SplitConfig.from_yaml(config_file)
            # The command line overrides the config, and the config overrides a default (#291)
            config.source = source
            if flag_given("output_dir") or not config.output_dir_named:
                config.output_dir = output_dir
            if dry_run:
                config.dry_run = True
            if no_manifest:
                config.generate_manifest = False
            click.echo(f"Using config: {config_file}")
        except (FileNotFoundError, ValueError, yaml.YAMLError) as e:
            raise Refusal(f"Could not load config {config_file}: {e}") from e
    else:
        # Need either --by-namespace or --config
        if not by_namespace:
            raise Refusal(
                "Specify either --by-namespace or --config. "
                "Use --by-namespace for auto-detection or -c for a config file; "
                "run 'rdf-construct split --init' to generate a config template."
            )

        # Build minimal config
        config = SplitConfig(
            source=source,
            output_dir=output_dir,
            modules=[],
            unmatched=UnmatchedStrategy(
                strategy=unmatched,
                common_module=common_name,
                common_output=f"{common_name}.ttl",
            ),
            generate_manifest=not no_manifest,
            dry_run=dry_run,
        )

    # Add data migration config if specified: --data-output, else the config's data directory,
    # else the output directory actually used; the config's prefix still applies (#413)
    if migrate_data:
        configured = config.split_data
        config.split_data = SplitDataConfig(
            sources=list(migrate_data),
            output_dir=data_output or (configured.output_dir if configured else None),
            prefix=configured.prefix if configured else "data_",
        )

    # Override the config's unmatched strategy only with what was given (#291)
    if flag_given("unmatched"):
        config.unmatched.strategy = unmatched
    if flag_given("common_name"):
        config.unmatched.common_module = common_name
        config.unmatched.common_output = f"{common_name}.ttl"

    # A directory the config names is one the user named (#261, #291)
    check_default_output_dir(
        config.output_dir,
        "output_dir",
        "split",
        overwrite=overwrite,
        named=config.output_dir_named and not flag_given("output_dir"),
    )

    # Every file the split could write, planned against its inputs before the parse (#413)
    try:
        check_split_outputs(config, [config_file] if config_file else [])
    except SplitOutputError as e:
        raise Refusal(str(e)) from e

    # Execute split
    click.echo(f"Splitting {source.name}...")

    splitter = OntologySplitter(config)
    result = splitter.split()

    if not result.success:
        click.secho(f"\u2717 Split failed: {result.error}", fg="red", err=True)
        raise SystemExit(2)

    # Write output (unless dry run)
    if not config.dry_run:
        splitter.write_modules(result)
        if config.generate_manifest:
            splitter.write_manifest(result)

    _display_split_result(result, config.output_dir, config.dry_run, not no_colour)

    # Exit code: unmatched subjects, or a module that could not be given its identity, are findings
    raise SystemExit(1 if result.unmatched_entities or result.warnings else 0)


def _display_split_result(
    result: "SplitResult",
    output_dir: Path,
    dry_run: bool,
    use_colour: bool,
) -> None:
    """Display split results to console.

    Args:
        result: SplitResult from split operation.
        output_dir: Output directory.
        dry_run: Whether this was a dry run.
        use_colour: Whether to use coloured output.
    """
    # Header
    if dry_run:
        click.echo("\n[DRY RUN] Would create:")
    else:
        click.echo("\nSplit complete:")

    # Module summary
    click.echo(f"\n  Modules: {result.total_modules}")
    click.echo(f"  Total triples: {result.total_triples}")

    # Module details, each with the ontology IRI it was given and the rung that gave it (#178)
    if result.module_stats:
        click.echo("\n  Module breakdown:")
        for stats in result.module_stats:
            deps_str = ""
            if stats.dependencies:
                deps_str = f" (deps: {', '.join(sorted(stats.dependencies))})"
            click.echo(
                f"    {stats.file}: {stats.classes} classes, "
                f"{stats.properties} properties, {stats.triples} triples{deps_str}"
            )
            iri = f"<{stats.ontology_iri}>" if stats.ontology_iri else "no ontology IRI"
            click.echo(f"      {iri} (from: {stats.rung})")

    # Unmatched subjects, counted by why no module took them (#176)
    if result.unmatched_entities:
        click.echo(f"\n  Unmatched subjects: {len(result.unmatched_entities)}")
        by_reason: dict[str, list[str]] = {}
        for label in sorted(result.unmatched_entities):
            by_reason.setdefault(result.unmatched_reasons.get(label, ""), []).append(label)
        for reason, labels in sorted(by_reason.items()):
            click.echo(f"    {len(labels)} {reason}")
            for label in labels[:3]:
                click.echo(f"      - {label}")
            if len(labels) > 3:
                click.echo(f"      ... and {len(labels) - 3} more")

    if result.shared_blank_nodes:
        click.echo(f"\n  Blank nodes copied into more than one module: {result.shared_blank_nodes}")

    for warning in result.warnings:
        if use_colour:
            click.secho(f"\n  \u26a0 {warning}", fg="yellow")
        else:
            click.echo(f"\n  \u26a0 {warning}")

    # Output location
    if not dry_run:
        click.echo()
        if use_colour:
            click.secho(f"\u2713 Wrote modules to {output_dir}/", fg="green")
        else:
            click.echo(f"\u2713 Wrote modules to {output_dir}/")


# Refactor command group
@cli.group()
def refactor():
    """Refactor ontologies: rename URIs and deprecate entities.

    \b
    Subcommands:
      rename     Rename URIs (single entity or bulk namespace)
      deprecate  Mark entities as deprecated

    \b
    Examples:
      # Fix a typo
      rdf-construct refactor rename ont.ttl --from ex:Buiding --to ex:Building -o fixed.ttl

      # Bulk namespace change
      rdf-construct refactor rename ont.ttl \\
          --from-namespace http://old/ --to-namespace http://new/ -o migrated.ttl

      # Deprecate entity with replacement
      rdf-construct refactor deprecate ont.ttl \\
          --entity ex:OldClass --replaced-by ex:NewClass \\
          --message "Use NewClass instead." -o updated.ttl
    """
    pass


def _note_nested_rules(*rule_sets: dict[str, str]) -> None:
    """Name each pair of namespace rules where one lies within the other (#424).

    The longer rule wins for the IRIs within it, whatever order the rules were given in. Pairs
    are found within each rule set and named once, however many sets repeat them.

    Args:
        rule_sets: Old namespace to new namespace, one mapping per set of rules.
    """
    pairs = {pair for rules in rule_sets for pair in nested_rules(rules)}
    for inner, outer in sorted(pairs):
        click.echo(
            f"Note: {inner} lies within {outer}; each IRI moves by the longest rule "
            "that contains it.",
            err=True,
        )


def _load_refactor_sources(paths: list[Path]) -> list[tuple[Path, Graph]]:
    """Parse each refactor source, keeping the prefixes the file declares.

    ``bind_namespaces="core"`` pre-binds only rdf, rdfs, owl, xsd and xml, so a source's own
    ``org:`` stays ``org:`` rather than yielding to rdflib's built-in table, both when a CURIE
    is resolved against it and when it is written back out (#182).

    Args:
        paths: Source files.

    Returns:
        Each path with its parsed graph.
    """
    graphs = []
    for source_path in paths:
        graph = Graph(bind_namespaces="core")
        try:
            graph.parse(source_path.as_posix())
        except Exception as e:
            click.secho(f"\u2717 Failed to parse {source_path}: {e}", fg="red", err=True)
            raise SystemExit(2)
        graphs.append((source_path, graph))
    return graphs


@dataclass
class _RefactorOutputs:
    """Where ``refactor rename`` or ``deprecate`` will write, worked out before writing (#411, #186).

    Attributes:
        ontology: Each source's output path, for the sources that have one.
        data: Each data file's output path, when the data is migrated.
    """

    ontology: dict[Path, Path] = field(default_factory=dict)
    data: dict[Path, Path] = field(default_factory=dict)

    def planned(self) -> list[PlannedOutput]:
        """Every output, ontology first, each with the input it is made from."""
        return [
            PlannedOutput(path=out, made_from=source)
            for source, out in [*self.ontology.items(), *self.data.items()]
        ]


def _apply_refactor_cli(
    config: RefactorConfig, sources: tuple[Path, ...], output: Path | None
) -> None:
    """Lay the command line's sources and ``-o`` over the configuration (#411, #186).

    The sources replace the config's ``source_files:`` first, so ``-o`` is read against the
    sources the run will actually process: a file for one, a directory for several. Either
    way ``-o`` replaces the config's ``output:`` and ``output_dir:``, so a config's single
    file cannot outrank it.

    Args:
        config: The configuration, loaded from a file or built from the command line.
        sources: The source arguments, if any.
        output: ``-o``, if given.
    """
    if sources:
        config.source_files = list(sources)
    if output:
        if len(config.source_files) > 1:
            config.output, config.output_dir = None, output
        else:
            config.output, config.output_dir = output, None


def _output_label(config: RefactorConfig, output: Path | None) -> str | None:
    """What named the ontology output: ``-o``, the config's ``output:`` or ``output_dir:``."""
    if output:
        return "-o"
    if config.output is not None:
        return "the config's output:"
    if config.output_dir is not None:
        return "the config's output_dir:"
    return None


def _refuse_one_output_for_many(config: RefactorConfig) -> None:
    """Refuse a config ``output:`` that names one file for several sources (#411, #186).

    Raises:
        Refusal: When each result would replace the last.
    """
    if config.output and len(config.source_files) > 1:
        raise Refusal(
            f"The config's output: names one file, {config.output}, but there are "
            f"{len(config.source_files)} sources, and each result would replace the last. "
            "Use output_dir: in the config, or -o with a directory."
        )


def _refuse_config_with_operation(section: str, flags: dict[str, str]) -> None:
    """Refuse ``-c`` together with an operation given on the command line (#352).

    A flag and the config each specify the operation, so neither can quietly win. Each flag is
    detected with ``flag_given``, so ``--message ""`` counts. Called before the config is read
    or any source parsed.

    Args:
        section: The config key the operation belongs in (``rename:``, ``deprecations:``).
        flags: Each operation option's parameter name, with its spelling on the command line.

    Raises:
        Refusal: When any of the flags was given.
    """
    given = [spelling for name, spelling in flags.items() if flag_given(name)]
    if given:
        raise Refusal(
            "Nothing was written:\n  -c/--config cannot be combined with "
            f"{', '.join(given)}. Put the operation in the config's {section} section, or run "
            "it as a separate command without -c."
        )


def _report_inert_renames(inert: list[InertRename]) -> None:
    """Name each rename that changed nothing, on stderr (#183)."""
    if not inert:
        return
    count = (
        "1 rename matched nothing" if len(inert) == 1 else f"{len(inert)} renames matched nothing"
    )
    click.secho(f"\u26a0 {count}:", fg="yellow", err=True)
    for rename in inert:
        click.secho(f"  {rename.describe()}", fg="yellow", err=True)


def _plan_rename_outputs(
    config: RefactorConfig,
    graphs: list[tuple[Path, Graph]],
    data_graphs: list[tuple[Path, Graph]],
    uri_map: dict[URIRef, URIRef],
    data_output: Path | None,
) -> _RefactorOutputs:
    """Work out every path ``refactor rename`` would write.

    The paths are the ones each write used to work out for itself: ``-o`` or the config's
    ``output:`` for one source, ``output_dir`` joined with the basename for several; for the
    data, ``--data-output`` for one file, joined with the basename for several, and
    ``migrated_<name>`` beside the data file without it. A data file is planned only when the
    rename maps something, because only then is it migrated.

    Args:
        config: The resolved refactor configuration.
        graphs: Each source with its graph.
        data_graphs: Each data file with its graph.
        uri_map: The rename map the data is migrated with.
        data_output: ``--data-output``, if given.

    Returns:
        The planned outputs.
    """
    outputs = _RefactorOutputs()
    for source_path, _ in graphs:
        out_path = config.output or (
            config.output_dir / source_path.name if config.output_dir else None
        )
        if out_path:
            outputs.ontology[source_path] = out_path
    if uri_map:
        for data_path, _ in data_graphs:
            if data_output and len(data_graphs) == 1:
                outputs.data[data_path] = data_output
            elif data_output:
                outputs.data[data_path] = data_output / data_path.name
            else:
                outputs.data[data_path] = data_path.parent / f"migrated_{data_path.name}"
    return outputs


def _plan_deprecate_outputs(
    config: RefactorConfig, graphs: list[tuple[Path, Graph]]
) -> _RefactorOutputs:
    """Work out every path ``refactor deprecate`` would write (#186).

    ``-o`` or the config's ``output:`` for one source, ``output_dir`` joined with the
    basename for several, and ``<stem>_deprecated`` beside each source without either.

    Args:
        config: The resolved refactor configuration.
        graphs: Each source with its graph.

    Returns:
        The planned outputs.
    """
    outputs = _RefactorOutputs()
    for source_path, _ in graphs:
        if config.output:
            out_path = config.output
        elif config.output_dir:
            out_path = config.output_dir / source_path.name
        else:
            out_path = source_path.with_stem(f"{source_path.stem}_deprecated")
        outputs.ontology[source_path] = out_path
    return outputs


def _check_refactor_outputs(
    outputs: _RefactorOutputs,
    config: RefactorConfig,
    data_paths: tuple[Path, ...],
    data_output: Path | None,
    config_file: Path | None,
    in_place: bool,
    label: str | None = "-o",
) -> dict[Path, Path]:
    """Refuse a plan that would write one file twice, or write over an input (#411, #186).

    An output may replace an input only when it is that input's own result and
    ``--in-place`` is given: a source rewritten with its rename or its deprecations, a data
    file with its migration. Every other overlap is refused, flag or not. Each refusal says
    what to do instead.

    Args:
        outputs: The planned outputs.
        config: The resolved refactor configuration.
        data_paths: The data files given to ``--migrate-data``.
        data_output: ``--data-output``, if given.
        config_file: The config file, which is an input too.
        in_place: Whether ``--in-place`` was given.
        label: What named the ontology outputs (``-o``, the config's ``output:`` or
            ``output_dir:``), or ``None`` when each is a default derived from its source.

    Returns:
        Each output that ``--in-place`` lets replace its own input, with that input.

    Raises:
        Refusal: When any output collides with another or with an input.
    """
    directories = []
    if config.output is None and config.output_dir is not None and outputs.ontology:
        directories.append((config.output_dir, label or "-o"))
    if data_output is not None and len(outputs.data) > 1:
        directories.append((data_output, "--data-output"))
    for directory, flag in directories:
        if directory.exists() and not directory.is_dir():
            raise Refusal(
                f"{directory} is a file, but with several inputs {flag} names a directory. "
                "Name a directory, or a path that does not exist yet."
            )

    # One input, and a file path that is an existing directory: the write would fail (#186)
    files = []
    if config.output is not None and len(outputs.ontology) == 1:
        files.append((config.output, label or "-o", next(iter(outputs.ontology))))
    if data_output is not None and len(outputs.data) == 1:
        files.append((data_output, "--data-output", next(iter(outputs.data))))
    for path, flag, source in files:
        if path.is_dir():
            raise Refusal(
                f"{path} is a directory, but with one input {flag} names the output file. "
                f"Name a file, such as {path / source.name}."
            )

    planned = outputs.planned()
    problems: list[str] = []
    for group in colliding_outputs(planned):
        made_from = ", ".join(str(output.made_from) for output in group)
        problems.append(
            f"{group[0].path} would be written {len(group)} times, from {made_from}. Give each "
            "its own path: inputs that share a file name need separate output directories, "
            "or separate runs."
        )

    inputs = [*config.source_files, *data_paths, *([config_file] if config_file else [])]
    replaced: dict[Path, Path] = {}
    for output, existing in outputs_over_inputs(planned, inputs):
        own = output.made_from is not None and is_same_file(output.made_from, existing)
        if own and in_place:
            replaced[output.path] = existing
        elif own:
            same = "" if output.path == existing else f" ({existing})"
            problems.append(
                f"{output.path} is the input it is made from{same}: writing it would replace "
                "that file. Pass --in-place to rewrite it, or choose another path."
            )
        else:
            which = "an input" if output.path == existing else f"the input {existing}"
            derived = label is None and output.path in outputs.ontology.values()
            advice = (
                "Pass -o to write the results elsewhere." if derived else "Choose another path."
            )
            problems.append(
                f"{output.path} would replace {which}, but it is the result of "
                f"{output.made_from}. {advice}"
            )

    if problems:
        raise Refusal("Nothing was written:\n  " + "\n  ".join(problems))
    return replaced


@dataclass
class _RenameCollisions:
    """What ``refactor rename`` would merge or connect, found before anything is written (#185).

    Attributes:
        problems: One line per collision in the sources or the data, naming the target, where
            its triples are and what would merge into it.
        notes: One ``Note:`` line per target that is only referenced, and per triple the
            rename makes reflexive.
        advice: What to do instead, filled in with the IRIs when there is one collision.
    """

    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    advice: str = ""


def _in_files(counts: list[tuple[Path, int]]) -> str:
    """Name where a count was found: `` in a.ttl``, or `` (3 in a.ttl, 2 in b.ttl)``."""
    if len(counts) == 1:
        return f" in {counts[0][0]}"
    return " (" + ", ".join(f"{n} in {path}" for path, n in counts) + ")"


def _find_rename_collisions(
    graphs: list[tuple[Path, Graph]],
    data_graphs: list[tuple[Path, Graph]],
    rename: RenameConfig,
    uri_map: dict[URIRef, URIRef],
) -> _RenameCollisions:
    """Check every mapping in every file for a rename that would merge two entities (#185).

    The sources are checked as one graph, so a target described in one source and renamed
    onto from another is a collision: a split module set would describe it twice. Each data
    file is checked on its own, against the rename map the data is migrated with.

    Args:
        graphs: Each source with its graph.
        data_graphs: Each data file with its graph.
        rename: The resolved rename configuration.
        uri_map: The rename map the data is migrated with.

    Returns:
        The collisions, the notes and the advice.
    """
    union = graphs[0][1] if len(graphs) == 1 else Graph()
    if len(graphs) > 1:
        for _, graph in graphs:
            union += graph
    mappings = rename.build_mappings(union)
    found = _RenameCollisions()

    def own(target: URIRef, among: list[tuple[Path, Graph]]) -> list[tuple[Path, int]]:
        counts = [(path, sum(1 for _ in g.triples((target, None, None)))) for path, g in among]
        return [(path, n) for path, n in counts if n]

    def located(collision: RenameCollision, among: list[tuple[Path, Graph]]) -> str:
        if collision.kind == "described":
            return _in_files(own(collision.target, among))
        if collision.axiom is not None:
            paths = [path for path, g in among if collision.axiom in g]
            return " in " + ", ".join(str(path) for path in paths) if paths else ""
        return ""

    collisions = [(c, graphs) for c in find_collisions(union, mappings)]
    data_mappings = [RenameMapping(old, new, "explicit") for old, new in uri_map.items()]
    for data_path, data_graph in data_graphs:
        data = [(data_path, data_graph)]
        collisions.extend((c, data) for c in find_collisions(data_graph, data_mappings))
    found.problems = [c.describe(located(c, among)) for c, among in collisions]

    references, reflexive = find_references(union, mappings)
    for reference in references:
        counts = []
        for path, g in graphs:
            n = sum(1 for _ in g.triples((None, None, reference.target)))
            n += sum(1 for _ in g.triples((None, reference.target, None)))
            if n:
                counts.append((path, n))
        times = "time" if reference.count == 1 else "times"
        found.notes.append(
            f"Note: <{reference.target}> was already referenced {reference.count} {times}"
            f"{_in_files(counts)}; those references now reach the renamed entity."
        )
    for triple in reflexive:
        found.notes.append(f"Note: {triple.describe()}")

    if len(collisions) == 1 and len(collisions[0][0].sources) == 1:
        collision = collisions[0][0]
        old = collision.sources[0]
        # Deprecate where the old term is declared: always a source, never the data
        files = [path for path, g in graphs if (old, None, None) in g] or [p for p, _ in graphs]
        named = " ".join(shlex.quote(str(path)) for path in files)
        found.advice = (
            f"rdf-construct refactor deprecate {named} --entity {shlex.quote(str(old))} "
            f"--replaced-by {shlex.quote(str(collision.target))}"
        )
    else:
        found.advice = "rdf-construct refactor deprecate SOURCE --entity OLD --replaced-by NEW"
    return found


def _refuse_rename_collisions(found: _RenameCollisions) -> None:
    """Refuse a rename that would merge two entities, naming every collision (#185).

    Args:
        found: The collisions, as ``_find_rename_collisions`` reported them.

    Raises:
        Refusal: When there is at least one collision.
    """
    if not found.problems:
        return
    n = len(found.problems)
    count = (
        "1 rename would merge two entities:"
        if n == 1
        else f"{n} renames would each merge two entities:"
    )
    raise Refusal(
        "Nothing was written:\n  "
        + "\n  ".join([count, *found.problems])
        + "\nPass --merge-entities to merge them deliberately. To keep both, deprecate the "
        + "old term instead:\n  "
        + found.advice
    )


def _report_rename_collisions(found: _RenameCollisions, *, merging: bool, dry_run: bool) -> None:
    """Print the notes, and each merge that ``--merge-entities`` lets through (#185).

    Args:
        found: The collisions, as ``_find_rename_collisions`` reported them.
        merging: Whether merging is allowed, by the flag or the config's ``merge_entities``.
            Without it the merges are not printed: the run is refused instead.
        dry_run: Whether the merges are only previewed.
    """
    for note in found.notes:
        click.echo(note, err=True)
    if not merging:
        return
    lead = "Would merge (--merge-entities)" if dry_run else "Merged (--merge-entities)"
    for problem in found.problems:
        click.secho(f"\u26a0 {lead}: {problem}", fg="yellow", err=True)


@refactor.command("rename")
@click.argument("sources", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    help="Output file (for single source) or directory (for multiple sources).",
)
@click.option(
    "--from",
    "from_uri",
    help="URI or CURIE to rename (use with --to). A CURIE uses the source's own prefixes.",
)
@click.option(
    "--to",
    "to_uri",
    help="New URI or CURIE for single rename (use with --from).",
)
@click.option(
    "--from-namespace",
    help="Old namespace for bulk rename, matched at a #, / or : boundary.",
)
@click.option(
    "--to-namespace",
    help="New namespace prefix for bulk rename.",
)
@click.option(
    "-c",
    "--config",
    "config_file",
    type=click.Path(exists=True, path_type=Path),
    help="YAML configuration file with rename mappings.",
)
@click.option(
    "--migrate-data",
    multiple=True,
    type=click.Path(exists=True, path_type=Path),
    help="Data files to migrate (can be repeated).",
)
@click.option(
    "--data-output",
    type=click.Path(path_type=Path),
    help="Output path for migrated data.",
)
@click.option(
    "--in-place",
    is_flag=True,
    help="Allow -o or --data-output to name an input, and rewrite it with its own result.",
)
@click.option(
    "--merge-entities",
    is_flag=True,
    help=(
        "Allow a rename that merges two entities: onto an IRI that has triples of its own, "
        "two renames onto one IRI, or an axiom made to contradict itself. Refused without it."
    ),
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Preview changes without writing files.",
)
@click.option(
    "--no-colour",
    "--no-color",
    is_flag=True,
    help="Disable coloured output.",
)
@click.option(
    "--init",
    "init_config",
    is_flag=True,
    help="Generate a template rename configuration file.",
)
def refactor_rename(
    sources: tuple[Path, ...],
    output: Path | None,
    from_uri: str | None,
    to_uri: str | None,
    from_namespace: str | None,
    to_namespace: str | None,
    config_file: Path | None,
    migrate_data: tuple[Path, ...],
    data_output: Path | None,
    in_place: bool,
    merge_entities: bool,
    dry_run: bool,
    no_colour: bool,
    init_config: bool,
):
    """Rename URIs in ontology files.

    Supports single entity renames (fixing typos) and bulk namespace changes
    (project migrations). The renamer updates subject, predicate, and object
    positions but intentionally leaves literal values unchanged.

    \b
    SOURCES: One or more RDF files to process (.ttl, .rdf, .owl)

    A rename onto an IRI that already has triples of its own would merge two
    entities, and is refused unless --merge-entities is given. So are two renames
    onto one IRI, and a rename that makes an owl:disjointWith, owl:complementOf,
    owl:propertyDisjointWith or owl:differentFrom axiom reflexive. A target that is
    only referenced is renamed onto, and the run says so.

    A run that would write nothing (no -o, no output: or output_dir: in the config,
    and no data to migrate) is refused; --dry-run writes nothing by design. -c cannot
    be combined with --from, --to, --from-namespace or --to-namespace: put the
    operation in the config.

    \b
    Exit codes:
      0 - Success
      1 - Finished, but a rename matched nothing in any file of the run
      2 - Input refused or run failed (invalid options or config, parse error,
          a rename that would merge two entities, nothing to write, etc.)

    \b
    Examples:
      # Fix a single typo
      rdf-construct refactor rename ontology.ttl \\
          --from "http://example.org/ont#Buiding" \\
          --to "http://example.org/ont#Building" \\
          -o fixed.ttl

      # Bulk namespace change
      rdf-construct refactor rename ontology.ttl \\
          --from-namespace "http://old.example.org/" \\
          --to-namespace "http://new.example.org/" \\
          -o migrated.ttl

      # With data migration
      rdf-construct refactor rename ontology.ttl \\
          --from "ex:OldClass" --to "ex:NewClass" \\
          --migrate-data instances.ttl \\
          --data-output updated-instances.ttl \\
          -o fixed.ttl

      # From configuration file
      rdf-construct refactor rename --config renames.yml

      # Preview changes (dry run)
      rdf-construct refactor rename ontology.ttl \\
          --from "ex:Old" --to "ex:New" --dry-run

      # Process multiple files
      rdf-construct refactor rename modules/*.ttl \\
          --from-namespace "http://old/" --to-namespace "http://new/" \\
          -o migrated/

      # Generate template config
      rdf-construct refactor rename --init
    """
    # Handle --init flag
    if init_config:
        config_path = Path("refactor_rename.yml")
        if config_path.exists():
            raise Refusal(f"Config file already exists: {config_path}")

        config_content = create_default_rename_config()
        config_path.write_text(config_content)
        click.secho(f"Created {config_path}", fg="green")
        click.echo("Edit this file to configure your renames, then run:")
        click.echo(f"  rdf-construct refactor rename --config {config_path}")
        return

    # Validate input options
    if not sources and not config_file:
        raise Refusal(
            "No source files specified. "
            "Provide source files or use --config with a configuration file."
        )

    # An operation on the command line and one in the config cannot both run (#352)
    if config_file:
        _refuse_config_with_operation(
            "rename:",
            {
                "from_uri": "--from",
                "to_uri": "--to",
                "from_namespace": "--from-namespace",
                "to_namespace": "--to-namespace",
            },
        )

    # Validate rename options
    if from_uri and not to_uri:
        raise Refusal("--from requires --to.")
    if to_uri and not from_uri:
        raise Refusal("--to requires --from.")
    if from_namespace and not to_namespace:
        raise Refusal("--from-namespace requires --to-namespace.")
    if to_namespace and not from_namespace:
        raise Refusal("--to-namespace requires --from-namespace.")

    # Build configuration
    if config_file:
        try:
            config = load_refactor_config(config_file)
            click.echo(f"Using config: {config_file}")
        except (FileNotFoundError, ValueError, yaml.YAMLError) as e:
            raise Refusal(f"Could not load config {config_file}: {e}") from e
    else:
        # Build config from CLI arguments
        rename_config = RenameConfig()

        if from_namespace and to_namespace:
            rename_config.namespaces[from_namespace] = to_namespace

        if from_uri and to_uri:
            rename_config.entities[from_uri] = to_uri

        config = RefactorConfig(rename=rename_config, dry_run=dry_run)
    # The sources first, then -o read against them: a file for one, a directory for several
    _apply_refactor_cli(config, sources, output)

    # Validate we have something to rename
    if config.rename is None or (not config.rename.namespaces and not config.rename.entities):
        raise Refusal(
            "No renames specified. Use --from/--to, --from-namespace/--to-namespace, "
            "or provide a config file."
        )
    _note_nested_rules(config.rename.namespaces)

    # One output file cannot hold the results of several sources: each would replace the
    # last (#411).
    _refuse_one_output_for_many(config)

    # Load every source before writing anything, so that a CURIE is resolved once, against
    # the prefixes the files declare, and refused before any output exists (#182).
    graphs = _load_refactor_sources(config.source_files)
    try:
        config.rename = config.rename.resolved(
            [(path, extract_prefix_map(graph)) for path, graph in graphs]
        )
    except (CurieError, AmbiguousCurieError) as e:
        raise Refusal(str(e)) from e

    # Parse every data file before writing anything, so that one that cannot be read refuses
    # the run instead of being skipped after the ontology is written (#414).
    data_graphs: list[tuple[Path, Graph]] = []
    if migrate_data:
        for data_path in migrate_data:
            # "core", so the data's own org: is not pushed aside to org1: (#358)
            data_graph = Graph(bind_namespaces="core")
            try:
                data_graph.parse(data_path.as_posix())
            except Exception as e:
                raise Refusal(f"Could not parse data file {data_path}: {e}") from e
            data_graphs.append((data_path, data_graph))

    # The data's rename map comes from the sources as they were read, not as written: an
    # in-place rename would otherwise find nothing left to map (#414).
    uri_map: dict[URIRef, URIRef] = {}
    if migrate_data:
        combined_graph = Graph()
        for _, graph in graphs:
            combined_graph += graph
        for mapping in config.rename.build_mappings(combined_graph):
            uri_map[mapping.from_uri] = mapping.to_uri

    planned = _plan_rename_outputs(config, graphs, data_graphs, uri_map, data_output)

    # A rename that would write nothing is refused; a dry run writes nothing by design (#183)
    if not planned.ontology and not planned.data and not dry_run:
        if migrate_data:
            reason = (
                "no output was named for the renamed ontology, and the rename matches nothing "
                "in the sources, and the data is migrated only with renames found there."
            )
        else:
            reason = "no output was named, so the renamed ontology would be thrown away."
        advice = (
            "Pass -o FILE (-o DIR/ for several sources), or set output: or output_dir: in "
            "the config."
        )
        if in_place:
            advice += " --in-place lets -o replace a source; it does not name one."
        raise Refusal(f"Nothing was written:\n  {reason}\n{advice}")
    replaced = _check_refactor_outputs(
        planned,
        config,
        migrate_data,
        data_output,
        config_file,
        in_place,
        _output_label(config, output),
    )

    # Every mapping in every file is checked before anything is written; a dry run shows
    # its preview first (#185).
    config.rename.merge_entities = config.rename.merge_entities or merge_entities
    collisions = _find_rename_collisions(graphs, data_graphs, config.rename, uri_map)
    if not dry_run and not config.rename.merge_entities:
        _refuse_rename_collisions(collisions)

    # A rename that matches nothing is judged over every file of the run, never file by file:
    # a module set uses each term in only one or two of its files (#183)
    union = graphs[0][1] if len(graphs) == 1 else Graph()
    if len(graphs) > 1:
        for _, graph in graphs:
            union += graph
    inert = inert_renames(config.rename, union, [graph for _, graph in data_graphs])
    if planned.data and not planned.ontology and not dry_run:
        click.echo(
            "Note: no -o, so the renamed ontology is not written; only the migrated data is.",
            err=True,
        )

    # Execute rename
    formatter = RefactorTextFormatter(use_colour=not no_colour)
    renamer = OntologyRenamer()

    if dry_run:
        for source_path, graph in graphs:
            click.echo(f"\nProcessing: {source_path}")
            click.echo()
            click.echo(
                formatter.format_rename_preview(
                    mappings=config.rename.build_mappings(graph),
                    source_file=source_path.name,
                    source_triples=len(graph),
                )
            )
        _report_rename_collisions(collisions, merging=config.rename.merge_entities, dry_run=True)
        if not config.rename.merge_entities:
            _refuse_rename_collisions(collisions)
        _report_inert_renames(inert)
        raise SystemExit(1 if inert else 0)

    # Rename every source before writing any of them, so a failure leaves nothing behind.
    results = []
    for source_path, graph in graphs:
        result = renamer.rename(graph, config.rename)
        if not result.success:
            raise Refusal(f"Rename failed for {source_path}: {result.error}")
        results.append(result)

    for (source_path, _), result in zip(graphs, results, strict=True):
        click.echo(f"\nProcessing: {source_path}")
        click.echo(formatter.format_rename_result(result))

        out_path = planned.ontology.get(source_path)
        if result.renamed_graph and out_path:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            result.renamed_graph.serialize(destination=out_path.as_posix(), format="turtle")
            click.secho(f"\u2713 Wrote {out_path}", fg="green")
            if out_path in replaced:
                click.secho(f"\u26a0 Replaced {replaced[out_path]}", fg="yellow", err=True)

    # Handle data migration
    if migrate_data:
        click.echo("\nMigrating data...")

        if uri_map:
            migrator = DataMigrator()
            for data_path, data_graph in data_graphs:
                # The data's prefixes move with a renamed namespace, as the ontology's do (#358)
                migration_result = migrator.migrate(
                    data_graph, uri_map=uri_map, namespace_rules=config.rename.namespaces
                )

                if migration_result.success and migration_result.migrated_graph:
                    out_path = planned.data[data_path]
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    fill_table_gaps(migration_result.migrated_graph)
                    migration_result.migrated_graph.serialize(
                        destination=out_path.as_posix(), format="turtle"
                    )
                    click.echo(
                        f"  Migrated {data_path.name}: {migration_result.stats.total_changes} changes"
                    )
                    click.secho(f"  \u2713 Wrote {out_path}", fg="green")
                    if out_path in replaced:
                        click.secho(
                            f"  \u26a0 Replaced {replaced[out_path]}", fg="yellow", err=True
                        )

    _report_rename_collisions(collisions, merging=config.rename.merge_entities, dry_run=False)
    _report_inert_renames(inert)
    raise SystemExit(1 if inert else 0)


def _report_missing_entities(missing: list[str]) -> None:
    """Name each entity that no source describes, so none deprecated it (#186)."""
    if not missing:
        return
    count = "1 entity is" if len(missing) == 1 else f"{len(missing)} entities are"
    click.secho(
        f"\n\u26a0 {count} a subject in no source, so not deprecated:", fg="yellow", err=True
    )
    for iri in missing:
        click.secho(f"  <{iri}>", fg="yellow", err=True)


@refactor.command("deprecate")
@click.argument("sources", nargs=-1, type=click.Path(exists=True, path_type=Path))
@click.option(
    "-o",
    "--output",
    type=click.Path(path_type=Path),
    help="Output file (for single source) or directory (for multiple sources).",
)
@click.option(
    "--entity",
    help="URI or CURIE of entity to deprecate.",
)
@click.option(
    "--replaced-by",
    help="URI or CURIE of replacement entity (adds dcterms:isReplacedBy).",
)
@click.option(
    "--message",
    "-m",
    help="Deprecation message (added to rdfs:comment).",
)
@click.option(
    "--version",
    help="Version when deprecated (included in message).",
)
@click.option(
    "-c",
    "--config",
    "config_file",
    type=click.Path(exists=True, path_type=Path),
    help="YAML configuration file with deprecation specs.",
)
@click.option(
    "--in-place",
    is_flag=True,
    help="Allow -o to name a source, and rewrite it with its own deprecations.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Preview changes without writing files.",
)
@click.option(
    "--no-colour",
    "--no-color",
    is_flag=True,
    help="Disable coloured output.",
)
@click.option(
    "--init",
    "init_config",
    is_flag=True,
    help="Generate a template deprecation configuration file.",
)
def refactor_deprecate(
    sources: tuple[Path, ...],
    output: Path | None,
    entity: str | None,
    replaced_by: str | None,
    message: str | None,
    version: str | None,
    config_file: Path | None,
    in_place: bool,
    dry_run: bool,
    no_colour: bool,
    init_config: bool,
):
    """Mark ontology entities as deprecated.

    Adds standard deprecation annotations:
    - owl:deprecated true
    - dcterms:isReplacedBy (if replacement specified)
    - rdfs:comment with "DEPRECATED: ..." message

    Deprecation marks entities but does NOT rename or migrate references.
    Use 'refactor rename' to actually migrate references after deprecation.

    \b
    SOURCES: One or more RDF files to process (.ttl, .rdf, .owl)

    Without -o, each result is written beside its source as <stem>_deprecated.ttl.
    With several sources, -o names a directory and each result keeps its source's
    file name. An output that would replace a source is refused unless --in-place is
    given and it is that source's own result. -c cannot be combined with --entity,
    --replaced-by, --message or --version: put the deprecation in the config.

    \b
    Exit codes:
      0 - Success
      1 - Finished, but an entity is a subject in no source, so it was not deprecated
      2 - Input refused or run failed (invalid options or config, parse error,
          an output that would replace an input, etc.)

    \b
    Examples:
      # Deprecate with replacement
      rdf-construct refactor deprecate ontology.ttl \\
          --entity "http://example.org/ont#LegacyTerm" \\
          --replaced-by "http://example.org/ont#NewTerm" \\
          --message "Use NewTerm instead. Will be removed in v3.0." \\
          -o updated.ttl

      # Deprecate without replacement
      rdf-construct refactor deprecate ontology.ttl \\
          --entity "ex:ObsoleteThing" \\
          --message "No longer needed. Will be removed in v3.0." \\
          -o updated.ttl

      # Bulk deprecation from config
      rdf-construct refactor deprecate ontology.ttl \\
          -c deprecations.yml \\
          -o updated.ttl

      # Preview changes (dry run)
      rdf-construct refactor deprecate ontology.ttl \\
          --entity "ex:Legacy" --replaced-by "ex:Modern" --dry-run

      # Generate template config
      rdf-construct refactor deprecate --init
    """
    # Handle --init flag
    if init_config:
        config_path = Path("refactor_deprecate.yml")
        if config_path.exists():
            raise Refusal(f"Config file already exists: {config_path}")

        config_content = create_default_deprecation_config()
        config_path.write_text(config_content)
        click.secho(f"Created {config_path}", fg="green")
        click.echo("Edit this file to configure your deprecations, then run:")
        click.echo(f"  rdf-construct refactor deprecate --config {config_path}")
        return

    # Validate input options
    if not sources and not config_file:
        raise Refusal(
            "No source files specified. "
            "Provide source files or use --config with a configuration file."
        )

    # A deprecation on the command line and the config's cannot both run (#352)
    if config_file:
        _refuse_config_with_operation(
            "deprecations:",
            {
                "entity": "--entity",
                "replaced_by": "--replaced-by",
                "message": "--message",
                "version": "--version",
            },
        )

    # Build configuration
    if config_file:
        try:
            config = load_refactor_config(config_file)
            click.echo(f"Using config: {config_file}")
        except (FileNotFoundError, ValueError, yaml.YAMLError) as e:
            raise Refusal(f"Could not load config {config_file}: {e}") from e
    else:
        # Build config from CLI arguments
        if not entity:
            raise Refusal("--entity is required when not using a config file.")

        spec = DeprecationSpec(
            entity=entity,
            replaced_by=replaced_by,
            message=message,
            version=version,
        )

        config = RefactorConfig(deprecations=[spec], dry_run=dry_run)
    # The sources first, then -o read against them: a file for one, a directory for several
    # (#186), as rename does
    _apply_refactor_cli(config, sources, output)

    # Validate we have something to deprecate
    if not config.deprecations:
        raise Refusal("No deprecations specified. Use --entity or provide a config file.")

    # One output file cannot hold the results of several sources (#186)
    _refuse_one_output_for_many(config)

    # Load every source before writing anything, so that a CURIE is resolved once, against
    # the prefixes the files declare, and refused before any output exists (#182).
    graphs = _load_refactor_sources(config.source_files)
    prefixes = [(path, extract_prefix_map(graph)) for path, graph in graphs]
    try:
        config.deprecations = [spec.resolved(prefixes) for spec in config.deprecations]
    except (CurieError, AmbiguousCurieError) as e:
        raise Refusal(str(e)) from e

    # Work out every output, and refuse a plan that writes one file twice or over an input,
    # before anything is written (#186). A dry run is checked the same way.
    planned = _plan_deprecate_outputs(config, graphs)
    replaced = _check_refactor_outputs(
        planned, config, (), None, config_file, in_place, _output_label(config, output)
    )
    if in_place and not config.output and not config.output_dir and not dry_run:
        click.echo(
            "Note: --in-place lets -o replace its own source; without -o each result is "
            "written beside its source as <stem>_deprecated.",
            err=True,
        )

    # An entity is found if any source describes it: a module set declares each term in one
    # file and only refers to it from the others (#186)
    missing = [
        spec.entity
        for spec in config.deprecations
        if not any((URIRef(spec.entity), None, None) in graph for _, graph in graphs)
    ]

    # Execute deprecation
    formatter = RefactorTextFormatter(use_colour=not no_colour)
    deprecator = OntologyDeprecator()

    if dry_run:
        for source_path, graph in graphs:
            click.echo(f"\nProcessing: {source_path}")
            # Perform dry run to get entity info
            temp_graph = Graph(bind_namespaces="core")
            for triple in graph:
                temp_graph.add(triple)

            result = deprecator.deprecate_bulk(temp_graph, config.deprecations)

            # Show preview
            click.echo()
            click.echo(
                formatter.format_deprecation_preview(
                    specs=config.deprecations,
                    entity_info=result.entity_info,
                    source_file=source_path.name,
                    source_triples=len(graph),
                )
            )
        _report_missing_entities(missing)
        raise SystemExit(1 if missing else 0)

    # Deprecate every source before writing any of them, so a failure leaves nothing behind.
    results = []
    for source_path, graph in graphs:
        result = deprecator.deprecate_bulk(graph, config.deprecations)
        if not result.success:
            raise Refusal(f"Deprecation failed for {source_path}: {result.error}")
        results.append(result)

    for (source_path, _), result in zip(graphs, results, strict=True):
        click.echo(f"\nProcessing: {source_path}")
        click.echo(formatter.format_deprecation_result(result))

        out_path = planned.ontology[source_path]
        if result.deprecated_graph:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            result.deprecated_graph.serialize(destination=out_path.as_posix(), format="turtle")
            click.secho(f"\u2713 Wrote {out_path}", fg="green")
            if out_path in replaced:
                click.secho(f"\u26a0 Replaced {replaced[out_path]}", fg="yellow", err=True)

    _report_missing_entities(missing)
    raise SystemExit(1 if missing else 0)


@cli.group()
def localise():
    """Multi-language translation management.

    Extract translatable strings, merge translations, and track coverage.

    Every language option takes a BCP 47 tag, not a range. Tags are compared without
    regard to case, but exactly: -l en does not match @en-GB. A language that matches
    nothing while a related tag does is warned about, and the run exits 1.

    \b
    Commands:
      extract   Extract strings for translation
      merge     Merge translations back into ontology
      report    Generate translation coverage report
      init      Create empty translation file for new language

    \b
    Examples:
      # Extract strings for German translation
      rdf-construct localise extract ontology.ttl --language de -o translations/de.yml

      # Merge completed translations
      rdf-construct localise merge ontology.ttl translations/de.yml -o localised.ttl

      # Check translation coverage
      rdf-construct localise report ontology.ttl --languages en,de,fr
    """
    pass


def _localise_tags(target_language: str, source_language: str) -> tuple[str, str]:
    """Return the target and source language tags, or refuse them (#159).

    A tag that is blank or not well formed is refused, and so is a target that is the source
    language, since a translation into it would be the source text.
    """
    from rdf_construct.core.language_tags import LanguageTagError, check_tag

    try:
        target = check_tag(target_language, "-l")
        source = check_tag(source_language, "--source-language")
    except LanguageTagError as e:
        raise Refusal(str(e)) from e
    if target.lower() == source.lower():
        raise Refusal(f"-l {target} is the source language; give the language to translate into")
    return target, source


def _localise_properties(properties: str, graph: Graph) -> list[str]:
    """Resolve ``--properties`` against the ontology's own prefixes, or refuse them (#355).

    The graph is parsed with ``bind_namespaces="core"``, so a CURIE means the source's prefix,
    or rdf, rdfs, owl, xsd and xml, never rdflib's extended table. Nothing has been written when
    this refuses.
    """
    from rdf_construct.core.utils import CurieError
    from rdf_construct.localise.properties import resolve_properties, source_prefixes

    try:
        resolved: list[str] = [
            *resolve_properties(source_prefixes(graph), [p.strip() for p in properties.split(",")])
        ]
    except CurieError as e:
        raise Refusal(f"--properties: {e}") from e
    return resolved


def _localise_output(output: Path | None, target_language: str) -> Path:
    """Return the translation file to write: ``-o``, or ``<tag>.yml`` in canonical case.

    The default is named in canonical case so that ``-l DE`` and ``-l de`` name one file on
    every filesystem, not only on a case-insensitive one (#404).
    """
    from rdf_construct.core.language_tags import canonical_case

    return output or Path(f"{canonical_case(target_language)}.yml")


def _check_translation_destination(path: Path, overwrite: bool) -> str | None:
    """Refuse to replace a translation file that holds a translator's work (#404).

    Principle 4e: a command never overwrites a file it did not write in silence. A destination
    that does not exist, is empty (zero bytes), or is a translation file with no finished entry,
    is written as before, since nothing in it can be lost. A translation file with a finished entry, and a dangling link, are refused unless
    ``--overwrite`` was given. A file that cannot be read as a translation file (an ontology,
    broken YAML) is refused even with ``--overwrite``, since ``-o ontology.ttl --overwrite`` is
    an easy slip that would destroy the ontology. A directory is always refused, since no file
    can be written there.

    The destination is asked of the filesystem, never compared by name, so on a
    case-insensitive filesystem ``DE.yml`` finds ``de.yml``. Call it before anything is parsed.

    Args:
        path: The translation file the command will write.
        overwrite: Whether ``--overwrite`` was given.

    Returns:
        When ``--overwrite`` replaces something worth a word, what it replaced, for a warning
        after the write; otherwise ``None``.

    Raises:
        Refusal: The destination is a directory, is not a translation file, or holds
            something that may not be replaced without ``--overwrite``.
    """
    import yaml

    from rdf_construct.core.language_tags import LanguageTagError
    from rdf_construct.localise.config import TranslationFileError

    if path.is_dir():
        raise Refusal(f"{path} is a directory; give -o a file name, such as {path}/de.yml")
    ways_on = (
        "Leaving it untouched. Pass -o <file> to write somewhere else, "
        "or --overwrite to replace it."
    )
    if not path.exists():
        if path.is_symlink():
            if overwrite:
                return None
            raise Refusal(f"{path} is a link to a file that does not exist. {ways_on}")
        return None
    if path.stat().st_size == 0:
        return None

    reason: str | None = None
    finished: dict[str, int] = {}
    try:
        finished = TranslationFile.from_yaml(path).finished_entries()
    except TranslationFileError as e:
        reason = e.problems[0] + (
            f" (and {len(e.problems) - 1} more)" if len(e.problems) > 1 else ""
        )
    except LanguageTagError as e:
        reason = str(e)
    except DuplicateKeyError as e:
        reason = str(e)
    except yaml.YAMLError:
        reason = "it is not valid YAML"
    except UnicodeDecodeError:
        reason = "it is not UTF-8 text"
    except OSError as e:
        reason = e.strerror or type(e).__name__

    if reason is not None:
        raise Refusal(
            f"{path} exists and is not a translation file: {reason}. Leaving it untouched; "
            "--overwrite replaces only a translation file. Pass -o <file> to write somewhere "
            "else, or remove it first."
        )
    if not finished:
        return None

    total = sum(finished.values())
    plural, them = ("translation", "it") if total == 1 else ("translations", "them")
    if overwrite:
        return f"{path}: {total} finished {plural} discarded"
    breakdown = ", ".join(f"{status} {n}" for status, n in finished.items())
    raise Refusal(
        f"{path} already holds {total} finished {plural} ({breakdown}); writing would "
        f"replace {them} with empty pending entries. {ways_on}"
    )


def _echo_localise_warnings(warnings: list[str]) -> None:
    """Print a localise run's warnings to stderr."""
    for warning in warnings:
        click.secho(f"\u26a0 {warning}", fg="yellow", err=True)


@localise.command("extract")
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--language",
    "-l",
    "target_language",
    required=True,
    help="Target language tag (e.g., de, fr, en-GB). A tag, not a range: en does not match en-GB",
)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Output YAML file (default: {language}.yml, the tag in canonical case)",
)
@click.option(
    "--source-language",
    default="en",
    help="Source language tag (default: en). A tag, not a range: en does not match en-GB",
)
@click.option(
    "--properties",
    "-p",
    help="Comma-separated properties to extract (e.g., rdfs:label,rdfs:comment)",
)
@click.option(
    "--include-deprecated",
    is_flag=True,
    help="Include deprecated entities",
)
@click.option(
    "--missing-only",
    is_flag=True,
    help=(
        "Only extract strings missing in target language. A property that takes several values "
        "(skos:altLabel, rdfs:comment) with two or more source values is offered whole, with the "
        "target's existing values in each entry's notes"
    ),
)
@click.option(
    "--config",
    "-c",
    "config_file",
    type=click.Path(exists=True, path_type=Path),
    help="YAML configuration file",
)
@click.option(
    "--overwrite",
    is_flag=True,
    help="Replace an existing translation file, even one holding finished translations",
)
def localise_extract(
    source: Path,
    target_language: str,
    output: Path | None,
    source_language: str,
    properties: str | None,
    include_deprecated: bool,
    missing_only: bool,
    config_file: Path | None,
    overwrite: bool,
):
    """Extract translatable strings from an ontology.

    Generates a YAML file with source text and empty translation fields,
    ready to be filled in by translators.

    \b
    Examples:
      # Basic extraction
      rdf-construct localise extract ontology.ttl --language de -o de.yml

      # Extract only labels
      rdf-construct localise extract ontology.ttl -l de -p rdfs:label

      # Extract missing strings only (for updates)
      rdf-construct localise extract ontology.ttl -l de --missing-only -o de_update.yml
    """
    from rdflib import Graph
    from rdf_construct.localise import (
        StringExtractor,
        ExtractConfig,
        get_formatter as get_localise_formatter,
    )

    # Load config if provided
    if config_file:
        from rdf_construct.localise import load_localise_config
        from rdf_construct.localise.config import LocaliseConfigError

        try:
            config = load_localise_config(config_file)
        except (LocaliseConfigError, DuplicateKeyError) as e:
            raise Refusal(f"{config_file}: {e}") from e
        extract_config = config.extract
        extract_config.target_language = target_language

        # Apply CLI overrides
        if flag_given("source_language"):
            extract_config.source_language = source_language
        if flag_given("include_deprecated"):
            extract_config.include_deprecated = include_deprecated
        if flag_given("missing_only"):
            extract_config.missing_only = missing_only
    else:
        # Build config from CLI args
        extract_config = ExtractConfig(
            source_language=source_language,
            target_language=target_language,
            include_deprecated=include_deprecated,
            missing_only=missing_only,
        )

    # Refuse a malformed tag before reading anything (#159). A configuration file can set the
    # source language, so check the one that will be used.
    target_language, extract_config.source_language = _localise_tags(
        target_language, extract_config.source_language
    )

    # Refuse to replace a translator's work before reading anything (#404)
    output_path = _localise_output(output, target_language)
    replaced = _check_translation_destination(output_path, overwrite)

    # Load graph: --properties are read against its own prefixes (#355)
    click.echo(f"Loading {source}...")
    graph = Graph(bind_namespaces="core")
    graph.parse(source)
    if properties:
        extract_config.properties = _localise_properties(properties, graph)

    # Extract
    click.echo(f"Extracting strings for {target_language}...")
    extractor = StringExtractor(extract_config)
    result = extractor.extract(graph, source, target_language)

    # Display result
    formatter = get_localise_formatter("text")
    click.echo(formatter.format_extraction_result(result))

    if not result.success:
        raise SystemExit(2)

    # Save output
    if result.translation_file:
        result.translation_file.save(output_path)
        click.echo()
        click.secho(f"\u2713 Wrote {output_path}", fg="green")
        if replaced:
            click.secho(f"\u26a0 Replaced {replaced}", fg="yellow", err=True)

    # Finished, but the source language may have matched nothing (#286: 1)
    _echo_localise_warnings(result.warnings)
    raise SystemExit(1 if result.warnings else 0)


@localise.command("merge")
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.argument(
    "translations", nargs=-1, required=True, type=click.Path(exists=True, path_type=Path)
)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    required=True,
    help="Output file for merged ontology",
)
@click.option(
    "--status",
    type=click.Choice(["pending", "needs_review", "translated", "approved"], case_sensitive=False),
    default="translated",
    help="Minimum status to include (default: translated)",
)
@click.option(
    "--existing",
    type=click.Choice(["preserve", "overwrite"], case_sensitive=False),
    default="preserve",
    help=(
        "How to handle existing translations (default: preserve). Under overwrite, a property "
        "that takes several values is replaced as a set; one that already has values is left "
        "unchanged, at exit 1, unless the file's entries for it are all finished and match the "
        "ontology's source values"
    ),
)
@click.option(
    "--dry-run",
    is_flag=True,
    help="Show what would happen without writing files",
)
@click.option(
    "--no-colour",
    is_flag=True,
    help="Disable coloured output",
)
def localise_merge(
    source: Path,
    translations: tuple[Path, ...],
    output: Path,
    status: str,
    existing: str,
    dry_run: bool,
    no_colour: bool,
):
    """Merge translation files back into an ontology.

    Takes completed YAML translation files and adds the translations
    as new language-tagged literals to the ontology.

    \b
    Examples:
      # Merge single translation file
      rdf-construct localise merge ontology.ttl de.yml -o localised.ttl

      # Merge multiple languages
      rdf-construct localise merge ontology.ttl translations/*.yml -o multilingual.ttl

      # Merge only approved translations
      rdf-construct localise merge ontology.ttl de.yml --status approved -o localised.ttl
    """
    from rdflib import Graph
    from rdf_construct.localise import (
        TranslationMerger,
        TranslationFile,
        MergeConfig as LocaliseMergeConfig,
        TranslationStatus,
        ExistingStrategy,
        get_formatter as get_localise_formatter,
    )

    # -o equal to SOURCE is #162's question, so only the translation files are checked
    check_outputs([("-o", output)], translations)

    # Load graph
    click.echo(f"Loading {source}...")
    graph = Graph(bind_namespaces="core")
    graph.parse(source)

    # Load translation files
    click.echo(f"Loading {len(translations)} translation file(s)...")
    from rdf_construct.core.language_tags import LanguageTagError
    from rdf_construct.localise.config import TranslationFileError

    trans_files = []
    for path in translations:
        try:
            trans_files.append(TranslationFile.from_yaml(path))
        except (LanguageTagError, TranslationFileError, DuplicateKeyError) as e:
            # Nothing is written: a file without a usable target tag would merge untagged (#159),
            # and a value read as the wrong type would merge text nobody typed (#408)
            raise Refusal(f"{path}: {e}") from e

    # Build config
    config = LocaliseMergeConfig(
        min_status=TranslationStatus(status),
        existing=ExistingStrategy(existing),
    )

    # Merge
    click.echo("Merging translations...")
    merger = TranslationMerger(config)
    result = merger.merge_multiple(graph, trans_files)

    # Display result
    formatter = get_localise_formatter("text", use_colour=not no_colour)
    click.echo(formatter.format_merge_result(result))

    if not result.success:
        raise SystemExit(2)

    # Save output (unless dry run)
    if not dry_run and result.merged_graph:
        output.parent.mkdir(parents=True, exist_ok=True)
        result.merged_graph.serialize(destination=output, format="turtle")
        click.echo()
        click.secho(f"\u2713 Wrote {output}", fg="green")

    # Exit code based on warnings: a group left unchanged is a finding too (#405)
    if result.stats.errors > 0 or result.stats.skipped_group > 0:
        raise SystemExit(1)
    else:
        raise SystemExit(0)


@localise.command("report")
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--languages",
    "-l",
    required=True,
    help=(
        "Comma-separated language tags to check (e.g., en,de,fr). Each is a tag, "
        "not a range: en does not match en-GB"
    ),
)
@click.option(
    "--source-language",
    default="en",
    help="Base language tag for translations (default: en)",
)
@click.option(
    "--include-deprecated",
    is_flag=True,
    help="Count deprecated entities (left out by default, as extract leaves them out)",
)
@click.option(
    "--properties",
    "-p",
    help="Comma-separated properties to check",
)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Output file for report",
)
@click.option(
    "--format",
    "-f",
    "output_format",
    type=click.Choice(["text", "markdown", "md"], case_sensitive=False),
    default="text",
    help="Output format (default: text)",
)
@click.option(
    "--verbose",
    "-v",
    is_flag=True,
    help="Show detailed missing translation list",
)
@click.option(
    "--no-colour",
    is_flag=True,
    help="Disable coloured output",
)
def localise_report(
    source: Path,
    languages: str,
    source_language: str,
    include_deprecated: bool,
    properties: str | None,
    output: Path | None,
    output_format: str,
    verbose: bool,
    no_colour: bool,
):
    """Generate translation coverage report.

    Analyses an ontology and reports what percentage of translatable
    content has been translated into each target language.

    \b
    Examples:
      # Basic coverage report
      rdf-construct localise report ontology.ttl --languages en,de,fr

      # Detailed report with missing entities
      rdf-construct localise report ontology.ttl -l en,de,fr --verbose

      # Markdown report to file
      rdf-construct localise report ontology.ttl -l en,de,fr -f markdown -o coverage.md
    """
    from rdflib import Graph
    from rdf_construct.localise import (
        CoverageReporter,
        get_formatter as get_localise_formatter,
    )

    # Parse languages, refusing a blank or malformed tag (#159)
    from rdf_construct.core.language_tags import LanguageTagError, check_tag

    try:
        lang_list = [check_tag(lang, "-l") for lang in languages.split(",")]
        source_language = check_tag(source_language, "--source-language")
    except LanguageTagError as e:
        raise Refusal(str(e)) from e

    if output:
        check_outputs([("-o", output)], [source])

    # Load graph: --properties are read against its own prefixes (#355)
    click.echo(f"Loading {source}...")
    graph = Graph(bind_namespaces="core")
    graph.parse(source)
    prop_list = _localise_properties(properties, graph) if properties else None

    # Generate report
    click.echo("Analysing translation coverage...")
    reporter = CoverageReporter(
        source_language=source_language,
        properties=prop_list,
        include_deprecated=include_deprecated,
    )
    report = reporter.report(graph, lang_list, source)

    # Format output; a written file is plain text, without ANSI escapes (#163)
    formatter = get_localise_formatter(output_format, use_colour=not (no_colour or output))
    report_text = formatter.format_coverage_report(report, verbose=verbose)

    # Output
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report_text, encoding="utf-8")
        click.secho(f"\u2713 Wrote {output}", fg="green")
        _echo_localise_warnings(report.warnings)
    else:
        click.echo()
        click.echo(report_text)

    # A language that matched nothing beside a related tag is an unanswered question (#286: 1)
    raise SystemExit(1 if report.warnings else 0)


@localise.command("init")
@click.argument("source", type=click.Path(exists=True, path_type=Path))
@click.option(
    "--language",
    "-l",
    "target_language",
    required=True,
    help="Target language tag (e.g., de, fr, en-GB). A tag, not a range: en does not match en-GB",
)
@click.option(
    "--output",
    "-o",
    type=click.Path(path_type=Path),
    help="Output YAML file (default: {language}.yml, the tag in canonical case)",
)
@click.option(
    "--source-language",
    default="en",
    help="Source language tag (default: en). A tag, not a range: en does not match en-GB",
)
@click.option(
    "--overwrite",
    is_flag=True,
    help="Replace an existing translation file, even one holding finished translations",
)
def localise_init(
    source: Path,
    target_language: str,
    output: Path | None,
    source_language: str,
    overwrite: bool,
):
    """Create empty translation file for a new language.

    Equivalent to 'extract' but explicitly for starting a new language.

    \b
    Examples:
      rdf-construct localise init ontology.ttl --language ja -o translations/ja.yml
    """
    from rdflib import Graph
    from rdf_construct.localise import (
        StringExtractor,
        ExtractConfig,
        get_formatter as get_localise_formatter,
    )

    # Refuse a malformed tag before reading anything (#159)
    target_language, source_language = _localise_tags(target_language, source_language)

    # Refuse to replace a translator's work before reading anything (#404)
    output_path = _localise_output(output, target_language)
    replaced = _check_translation_destination(output_path, overwrite)

    # Build config
    extract_config = ExtractConfig(
        source_language=source_language,
        target_language=target_language,
    )

    # Load graph
    click.echo(f"Loading {source}...")
    graph = Graph(bind_namespaces="core")
    graph.parse(source)

    # Extract
    click.echo(f"Initialising translation file for {target_language}...")
    extractor = StringExtractor(extract_config)
    result = extractor.extract(graph, source, target_language)

    # Display result
    formatter = get_localise_formatter("text")
    click.echo(formatter.format_extraction_result(result))

    if not result.success:
        raise SystemExit(2)

    # Save output
    if result.translation_file:
        result.translation_file.save(output_path)
        click.echo()
        click.secho(f"\u2713 Created {output_path}", fg="green")
        if replaced:
            click.secho(f"\u26a0 Replaced {replaced}", fg="yellow", err=True)
        click.echo(f"  Fill in translations and run:")
        click.echo(f"    rdf-construct localise merge {source} {output_path} -o localised.ttl")

    _echo_localise_warnings(result.warnings)
    raise SystemExit(1 if result.warnings else 0)


@localise.command("config")
@click.option(
    "--init",
    "init_config",
    is_flag=True,
    help="Generate a default localise configuration file",
)
def localise_config(init_config: bool):
    """Generate or validate localise configuration.

    \b
    Examples:
      rdf-construct localise config --init
    """
    from rdf_construct.localise import create_default_config as create_default_localise_config

    if init_config:
        config_path = Path("localise.yml")
        if config_path.exists():
            raise Refusal(f"Config file already exists: {config_path}")

        config_content = create_default_localise_config()
        config_path.write_text(config_content)
        click.secho(f"Created {config_path}", fg="green")
        click.echo("Edit this file to configure your localisation workflow.")
    else:
        click.echo("Use --init to create a default configuration file.")

    raise SystemExit(0)


if __name__ == "__main__":
    cli()
