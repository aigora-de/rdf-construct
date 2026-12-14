# Order Guide

The `order` command serialises RDF/Turtle in **semantic order** — respecting class and property
hierarchies — instead of the alphabetical order every rdflib serialiser imposes. It is the founding
feature of rdf-construct, and the one command that never delegates its output to rdflib.

Ordering is driven by a YAML configuration file. That file is where all the difficulty lives, and
it is what most of this guide is about.

> **Every fenced command in this guide runs verbatim**, from the repository root, against material
> in `examples/order/`. The sample output was captured from those runs, not written by hand.

## Quick Start

```bash
# List the profiles a configuration defines
rdf-construct profiles examples/order/ordering.yml

# Generate every profile in the configuration
rdf-construct order examples/order/library.ttl examples/order/ordering.yml

# Generate one profile, to a directory of your choosing
rdf-construct order examples/order/library.ttl examples/order/ordering.yml -p hierarchy -o build/
```

The first writes nothing; the second writes one file per profile into `ordered/`.

## Why this exists

Every rdflib serialiser sorts subjects alphabetically. For an ontology that means a file in which
`Anthology` precedes `Work` — a subclass four levels down printed before the class it descends
from — and in which a property appears before the property it specialises. The structure the
ontology asserts is invisible in the file that carries it.

`order` writes the same graph with the structure showing. Nothing is added, removed or rewritten:

```bash
rdf-construct order examples/order/library.ttl examples/order/ordering.yml -p alpha -p hierarchy
```

```
Loading examples/order/library.ttl...
Constructing profile: alpha
  ✓ ordered/library-alpha.ttl
Constructing profile: hierarchy
  ✓ ordered/library-hierarchy.ttl

Constructed 2 profile(s) in ordered/
```

The class order in each:

| `alpha` | `hierarchy` |
|---|---|
| `lib:Anthology` | `lib:Work` |
| `lib:Article` | `lib:Article` |
| `lib:Book` | `lib:Book` |
| `lib:Journal` | `lib:Anthology` |
| `lib:Work` | `lib:Journal` |

Both files contain all 57 triples of the source and are isomorphic to it. Only the order differs.

## CLI Reference

```bash
rdf-construct order [OPTIONS] SOURCE CONFIG
```

### Arguments

| Argument | Description |
|---|---|
| `SOURCE` | Input RDF **Turtle** file. Other RDF syntaxes are not read — use `cast` first. |
| `CONFIG` | YAML configuration file defining ordering profiles |

### Options

| Option | Default | Description |
|---|---|---|
| `-p, --profile NAME` | all profiles | Profile to generate. Repeatable. |
| `-o, --outdir PATH` | `ordered` | Output directory |
| `--overwrite` | off | Write into `ordered/` even if it holds files `order` did not write. Deletes nothing. See [below](#when-ordered-already-holds-other-files). |

### Output files

One file per profile, named `<source-stem>-<profile>.ttl`. The naming is fixed and not configurable,
so `library.ttl` with a profile called `hierarchy` produces `ordered/library-hierarchy.ttl`.

`-o` **creates parent directories as needed**, so `-o build/ontology/ordered` works without
`mkdir -p`. This was reviewed deliberately (issue #128): the run prints every file it writes and
the directory it wrote them to, so a mistyped `-o` is misdirected but never silent.

### When `ordered/` already holds other files

Without `-o`, `order` writes into `ordered/` only if the directory is new, empty, or was written by
`order` before. Every run that writes leaves a small `.rdf-construct` file there, naming the
command and the version, and that marker is how a later run knows the directory is its own. A
directory holding anything else is refused at exit 2 before the source is parsed, and nothing is
written ([#261](https://github.com/aigora-de/rdf-construct/issues/261)):

```
Error: ordered/ already holds files that rdf-construct order did not write (README.md). Leaving it untouched. Pass -o <dir> to write somewhere else, or --overwrite to write into ordered/ anyway.
```

`--overwrite` writes there anyway and marks the directory, so it is needed once. It deletes
nothing: `README.md` stays. An explicit `-o` is never refused. Files an operating system leaves in
any folder (`.DS_Store`, `Thumbs.db`, `desktop.ini`, `.directory`) and a `.gitkeep` do not count.
A directory a v0.6.0 run wrote has no marker, so the first v0.7.0 run into it is refused.

A profile name that does not exist is rejected before anything is written:

```bash
rdf-construct order examples/order/library.ttl examples/order/ordering.yml -p alpah
```

```
Error: Profile 'alpah' not found in config.
Available profiles: alpha, hierarchy, anchored, schema-only, classes-only
Aborted!
```

## The configuration file

Four top-level keys are read: `defaults`, `selectors`, `prefix_order` and `profiles`. Anything else
is ignored silently.

```yaml
defaults:
  unclaimed: warn

selectors:
  classes:     "owl:Class, rdfs:Class and owl:DeprecatedClass"
  obj_props:   "owl:ObjectProperty, plus the six object-property characteristics"
  individuals: "everything that is not a class or a kind-specific property"

profiles:
  hierarchy:
    description: "Parents before children."
    sections:
      - header: {}
      - classes:           {select: classes,     sort: topological}
      - object_properties: {select: obj_props,   sort: topological}
      - individuals:       {select: individuals, sort: alpha}
```

`examples/order/ordering.yml` is the full version of that file, and every example below uses it.

### Sections

A profile is an ordered list of sections. Each section claims a set of subjects and sorts them; the
output is the sections concatenated, in the order written. A subject is claimed by the **first**
section that selects it, so sections never duplicate.

Three keys are read on a section, plus one special section name:

| Key | Default | Description |
|---|---|---|
| `select` | the section's own name | Which selector to use |
| `sort` | `qname_alpha` | `alpha`/`qname_alpha`, or `topological`/`topological_then_alpha` |
| `roots` | none | A list of CURIEs or IRIs whose branches are emitted first, in the order listed; topological sorts only. A root that anchors nothing is reported; one that is not a CURIE or an IRI is refused |

`header: {}` is a section name with a fixed meaning: it places the `owl:Ontology` subjects, the
ontology's own metadata, wherever the section stands. It takes no keys.

The header is not a section's to lose. A profile with no `header` section still writes it, first.
To leave it out, say so: `header: false` on the profile, or in `defaults:` for every profile in the
file. A profile's own `header` section outranks a `defaults:` value of `false`. Setting
`header: false` on a profile that also has a `header` section is refused at exit 2 before anything is
written, as is any value other than `true` or `false`. A profile that leaves the header out has
dropped triples, so its output is an extract (see
[An extract says what it came from](#an-extract-says-what-it-came-from)).

The section's *name* is free text and appears nowhere in the output — it is a label for you, and the
default value of `select`. Writing `- classes: {sort: alpha}` and `- classes: {select: classes,
sort: alpha}` are the same thing.

Give the section a mapping of settings, or leave it empty (`- classes:` or `- classes: {}`)
to use the defaults. For example, write `- classes: {sort: topological}`. A bare sort mode
such as `- classes: topological` or a non-string `select:` value (such as a list) stops the
run at exit 2 before any profile is written.

## Selectors

**This is the part of the configuration most likely to mislead you.**

There are exactly **six** selectors, and they are built in:

| Selector | Claims |
|---|---|
| `classes` | `owl:Class`, `rdfs:Class`, `owl:DeprecatedClass` |
| `obj_props` | `owl:ObjectProperty`, and terms declared only by an object-property characteristic — `owl:TransitiveProperty`, `owl:SymmetricProperty`, `owl:AsymmetricProperty`, `owl:ReflexiveProperty`, `owl:IrreflexiveProperty`, `owl:InverseFunctionalProperty` |
| `data_props` | `owl:DatatypeProperty` |
| `ann_props` | `owl:AnnotationProperty` |
| `other_props` | Properties whose *kind* is not implied by their declaration — `rdf:Property`, `owl:FunctionalProperty`, `owl:DeprecatedProperty` — and which no kind-specific selector claimed |
| `individuals` | Everything that is not a class or a kind-specific property |

**You cannot define a selector of your own.** Selection dispatches on these six *key names*. The
values in the `selectors:` block are documentation for the reader — the tool does not parse them,
and changing one changes nothing. A configuration that renames `obj_props` to `object_properties`
in the `selectors:` block fails:

```
✗ profile 'x', section 'y': unknown selector 'object_properties'. Built-in selector keys:
classes, obj_props, data_props, ann_props, other_props, individuals. Defined in this config: …
```

That error is deliberate (issue #89). A selector that resolved to nothing used to select nothing
silently, which is indistinguishable from "this ontology has none of those" and made the section
vanish from the output.

### Why `other_props` matters

The four obvious property types are a **floor, not the set**. A term declared only as
`owl:TransitiveProperty` is still an object property, and `obj_props` claims it. But
`owl:FunctionalProperty` and `owl:DeprecatedProperty` are subclasses of `rdf:Property` only —
nothing says whether such a term is an object or a datatype property, and guessing would be wrong.

`other_props` is where those terms go. `examples/order/library.ttl` carries one,
`lib:catalogueNumber`, declared only as `owl:FunctionalProperty`.

The distinction between `lib:cites` and `lib:catalogueNumber` in that file is worth understanding,
because it is the whole reason two selectors exist rather than one:

- **`lib:cites a owl:TransitiveProperty`** is under-declared but not ambiguous.
  `owl:TransitiveProperty` is a subclass of `owl:ObjectProperty` in OWL 2, so the declaration is
  entailed and `obj_props` claims it correctly.
- **`lib:catalogueNumber a owl:FunctionalProperty`** is genuinely ambiguous. Functionality applies
  to object *and* datatype properties, so nothing here says which this is, and no amount of
  inference will settle it. `other_props` exists so such a term has somewhere to go that is not a
  guess — and not the individuals bucket, which is where a shortened type list would put it.

Both are legal RDF and both are common in older and hand-maintained ontologies. Declaring the kind
explicitly as well is better practice in a new ontology; these are written this way because handling
the input as it arrives is the point.

A profile with no `other_props` section does not lose the term — `individuals` still claims it, so
it is emitted — but it is filed under individuals, which is not what it is. Give it a section.

## Sorting

`sort: alpha` (or `qname_alpha`) orders by qualified name. It is the right choice when the file's
job is to produce small, readable diffs between versions. A section with no `sort:` key is sorted
this way.

`sort: topological` (or `topological_then_alpha`, which is the same) orders parents before children
over `rdfs:subClassOf`, and super-properties before sub-properties over `rdfs:subPropertyOf`. Ties
are broken alphabetically, so the output is deterministic — the same input always produces the same
file, in any process.

Those four values are the whole set, matched regardless of case. Anything else — a typo, the
reasonable-looking `topo`, a number, or a `sort:` key left empty — is refused at exit 2, naming the
profile, the section, the value and the four accepted modes. `order` checks every profile it is
about to write, and every section's `select:` with it, before it reads the source, so a refusal
leaves nothing behind: not even the files of the profiles that were fine.

Every topological section follows both hierarchy predicates at once, whatever it selects. RDFS
gives `rdfs:subClassOf` a class at each end and `rdfs:subPropertyOf` a property at each end, so
neither links a class to a property, and no choice between them is needed. So a section of
properties declared only by an OWL characteristic (`owl:TransitiveProperty` and the like), an
`other_props` or annotation-property section, and a custom selector's section are all ordered by
their hierarchy, and a class that is also declared a property (an OWL Full pun) keeps its place in
both.

### Leading with a branch: `roots`

`roots` names one or more CURIEs whose descendants are emitted first, as contiguous branches, in the
order you list them. Everything else follows topologically.

```bash
rdf-construct order examples/order/library.ttl examples/order/ordering.yml -p anchored
```

The `anchored` profile declares `roots: ["lib:Journal"]`, and the class order becomes:

```
lib:Journal  lib:Work  lib:Article  lib:Book  lib:Anthology
```

against `hierarchy`'s `lib:Work  lib:Article  lib:Book  lib:Anthology  lib:Journal`.

**Roots are resolved against the prefixes the source file declares**, plus `rdf`, `rdfs`, `owl`,
`xsd` and `xml`; never against rdflib's own table. Each may be a CURIE, an IRI in angle brackets
(`<urn:x>`), or a full IRI (`http://…`). A root that is listed twice, or that sits inside an
earlier root's branch, is already placed and changes nothing.

A root can miss, and one configuration shared between ontologies legitimately does: `-p` is
optional, so a run without it applies every profile to the source. So a root that anchors nothing
is **reported on stderr, and the file is still written, at exit 0**. Run the guide's config
against the other example ontology:

```bash
rdf-construct order examples/animal_ontology.ttl examples/order/ordering.yml -p anchored -o out/
```

```
  ⚠ profile 'anchored', section 'classes': 1 root ignored
      lib:Journal — prefix 'lib:' is not declared by this source (declared: ex:, owl:, rdf:, rdfs:, xml:, xsd:)
```

Each root that misses gets one line, for one of four reasons:

| Line | Meaning |
|---|---|
| `org:Person, org:Department — prefix 'org:' is not declared by this source (declared: …)` | The source has no such prefix; roots that share it share the line. Declare it in the source, or this profile is for another ontology. |
| `org:Organization → http://example.org/organisation#Organization — not in this ontology` | The prefix resolved; nothing in the source uses that IRI. Check the spelling. |
| `ies:Element → … — in this ontology, but not selected by this section` | The term is there (an imported parent, say), but not among the subjects the section sorts. |
| `ex:Part → … — already placed by section 'classes'` | An earlier section took the term, so this one never sees it. |

`roots` on a section that is not sorted topologically is ignored and says so (`roots ignored — sort
is 'alpha'`). A `roots` value that is not a list, an entry that is not a string, or one that is
neither a CURIE nor an IRI (`Animal`) is refused at exit 2 before the source is read, so nothing is
written:

```
Error: Nothing was written:
  profile 'p', section 'classes': roots: expected a list of CURIEs or IRIs, such as [ex:Animal]; got 'lib:Journal'
```

## Unclaimed subjects

A profile whose sections do not, between them, claim every subject will drop triples. The
`unclaimed` policy decides what happens then. Set it in `defaults:` for the whole file, or on an
individual profile, which wins:

| Policy | Behaviour |
|---|---|
| `warn` | Emit what was claimed and report the loss on stderr. **The default.** |
| `emit` | Append the unclaimed subjects in a trailing section. Nothing is ever lost. |
| `ignore` | Emit what was claimed, silently. For a profile that filters deliberately. |

The `schema-only` profile omits the individuals section, so it warns:

```bash
rdf-construct order examples/order/library.ttl examples/order/ordering.yml -p schema-only
```

```
Loading examples/order/library.ttl...
Constructing profile: schema-only
  ⚠ profile 'schema-only': 2 subjects claimed by no section — 7 triples dropped.
      lib:GreatExpectations  (lib:Book, owl:NamedIndividual)
      lib:NatureJournal  (lib:Journal, owl:NamedIndividual)
    add a section with `select: individuals`,
    or set `unclaimed: emit` to keep them, or `unclaimed: ignore` if this profile filters deliberately.
  ◇ extract: 49 of 57 source triples written. Stamped <http://example.org/library>:
      owl:versionIRI <http://example.org/library/1.0.0> removed
      prov:wasDerivedFrom <http://example.org/library/1.0.0> added
  ✓ ordered/library-schema-only.ttl
```

The exit code stays 0 — the output is valid and the loss was reported, so a warning is the honest
answer rather than a failure. The `◇` lines are about the file's identity, not the loss: see
[An extract says what it came from](#an-extract-says-what-it-came-from).

This policy exists because of issue #84, where a shipped example dropped 68 triples of an ontology
at exit 0 with nothing said. The distinction it makes is between a **partial ontology**, which is
usually a mistake, and a **different ontology**, which is a deliberate extract. `ignore` is how you
declare the second.

### Blank nodes are never dropped

Blank-node closure is **unconditional and separate from the `unclaimed` policy**. Blank nodes carry
no identity a section could select them by — they belong to the description of whatever references
them — so every blank node reachable from a claimed subject is pulled in whatever the policy says.

This matters more than it sounds. `classes-only` is an extract that keeps 23 of the source's 57
triples and drops `lib:publishes` entirely, yet:

```turtle
lib:Journal
    a owl:Class ;
    rdfs:label "Journal"@en ;
    rdfs:subClassOf
        [
            a owl:Restriction ;
            owl:onProperty lib:publishes ;
            owl:someValuesFrom lib:Article
        ] ,
        lib:Work .
```

The restriction survives whole. Without this, an extract could reduce `rdfs:subClassOf [ … ]` to
`rdfs:subClassOf [ ]` — replacing a real axiom with the tautology `Journal ⊑ ⊤`, which asserts
something the source never said.

The same rule works in the other direction: **a section never claims a blank node that a named term
references.** An `owl:unionOf` used as a property's range is a blank node typed `owl:Class`, but it
belongs to the property. If the profile keeps the property, the union is written inline under it. If
it drops the property, the union goes too, rather than surviving as a free-standing `_:n…` class that
nothing references (issue #280). A blank node that *no* named term references is an axiom in its own
right, an `owl:AllDisjointClasses` for instance, and a section claims it like any other subject:
`individuals` does, so a lossless profile keeps it.

### An extract says what it came from

A profile that writes fewer of the source's triples than it read has written an **extract**, not the
ontology. That is decided from what the run wrote, whatever the `unclaimed` policy says: a `warn`
profile that drops subjects writes an extract as surely as an `ignore` one. An extract keeps its
source's ontology IRI but may not claim to be its source's release, so its header changes in two
ways, and the run says so:

```bash
rdf-construct order examples/order/library.ttl examples/order/ordering.yml -p classes-only
```

```
Loading examples/order/library.ttl...
Constructing profile: classes-only
  ◇ extract: 23 of 57 source triples written. Stamped <http://example.org/library>:
      owl:versionIRI <http://example.org/library/1.0.0> removed
      prov:wasDerivedFrom <http://example.org/library/1.0.0> added
  ✓ ordered/library-classes-only.ttl

Constructed 1 profile(s) in ordered/
```

```turtle
<http://example.org/library>
    a owl:Ontology ;
    owl:versionInfo "1.0.0" ;
    prov:wasDerivedFrom <http://example.org/library/1.0.0> ;
    rdfs:comment "Worked example for the rdf-construct ordering guide."@en ;
    rdfs:label "Library Ontology"@en .

prov:wasDerivedFrom
    a owl:AnnotationProperty .
```

- **`owl:versionIRI` is removed.** It identifies one particular version of an ontology, these exact
  axioms, and an extract is not that version. Two files carrying the same version IRI with different
  content contradict each other.
- **`prov:wasDerivedFrom` is added**, naming the source's version IRI, or its ontology IRI when it
  has none. It is an annotation, so it changes no entailment, and it is declared as an
  `owl:AnnotationProperty` right after the header, because an undeclared one would take the file out
  of OWL 2 DL. A source with several `owl:Ontology` headers gets the same treatment for each: every
  header keeps its own IRI and names its own version.
- **With no `owl:versionIRI`, the stamp names the extract's own IRI.** The extract keeps its source's
  ontology IRI, so `<…> prov:wasDerivedFrom <…>` points at itself. It still tells a reader the file
  is an extract, but not which version it was cut from, so the run says so:
  `prov:wasDerivedFrom <http://example.org/s> added: the source has no owl:versionIRI, so it names
  the ontology's own IRI`.
- **If the source describes `prov:wasDerivedFrom`, that description is written instead**, right
  after the header unless a section claims it. PROV-O itself declares the property an
  `owl:ObjectProperty`, and a property typed both ways is outside OWL 2 DL, so the extract keeps the
  source's type and adds no `owl:AnnotationProperty` of its own. It also means an extract run back
  through the same profile loses nothing, and is written unchanged and unstamped. `order` does not
  resolve `owl:imports`, so it cannot see PROV-O's type when it arrives only through an import (see
  the table below).
- **Everything else stays**: the ontology IRI, `owl:versionInfo`, labels, comments, and every
  `owl:imports`. An extract may no longer need all of its source's imports, and may now need the
  source itself for what it dropped. Working out which is beyond `order`, which keeps the imports
  as they were.

**`unclaimed: ignore` does not silence this.** `ignore` silences the report of what was dropped. It
does not silence a change to what the written file says about itself, so the `◇` lines are printed
under every policy. A profile that loses nothing (every shipped profile except `schema-only` and
`classes-only` here) is the source reordered: its header is copied unchanged and nothing is printed.

A source with no `owl:Ontology` has no identity to claim, so nothing is stamped and the run says
`No owl:Ontology in the source: nothing stamped.` A profile that sets `header: false` says
`The profile omits the header (header: false): nothing stamped.`

## Prefixes

Only prefixes **actually used** by the emitted triples are declared. `classes-only` drops the
datatype properties, so `xsd:` disappears from its header — there is no clutter of unused
declarations (issue #50). `prov:` is there because `classes-only` is an extract and is stamped
(see above):

```turtle
@prefix lib: <http://example.org/library#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
```

The prefixes are the source's own, plus `rdf`, `rdfs`, `owl`, `xsd` and `xml` (issue #239). A
source's `org:`, `dc:` or `skos:` is written as the source declares it, even where rdflib has a
well-known prefix of the same name for another vocabulary. Two consequences:

- A namespace the source uses without declaring a prefix for it, outside those five, is written as
  a full `<IRI>`. Declare the prefix in the source to get CURIEs.
- A source that binds one of the five to another namespace (`@prefix owl: <…>` for something other
  than OWL) has its own renamed, to `owl1:`, so that `owl:` still means OWL.

`roots:` and `predicate_order` CURIEs resolve against the same prefixes.

Declarations use Turtle's `@prefix` form, never SPARQL's `PREFIX` (issue #57). Turtle permits both;
mixing them is what caused that bug, and the rule now is that `order` emits `@prefix` only.

Prefix declarations are emitted in alphabetical order unless the configuration has a top-level
`prefix_order` list. The prefixes it names come first, in its order, then the rest alphabetically
(issue #238). `ordering.yml` has no `prefix_order`; with `prefix_order: [lib, rdfs]` added at the
top, `classes-only` begins:

```turtle
@prefix lib: <http://example.org/library#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
```

A listed prefix the output does not use, or that the source never declares, is skipped without a
message, and a prefix listed twice keeps its first place. Anything but a list of names, such as
`prefix_order: rdf, owl`, is refused at exit 2 before anything is written. The order is
presentation only: it changes no triple. `defaults.preserve_prefix_order`, which earlier configurations set, has been
removed; it never had an effect, and a configuration that still sets it is not refused.

## Hierarchy cycles

A cycle in `rdfs:subClassOf` or `rdfs:subPropertyOf` has defined, deterministic behaviour: the terms
that could be ordered are emitted first, and the members of the cycle follow, alphabetically. No
triple is lost and the run exits 0.

**This is not an error condition.** Mutual `rdfs:subClassOf` between two classes entails
`owl:equivalentClass` — asserting a cycle is an unusual but legitimate way of saying a set of
classes are equivalent. What is true is narrower: there is no parent-before-child order over a set
of mutually subsuming classes, so `order` falls back to alphabetical for those terms.

A cycle can also run through both predicates: two punned terms with `A rdfs:subClassOf B` and
`B rdfs:subPropertyOf A`. Because a section follows both, that is a cycle too, and is written the
same way.

A term that is its own subclass or subproperty — `C rdfs:subClassOf C`, which RDFS inference adds
for every class — is a tautology, not a cycle. It is ignored, and the term is ordered normally.

If you did not intend the cycle, `rdf-construct lint` reports it. `order` does not currently say
anything about it (issue #250).

## What `order` deliberately does not do

- **It is not a reasoner.** No entailments are computed and nothing is materialised. Terms are
  classified by their asserted `rdf:type` triples only, so a class that is only *inferably* a class
  is not claimed by `classes`.
- **It does not rewrite terms.** No IRI, literal, language tag or datatype is changed. Use
  `refactor` to rename and `localise` to manage language tags.
- **It does not change serialisation format.** Turtle in, Turtle out. Use `cast` to convert.
- **It does not give an extract an identity of its own.** An extract keeps its source's ontology
  IRI, loses the source's `owl:versionIRI` and says what it was derived from (see
  [An extract says what it came from](#an-extract-says-what-it-came-from)), but `order` mints no new
  IRI for it and does not decide which `owl:imports` it still needs. If you publish extracts under
  their own names, use `split`, which gives each module an identity, or name them yourself.
- **It does not check that an extract is still self-contained.** `classes-only`'s surviving
  `owl:Restriction` refers to `lib:publishes`, which the extract no longer declares, so the extract is
  outside OWL 2 DL even though the source was not. `prov:wasDerivedFrom` tells a reader where to look
  for the missing declaration; nothing reports it yet (#281, in the table below).

## The founding invariant

`order` never delegates its output to an rdflib serialiser. Every other command in the toolkit that
writes Turtle has to be examined on this point (issue #95); `order` is the reference
implementation. Its output goes through `core/serialiser.py::serialise_turtle()`, which is the
module that exists because rdflib cannot do this.

A practical consequence: if you find `order` producing alphabetical output from a profile that asks
for `topological`, that is a bug, not a fallback to rdflib. Check the `sort:` spelling first — see
below.

## Known limitations

These are open issues, current as of v0.7.0. They are here because a guide that describes intended
behaviour is worse than no guide.

**This table is a maintenance contract: a fix that lands should delete its row in the same PR.** If
it is still growing three releases from now, that is the signal, not the table.

| Issue | Behaviour today |
|---|---|
| [#243](https://github.com/aigora-de/rdf-construct/issues/243) | Eleven keys accepted in profiles and sections are read by nothing: `tie_breaker`, `comment_blocks`, `bnode_strategy`, `anchors`, `after_anchors`, `cluster`, `within_level`, `group_by`, `group_order`, `explicit_group_sequence`, `within_group_tie`. They appear in `examples/order/sample_profile.yml` and `examples/order/ies_profile.yml`, where they make two profiles byte-identical to two others. **`examples/order/ordering.yml`, used throughout this guide, contains only keys that work.** |
| [#247](https://github.com/aigora-de/rdf-construct/issues/247) | A `selectors:` value beginning `FILTER` is matched by prefix only; the expression is never parsed, and such a selector claims every individual regardless of what it says. |
| [#246](https://github.com/aigora-de/rdf-construct/issues/246) | `predicate_order` entries must be written as bare CURIEs. Full IRIs and `<bracketed IRIs>` are silently dropped, though `roots:` accepts all three forms. |
| [#369](https://github.com/aigora-de/rdf-construct/issues/369) | An extract whose source imports PROV-O, rather than describing `prov:wasDerivedFrom` itself, declares the property an `owl:AnnotationProperty`, while PROV-O declares it an `owl:ObjectProperty`. Loaded together with its imports, the extract is outside OWL 2 DL. `order` does not resolve imports, so it cannot tell. |
| [#281](https://github.com/aigora-de/rdf-construct/issues/281) | A filtering profile can drop the declaration of a term that a surviving axiom still uses (`classes-only` drops `lib:publishes` while `lib:Journal`'s restriction refers to it), taking the extract out of OWL 2 DL with no message. |
| [#244](https://github.com/aigora-de/rdf-construct/issues/244) | `examples/order/basic_ordering.py` does not run. Use the [programmatic snippet below](#programmatic-use) instead. |

[#264](https://github.com/aigora-de/rdf-construct/issues/264) tracks all of these, with the order
they should be fixed in.

## Programmatic use

The ordering machinery is importable. This runs from the repository root:

```python
from pathlib import Path

from rdflib import Graph
from rdf_construct.core import (
    OrderingConfig,
    bnode_closure,
    build_section_graph,
    select_subjects,
    serialise_turtle,
    sort_subjects,
)

config = OrderingConfig(Path("examples/order/ordering.yml"))
profile = config.get_profile("hierarchy")

graph = Graph(bind_namespaces="core")
graph.parse("examples/order/library.ttl", format="turtle")

ordered: list = []
seen: set = set()

for section in profile.sections:
    name, cfg = next(iter(section.items()))
    cfg = cfg or {}
    if name == "header":
        from rdflib import RDF
        from rdflib.namespace import OWL
        chosen = list(graph.subjects(RDF.type, OWL.Ontology))
    else:
        chosen = list(select_subjects(graph, cfg.get("select", name), config.selectors))
    chosen = [s for s in chosen if s not in seen]
    for subject in sort_subjects(graph, set(chosen), cfg.get("sort", "qname_alpha"), cfg.get("roots")):
        if subject not in seen:
            ordered.append(subject)
            seen.add(subject)

# Blank nodes belong to whatever references them — pull them in unconditionally.
for node in bnode_closure(graph, ordered):
    ordered.append(node)
    seen.add(node)

serialise_turtle(build_section_graph(graph, ordered), ordered, Path("library-hierarchy.ttl"))
print(f"Wrote library-hierarchy.ttl with {len(ordered)} subjects")
```

```
Wrote library-hierarchy.ttl with 17 subjects
```

Two things worth copying from it: parse with `bind_namespaces="core"`, as `order` does, or
rdflib's well-known prefixes will displace your own (#239); and run `bnode_closure` before
serialising, or a filtering selection can strip the interior of a class expression.

That the snippet is this long is itself a finding rather than a style choice — there is no public
"order this graph with this profile" entry point, so a library user has to re-derive the section
loop, and re-deriving it is how the shipped script came to omit the blank-node closure (#244).
Settling what the package exposes is part of
[#263](https://github.com/aigora-de/rdf-construct/issues/263).

## Starting from the template

`templates/ordering_starter.yml` is a commented starting point with two profiles, `hierarchical` and
`alphabetical`. Copy it and edit:

```bash
cp templates/ordering_starter.yml my-ordering.yml
rdf-construct order examples/order/library.ttl my-ordering.yml -o ordered/
```

Two things to know about that file. Its `selectors:` block writes YAML **lists** where the shipped
examples write strings — both work, because neither is read, but do not take the list form as a
grammar you can extend. And it declares no `unclaimed:` key, so a configuration derived from it gets
the default `warn`, which is what you want while you are still adding sections.

The template is not installed with the package; it lives in the repository.

## Relationship to Other Commands

| Command | Purpose |
|---|---|
| `order` | Reorder Turtle with semantic structure; no format change, no term changes |
| `cast` | Change serialisation format; no semantic processing |
| `refactor` | Rename terms and namespaces |
| `split` | Divide an ontology into modules, each with its own identity |
| `lint` | Check ontology quality, including hierarchy cycles; read-only |
| `diff` | Compare two versions semantically; ordering makes its output easier to read |

A common pairing is `order` before `diff`, or `order` as the last step before committing, so that
version-control diffs show what actually changed rather than what moved.

## See Also

- [CLI Reference](CLI_REFERENCE.md) — Full command documentation
- [Getting Started](GETTING_STARTED.md) — Installation and setup
- [Quick Reference](QUICK_REFERENCE.md) — Cheat sheet
- [Cast Guide](CAST_GUIDE.md) — Format conversion
- [Merge and Split Guide](MERGE_SPLIT_GUIDE.md) — Combining and modularising ontologies
- [Lint Guide](LINT_GUIDE.md) — Quality checks, including `circular-subclass`
