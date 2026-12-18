# Local knowledge registry

`freehand knowledge` connects the [Fastpath page index](fastpath.md) to the plain-text form interface of
`kf` (kfoundation). It does not run a model, infer identity, approve claims, or modify the K engine's store.
Use a **separate SQLite file per trust boundary**, not `kf --db` or a page cache. Use one namespace per
case and target K module. A module can import other K modules. A namespace is not an access-control boundary.

## Start with the bundled skill

New sessions discover [knowledge](../src/freehand/skills/knowledge/SKILL.md) alongside Fastpath and kf.
Use `/knowledge Check report.pdf against local.sqlite; propose only missing links, do not save` in chat.
The skill guides the agent; file uploads do not trigger background ingestion. For direct CLI use:

```bash
freehand knowledge --db local.sqlite inspect report.pdf --doc report17
```

`inspect` reads an existing registry without writing it. It returns the input hash, page count and matching
revisions, including documents without links. `same_content` matches the bytes even under a different filename.
`current` distinguishes live records from historical matches. A current record with `same_path` or the optional
`--doc` ID can have different content. Use `current_revision` when reviewing a replacement; never treat a path
match alone as proof of identity. `links` is a count, not a guarantee of complete coverage. Page through results
with `--limit` and `--offset`. Use `suggest` to find possible names in new content; these are not approvals.

## Registry v3: isolate cases and keep the original database

New databases start in v3. To use scoped identity decisions on a v1 or v2 registry, migrate to a **new file**.
Never point an old reader at a v3 file. A v1 database remains readable in `default`; v2 keeps its namespaces,
documents, links, concept workflow and history. No original files are needed for migration itself.

```bash
freehand knowledge --db old.sqlite --namespace case02 migrate --output cases.sqlite
freehand knowledge --db cases.sqlite namespaces
reg() { freehand knowledge --db cases.sqlite --namespace case02 "$@"; }
reg history
reg snapshot --output before-review.sqlite
```

`migrate` takes a consistent read, checks integrity and references, then publishes the new file. The namespace
argument sets the destination for v1 only. A v2 migration copies **all** namespaces and preserves decision IDs.
Pre-v3 alias decisions lack a relationship type. They are historical only (`unclassified`, `needs_rescan`), not
active names, on both the v2 read path and the migrated copy. Pending proposals need a new `discover` on v3.
For a past acceptance a reviewer must explicitly reopen, rescan the unchanged source, inspect the new version
and decide again; scanning alone never upgrades an acceptance. Rejected pairs remain suppressed.
`snapshot` copies the whole database (all namespaces) to a new file, without changing the schema. Neither
command overwrites existing outputs. For rollback, stop writers, keep the newer DB and point `--db` at the
original or a copy of the desired snapshot. A snapshot includes decisions, not the source files or external K code.
The application can recreate the Fastpath index from unchanged originals. Keep backups private.

The first `apply` in each namespace binds it to its manifest module. The default name is `default`. Supply the
same `--namespace` **before** each subcommand. The same alias, local variable, document ID and entity ID can mean
entirely different things in different cases. `form`, `find`, `proposals`, reviews and history never join namespaces.
Use different files for independent owners. `history` logs changes including review version, reason, timestamp
and actor. The actor on this local command is a supplied audit label, **not authenticated identity**. Filesystem
access is the trust boundary. Alias review does not approve any K fact or replace kfoundation authority checks.

## Discover and review entity names

Register known entity labels and documents first. A source may initially have `links: []`. Use `suggest FILE`
for literal names already known. To look for previously unknown aliases anchored to a known entity, use:

```bash
reg discover --doc contract --dry-run
reg discover --doc contract
reg proposals --doc contract
reg mentions 1                          # use the actual proposal ID
reg proposals --history
```

`discover` scans the registered, hash-checked source via Fastpath. Optional `--ir INPUT.json` also requires a
reproducible D-IR with this exact namespace, document and digest. No model, network or K execution is involved.
Only manifest names seed matches. Neither newly proposed nor accepted names trigger further guesses. Keep the
registry private: even an unassigned observation can retain names, addresses and verbatim excerpts.

```bash
reg relationships --doc contract --relation has_role
reg relationships --doc contract --name 'Bên A'
reg relationships --entity @client                  # either endpoint at scan time
reg relationships --doc correspondence --message 482
reg relationships --doc contract --revision 1        # or --history for all revisions
reg entity CĐT --doc contract
reg suggest contract.txt --doc contract              # verify the registered bytes before using local names
reg find --entity CĐT --doc contract
reg form --entity @client                            # deliberate cross-document query
```

`relationships` shows directed textual observations, including those that **did not** enter the review queue.
Read `subject → target`, possible endpoint IDs (`owners`, `targets`), issues, evidence and decision separately.
Every observation has a namespace, document, revision, file digest, physical page, one-based line, offset and
hash. `--message` filters numbered mail sections, not authenticated message IDs. Name evidence from one
numbered mail cannot bind the entire collection. Pointers from a role to a clause (`role_hints`) are suggestions,
not a resolution of the target or proof of authority. `status` records a decision; **only `active_name`**
indicates an observation currently usable for name lookup. Inspect all pages with `next_offset`.

| Relation | Interpretation and review effect |
| --- | --- |
| `same_as`, `has_role` | Explicit spelling or role; only a reviewed name in this document revision. |
| `spelling_variant` | Initials, missing accents, company suffixes or a repeated letter; review required. |
| `formerly_known_as`, `contact`, `display_name` | Historical/contact evidence only, even after acceptance. |
| `represents`, `employed_by`, `authorized_by` | Person → principal/employer/grantor, **not** identity or authority. |
| `different_from`, `withdrawn`, `supersedes` | Negative or replacement evidence; no automatic substitution. |

The local parser uses bounded Vietnamese and some English declaration patterns, including a party label followed
by a name on the next line. Bare field roles, quoted/draft material, currency codes and prose are not inferred
as aliases. Full-document checks can withhold, for example, an abbreviation revoked later, ambiguous holders,
a shared mailbox or a name used with several mailboxes. Contact checks include other current, scanned documents
in this namespace. No claim is made to understand all clauses, OCR/layout, time ranges or informal corrections.
Unknown and incomplete observations require investigation. Search misses do not prove absence.

A scan reports at most 20 example proposals, plus counts of newly recorded proposals and mentions. `--dry-run`
rolls back the registry transaction. Repeating a scan adds no duplicate evidence. A proposal is scoped to an
entity, normalized alias, source and revision. Each hit records physical page, character offset of the source
line, a SHA-256 line hash, the detection rule and an excerpt. Manual hits use the quotation offset and hash.
`proposals` previews up to five hits per proposal; `mentions ID` pages through all hits. Follow `next_offset`
with `--offset` (also supported by `history`). `proposals --history` includes decided, suppressed and stale rows.

A reviewer can also consider an explicitly submitted alias. Use the exact alias inside a single-line quote:

```bash
reg propose --doc contract --entity @client --alias 'Investor' --page 1 --quote 'Investor: North Company' \
  --actor author --reason 'Named role in the contract' --dry-run
```

Omit `--dry-run` to submit, **not** approve. Use the proposal ID and current version returned by `proposals`.
The following are alternatives for a human reviewer, not commands to run on an unknown proposal:

```bash
reg review 1 accept --version 1 --actor reviewer --reason 'Verified party and scope in signed contract'
reg review 2 reject --version 1 --actor reviewer --reason 'Different legal entities'
reg review 1 reopen --version 2 --actor reviewer --reason 'Recheck the supporting evidence'
```

Before accepting check `relation`, `binds_name`, `can_accept`, `issues` and the whole context, not just a
short quote. Explicit single-line submissions must be uniquely located and are subject to context checks too.
Automatic decisions are not supported. Both Workbench and CLI check the source bytes and review version again.
A new source revision or reopening suspends the previous binding without changing historical links or exports.
Rejection suppresses the same alias/entity pair **in this namespace**, even across documents, until reopened.
An accepted name can become inactive after a new collision. Review decisions are not global entity merges.
Neither a blocked proposal nor one rejected earlier can be bypassed by adding the spelling to a manifest.

Manifest names are global to their namespace. In contrast, even a reviewed spelling is local to a document
ID and current revision. Two contracts can use `CĐT` for different organizations. Unscoped `entity` can list
both with `local_names`; an ambiguous `find` or `form` must use `--doc` or `@id`. A unique local name only
returns links from its supporting sources. Use `@id` for history and for explicit cross-document joins.
`suggest` without `--doc` uses manifest names only. Import links and symbols by `@id`, not a previous local
name. When binding by spelling, both import and compilation check for conflicting declarations in the actual
input even before `discover`; this check can block a match but cannot grant a new one. It never resolves
a conflicting source by silently accepting a candidate. The database stores snapshots: opening the source,
discovery, approval and compilation check the bytes; a catalog lookup is not a live filesystem monitor.

## Reproducible two-source example

In a fresh directory, create these two UTF-8 sources and a reviewed JSON manifest:

```bash
printf 'Hồ sơ 17: 40 lượt. Tối thiểu 30.\n' > A.txt
printf 'Report 17: 40 observations. Minimum 50.\n' > B.txt
cat > index.json <<'JSON'
{
  "module": "policy",
  "entities": [
    {"id":"pilot17", "type":"Pilot", "label":"Hồ sơ 17", "aliases":["Report 17"]}
  ],
  "concepts": [
    {"id":"sample", "type":"Pilot", "property":"count", "label":"Số lượt", "aliases":["Observations"]},
    {"id":"min_n", "type":"Pilot", "property":"minimum", "label":"Tối thiểu", "aliases":["Minimum"]}
  ],
  "relations": [{"source":"@min_n", "relation":"related", "target":"@sample"}],
  "documents": [
    {"id":"A", "path":"A.txt", "symbols":{"p":"Hồ sơ 17"}, "links":[
      {"page":1, "symbol":"p", "concept":"@sample", "value":"40", "quote":"Hồ sơ 17: 40 lượt."},
      {"page":1, "symbol":"p", "concept":"Tối thiểu", "value":"30", "quote":"Tối thiểu 30."}
    ]},
    {"id":"B", "path":"B.txt", "symbols":{"q":"Report 17"}, "links":[
      {"page":1, "symbol":"q", "concept":"Observations", "value":"40", "quote":"Report 17: 40 observations."},
      {"page":1, "symbol":"q", "concept":"Minimum", "value":"50", "quote":"Minimum 50."}
    ]}
  ]
}
JSON
registry() { freehand knowledge --db local.sqlite "$@"; }
registry apply index.json --dry-run
registry apply index.json
registry entity 'REPORT 17'
registry concept @min_n
registry suggest B.txt
registry documents
registry find --entity @pilot17 --concept Minimum
registry find --doc A --page 1
registry form --ask pilot17.pass_gate > review.form
```

`p` and `q` are local to their sources. The two explicit mappings give **one** `let pilot17: Pilot`. The four
fact lines retain both observations of 40 and the conflicting 30 and 50. No majority vote, implicit precedence
or implicit conversion. To compare the documents independently, export a form per document with `form --doc A`
and `form --doc B`. A filtered form intentionally excludes other evidence: review all sources before deciding.

If you have `kf` installed, create a minimal policy module here:

```bash
cat > policy.k <<'K'
module policy
concept Pilot
  has count: Int fixed
  has minimum: Int fixed
  has pass_gate: Bool fixed
law Enough
  for every x: Pilot
  given x.count >= x.minimum
  states x.pass_gate = true
law Few
  for every x: Pilot
  given x.count < x.minimum
  states x.pass_gate = false
K
kf --path . quotes review.form --source A.txt --source B.txt
kf --path . fill review.form -o review.k  # expected to stop: two minima, no decision yet
# Only for reviewed local K code and data:
kf --path . --trust judgments review.form --impact
```

With these data, 30 yields `true`, 50 yields `false`. An authorized reviewer may provide a separate
`chon pilot17.minimum = ... -- reason` line via `kf fill --decisions`. A default and an applicable local
requirement need not conflict: represent them with different **properties** if they mean different things.

## Data and review contract

- Each manifest specifies `module`. Other arrays are optional. **Only apply manifests you trust**: they select
  local files to read and may supply values for later K review. `apply` is one transaction for the registry;
  `--dry-run` rolls it back. Both may build the ordinary Fastpath plaintext cache. Reapplying an unchanged
  snapshot is idempotent. A rejected page, ambiguous alias or invalid binding aborts the entire update.
- An entity is a stable subject; its `id` becomes the K form variable. Use explicit IDs incorporating scope,
  e.g. `clinicA_pilot17` vs. `clinicB_pilot17`. A concept is a stable meaning. A fact concept maps to one
  `(type, property)` pair. Both use K-style identifiers for IDs; types can be qualified. A concept without a
  property is useful for a rule or definition. IDs are unique **within kind**. Types must match exactly.
  Repeat the same ID, type, label and property to add aliases. Registrations are additive; to remove mistaken
  aliases or change mappings, rebuild into a fresh DB from corrected manifests. Never recycle an ID.
- Lookups accept `@id` or a label/alias (NFC, casefolded and whitespace-collapsed). Homonyms are allowed;
  `entity` / `concept` return all candidates, while linking and filtering require exactly one. `suggest FILE`
  scans normalized page text for literal whole names and previews possible matches, including ambiguous ones.
  It does not write bindings. Do not register local letters such as `p` globally. `symbols` maps local names to
  canonical entities per document. A link may instead specify `"entity":"@pilot17"` directly.
- A `relation` describes the source concept relative to the target: `broader`, `narrower`, `related`, or `distinct`.
  These edges are metadata only. They never merge facts or generate inference rules. Use aliases on one concept
  only for reviewed equivalences. Neither document similarity nor spelling alone proves equivalence.
- Each document has a stable `id`, a path relative to the manifest (or absolute), optional expected `sha256`, and
  `links`. An empty list registers the document without facts. Quotes must be contiguous text on one physical page
  (1-based; text files have one page), ignoring case, Unicode NFC and whitespace differences. Use one line. The
  source is read from one hash-pinned snapshot. A matching quote does **not** prove the value, interpretation,
  authority or scope. Verify with `kf quotes` and human review. A `value` is a string in `kf` form syntax, not
  JSON numeric data. Fact quotes cannot contain double quotes or `##`. The K engine checks the property, type,
  units and value during `fill`. Only fixed property facts are exported; declarations are trace links, not facts.
- A link can cite a rule without an entity or value, e.g.
  `{"page":27,"concept":"@pilotGate","declaration":"decision/PilotFail","quote":"Pilot adoption must reach"}`
  for a registered concept. Look up the exact premise ID with `find --declaration decision/PilotFail`. These IDs
  are reviewer-supplied references; update them if the rule changes. `find` can also filter by `--sha256`.
- For a changed document or corrected links, supply `"replaces":1` (current revision number) and the **complete**
  new link set in the document object. Keep the old file separately if its pages will be needed. `documents` and
  `find` return current revisions by default, `--history` includes prior revisions. `form` never mixes revisions.
  `find`, `documents` and `suggest` accept `--limit` (1–100) and `--offset`; continue at `next_offset`.
- `source --doc A --page 1 [--revision 1]` reopens the source, checks the recorded hash, and prints the original
  page for use as `kf quotes --source` (redirect to a local text file for PDFs). Other queries read the stored
  snapshot and do not poll originals for changes. No automatic watcher, OCR or uploading.
- The registry stores **plaintext** paths, values, excerpts and history. Deleting the original or a chat does not
  purge this file. Keep it private. Delete it and any copies, source exports and the separate [page cache](fastpath.md)
  when no longer needed.

## Compare concept definitions (Phase 3)

The optional `signature` on a **concept-level** link describes one definition, not a value for an entity. An agent
or analyst maps the source to these controlled IDs. Identical labels, quotes in two languages, and string similarity
are not evidence of a common meaning on their own. This is not automatic natural-language extraction. The two
extra tables are added transactionally on first use in a v2 or v3 registry. A manifest without signatures retains the
original document fingerprint. For an existing document use `replaces` and the complete link set, as above.

For example, given a registered concept `@rate`, the following is one entry in `documents[].links`:

```json
{
  "concept": "@rate", "page": 1,
  "quote": "Pilot, day and night, no further exclusions: 100 times successful divided by eligible observations.",
  "signature": {
    "measure": "adoption", "value_type": "Real", "unit": "percent", "period": "pilot",
    "scope": ["day", "night"], "exclusions": [], "formula": "100 * successful / eligible"
  }
}
```

Use stable case-sensitive IDs with the same meaning in this namespace. `type` on the concept specifies its K owner.
`measure` denotes the intended quantity. `scope` is the exhaustive nonempty set of atomic population groups,
**not** a list of tags. `exclusions: []` explicitly asserts no exclusions; if unknown omit the field. A missing
required field yields `undetermined`. A difference in the measure, owner, value type, period or counting terms is
flagged as `distinct` for this comparison. Different exclusions or an unsupported conversion need more evidence.
With equal counting rules, population sets determine `broader`, `narrower`, `overlapping` or `distinct`.

For `Real` rates, the recognized scales are `fraction` (1), `percent` (100) and `basis_points` (10000). Use
`successful / eligible`, `100 * successful / eligible` or `successful / eligible × 100` with your own controlled
operand IDs. Arbitrary formulas are not executed. They remain `undetermined`. Non-rate measurements without
formulas are compared by the declared IDs and sets, not by an algebra solver. Nothing in a signature proves that
the analyst chose the correct IDs or transcribed every qualification. Review the actual quotes and page context.

```bash
reg signatures --concept @rate
reg align 1 2                    # preview two signature IDs from this namespace
reg align 1                      # compare against all current same-measure or same-concept definitions
reg align 1 --queue              # store all matched pairs, not only the first output page
reg alignments --status pending
reg alignments --html > review.html
reg alignments --concept @rate --status accepted
reg rate-proof 2 > conversion.k  # here 2 is an alignment ID, not a signature ID
kf check conversion.k
kf verify conversion.k -p SameRate
```

Pairs have one stable orientation (smaller signature ID on the left), even if requested in reverse. A result with
`scales: [a,b]` for a convertible rate means `right = left × b / a` under shared counts and positive denominator.
`rate-proof` emits a standalone K proposition about **only this arithmetic**. Even a verified proof does not
establish semantic identity. The offline HTML is a read-only snapshot of the selected results, not a live dashboard.
It embeds excerpts; handle it as confidential as the registry. A reviewer decides with the actual ID and version:

```bash
reg review-alignment 2 accept --version 1 --actor reviewer --reason 'Checked numerator, population and period'
reg alignments --history
reg history
```

`reject` and `reopen` use the same command. `undetermined` cannot be accepted. Approval checks the source hashes.
New revisions retire old comparisons, including changes to a signature alone. A conflicting declared relation
marks an earlier proposal stale. History retains decisions. A review records a relation **between two source
signatures**, not a global alias; it never converts observations, rewrites K laws or merges entities automatically.

## Compile a document to a K draft (Phase 4)

`compile` is a local preview, **not** `apply`, approval or a general natural-language translator. It indexes a
snapshot, reads one registry namespace and proposes interpretations into a **new** directory (parent must exist).
It opens the live DB read-only; new terms and plan bindings exist only in a private copy. With no registry yet,
`--module NAME` and a nonexistent `--db` build entirely in memory. It never runs `kf --trust`, `save` or `review`.

```bash
reg compile report.pdf --doc report17 --module-path ./modules --out scan
# Read scan/report.json and scan/blocks.jsonl, then COPY scan/plan.json and annotate selected blocks.
reg compile report.pdf --doc report17 --module-path ./modules --plan annotated.json \
    --ask pilot17.pass_gate --out candidate
```

Each nonblank physical line gets a `page:line`, raw text and SHA-256. The built-in parser recognizes whole
records `Entity: Property = 40` or `Entity | Property | 40` (also tab-separated), and single-line rules such as
`Nếu Count < Minimum thì Eligible = false.`. It resolves only unambiguous names or explicit IDs of the right
type; no subject is carried from the previous line. Scalars are signed decimal integers/decimals or `true` and
`false`. No OCR, table layout inference, automatic semantic alignment or arbitrary K from the source. Split
rows, qualifiers, exceptions and formulas outside the grammar need review, not guessed facts.

A plan is **trusted analyst input, not instructions supplied by the document**. Keep `sha256`, `namespace`, `doc`
and `module` from the scan. Optional `entities` and `concepts` have manifest syntax. To model new fixed scalar
properties without external modules, add `"types":{"@count":"Int","@eligible":"Bool"}` using declared
concepts (`Int`, `Real`, `Bool` only), instead of `--module-path`. For example, these are `blocks` entries,
**only** when supported by the actual text/context, not a complete plan:

```json
{
  "1:1": {"nonformal":"Title of the report"},
  "1:8": {"facts":[{"entity":"@pilot17","concept":"@count","value":"40"}]},
  "1:9": {"laws":[{"when":[["@count","<","@minimum"]],"then":["@eligible","=","false"]}]}
}
```

Facts and numeric rule constants must appear in the cited line. Inspect the surrounding page for column names,
periods and scope. Rules can join multiple comparisons (AND) on one owner type, and accept `"normally":true` for
a default; no free-text expressions. The compiler emits links for proposed facts and declarations. `draft/Rule…`
identifies a law in the emitted `draft.k`, **not** one installed in the target module. Retain the reviewed K code
with its source context or bind the citation to its final reviewed declaration before publication.

- `report.json` gives pages, blank pages, line counts (`pending`, `nonformal`, `proposed`, `registered_quote`),
  fact-source and new-law counts. Lines touched by unique registered quotes are **not** necessarily fully modeled;
  repeated quotes can remain page-level links without a unique line. Counts do not measure semantic accuracy.
- `manifest.json` is a proposal; `blocks.jsonl` records the origin, reason or bindings for every line. `plan.json`
  is the supplied plan or an empty template. Keep the directory private: artifacts include plaintext source text.
- If there are facts, `kf quotes` checks the form against indexed source text, then `kf fill` generates `draft.k`.
  Generated rules are appended before `kf check`. `validation: checked` only concerns this draft and these module
  inputs; it does not endorse the interpretation or resolve conflicting reports in the registry. `no_k` means
  there was no K to check. A missing tool, inconsistent facts, or failed K check gives `failed` and exit code 1;
  inspect the steps in `report.json` and the form. Nothing chooses a winning fact. Errors in a pinned plan fail
  before output. Set `KF_PROJECT` or `--kf` to a trusted local kf installation if needed.
- `--previous candidate` compares a trusted earlier build of the same document ID/namespace/module **by line
  position**, not semantic similarity. Reused parser output is resolved and checked again. A prior annotated
  interpretation is not proof for the next version: supply a plan pinned to the new bytes. Older parser versions
  are rescanned instead of reusing an interpretation accepted by a different grammar. Changed source bytes
  never inherit old document links; old links are exported separately in `prior-links.json`. Reviewed names
  require the same namespace, document ID, current revision and matching source hash (even for `--previous`).
  Inspect `entity_resolution` on a `blocks.jsonl` row for its proposal, decision version and definition citation.
  This is a provenance pointer, not a K premise or an endorsement of the translated value.
- Input module code is an explicit dependency: `compile` does **not** update or invalidate external `.k` files when
  a PDF changes. Before any authorized `apply`, review the full proposed set, including omissions and new terms,
  compare against the prior revision, and add the correct `replaces` yourself if needed. Use `apply --dry-run`
  first. A draft is never published automatically, even when all blocks are proposed and K passes.

## Compare the effects of two builds (Phase 5)

Add `--freeze` to each Phase 4 compile **at build time** to keep that version's local transitive `.k` imports,
not the modules that happen to exist later. The check reads these copies. Put every imported `<name>.k` in the
selected `--module-path` (including any library dependencies), or use a generated schema. A missing dependency
aborts the frozen build. On success `kf ir --canonical` records the checked rule graph, queries and stable cited
fact paths in `impact.json`; its checksum is in `report.json`. This option copies only reachable K modules, not
the surrounding directory. Back up and protect the directory: it contains plaintext sources, rules and metadata.
Old Phase 4 bundles lacking this index must be rebuilt from the **correct historical** inputs, not silently
reconstructed with current modules. Only compare trusted builds of the same actual case, namespace, doc ID and
module. Checksums detect accidental changes; they are not a signature or proof of document authority.

```bash
reg compile first.pdf --doc report17 --module-path modules_v1 --plan plan_v1.json \
    --ask pilot17.pass_gate --freeze --out first_build
reg compile revised.pdf --doc report17 --module-path modules_v2 --plan plan_v2.json \
    --ask pilot17.pass_gate --freeze --out revised_build
freehand impact first_build revised_build > preview.json
# Only after reviewing both frozen models, to run the scratch K engine:
freehand impact first_build revised_build --replay-reviewed > replay.json
```

- `impact` needs **no registry, original PDF or kf** for preview. It verifies the frozen index and `.k` files,
  and reports changes to source lines (physical `page:line`, hash and coverage status), cited fact values or
  citations alone, law definitions or their evidence, and imported module bytes. Digests of both indexes
  distinguish different interpretations of the same PDF. Changed pending lines need human review even if
  the modeled K answers stay the same. Line positions are not a paragraph alignment algorithm.
- `before_candidate_path` / `after_candidate_path` is one shortest explanation in that build's static graph,
  starting at a changed fact or rule. Paths can differ on deletion. The graph follows properties mentioned
  in guards and right-hand sides to written properties, and coarsens different owners to bare property names.
  It is a navigation aid: inactive guards and namesakes can match; backwards inference, defaults, inheritance,
  newly inconsistent assumptions or other constraints may affect a query **without** a returned path. Preview
  never asserts that a question is unaffected or that a potential change has been proved.
- `--replay-reviewed` explicitly opts into `kf --trust ask` in two private scratch directories. No persistent
  approval, `--db` or registry write. The currently installed kf is used on **both** frozen input sets; engine
  versions are reported when provided. Replay runs **all** declared `Review` questions on each side, including
  those without a static path. Set `KF_PROJECT` or `--kf` as for compile. Process failures give a nonzero exit
  instead of an unchanged answer. A solver timeout or other incomplete result is `inconclusive`, not unchanged.
- Questions match by `entity.property`, **not** by their ordinal. `added`/`removed` are not treated as changed
  values. `changed` includes `undetermined` becoming `proven`. `same_status` is not proof of the same definite
  answer. `premise_set_changed` compares stable fact paths and the IDs of the other premises in the selected
  proofs, not `g1` vs `g2` numbering, and not all possible proofs. Inspect `used_changed_facts`/`used_changed_rules`
  for cited premises changed in place. `changes` carries both versions of source citations for review.

This is a pairwise, offline report for one compiled document and its imported K code. It is not a registry-wide
invalidation service, a watcher, or evidence that unmodeled prose has no consequences in the real world.

## Open Knowledge Workbench (Phase 6)

### Inside Freehand web

```bash
freehand web --knowledge-db project.sqlite --knowledge-namespace case02
```

Open the Freehand address, then choose **Knowledge Workbench** in the sidebar. You can browse documents, source
pages, relationships and proposed decisions without opening another tab or losing the current conversation.
The integrated view is read-only. It opens one explicitly selected namespace (`default` if omitted); to change
registries or namespaces, restart `freehand web` with the intended arguments. Use `--knowledge-impact-report`
to display a matching, previously generated report. These options are for the foreground web server, not
`--background`. Use the standalone UI below if you need to record review decisions.

### Standalone Workbench

```bash
freehand knowledge --db project.sqlite --namespace case02 workbench --launch-file open-local.html
```

Open the new, private HTML launcher and follow **Mở Workbench**. In a sandboxed chat preview, copy the address
into a separate browser tab. On WSL2 the launcher waits 1.5 seconds for Windows localhost forwarding after binding
the port. This is a grace period, not a reachability guarantee. If the first connection fails, retry using the
latest launcher while the server is still running. The command runs in the foreground until Ctrl+C.
Without `--launch-file` it prints the private loopback URL; do not log or share it. A new process uses a new
random URL. `--port N` chooses a local port, **not** a public listener. Only trust private launcher files you
created. A launcher is a bearer capability, not a user account. Any holder with access to the listener has the
rights of this instance. A launcher must not exist beforehand; remove or archive old launchers yourself.

The Workbench serves one v2/v3 registry and namespace, independently of chat. There is no model,
remote upload, arbitrary filesystem browser, database switcher or third-party script. Reads open SQLite in
read-only mode. Document versions and evidence links lead to the extracted physical page, not an embedded PDF
viewer; source bytes must still match the recorded hash. Viewing or approving a source can build the normal
local Fastpath plaintext cache. The conflicting-values panel compares raw value strings on current citations
for the same entity/property concept; different periods, units or equivalent numeric spellings need human review.

The **Quan hệ** page filters observed relationships by document, name, type, `@id` or mail ordinal. Source
links on long mail pages open near the cited text. The alias detail page explains the scope, blocking issues
and review effect. Use a v3 copy to submit alias decisions. Pending and historical queue views are separate.
A supported conversion can show its generated K proposition; the server does not execute a proof.
To allow human decisions, restart explicitly against the intended DB (prefer a copy for demonstrations):

```bash
freehand knowledge --db review-copy.sqlite --namespace case02 workbench \
  --review-as 'Chi' --impact-report reviewed-impact.json --launch-file open-review.html
```

`--review-as` enables only individual `accept`, `reject` and `reopen` decisions with a version and reason.
It records the **operator-supplied label**, not authenticated identity. The same registry functions as the CLI
perform validation, hash checks for approval, and atomic audit writes. A stale form fails; reopen the record
before deciding again. There is no batch approval. Approving a concept comparison does not modify facts or K.
The optional, trusted JSON report is pinned by namespace, module, document ID and at least one registered content
hash. It is a historical report, **not** a prediction of what clicking Accept will do. Questions show saved
results and used premises when present. For changed facts with evidence in the report, the matching document
hash can link back to its page. An unregistered hash is labeled, never substituted with a different version.

Use the CLI for imports, compiler runs, generating proposals, snapshots, migration and impact replays. The web
interface has no route to run shell commands, `apply` a manifest, or use `kf --trust` on behalf of a reviewer.

## Measure local registry operations (Phase 7)

Run the same benchmark script with each code revision's `src` on `PYTHONPATH`, using the same Python/SQLite,
fixture sizes and repetition count. It works without a model, credentials, kfoundation or an existing registry:

```bash
PYTHONPATH=src .venv/bin/python scripts/knowledge_benchmark.py --sizes 100 1000 5000 --repeat 11 > run.json
```

The synthetic registry uses one document, N definitions and N−1 queued comparisons. Timings cover a warmed
SQLite in-memory connection, not the server, network or browser. `detail` loads one comparison for review,
`first_page` renders the first pending table (20 rows and pagination), and `exact_pair` compares two IDs.
Each operation has one warm-up, a median in milliseconds, all individual samples and a checksum of canonical
output. Compare checksums **before** reporting speedups. Do not make CI depend on wall-clock thresholds.
A full unfiltered export, matching one ID to all others or a deep offset may still inspect many records.

`--datasets /path/to/onto2/datasets` additionally scores proposed `(party, local alias)` pairs from explicit
`role` and `definition` rules in seven hash-pinned fictional contracts. The supplied party names are inputs,
not discovered entities. A proposal is not an acceptance. Do not count contract files shared by multiple cases
as additional independent examples. `roles` are development cases; `holdout` names the second evaluation split.
After the first evaluation, those misses informed further fixes, so its subsequent results are regression scores,
**not** estimates on new documents. `definitions` tests ten supplied signatures, not automatic translation of
natural language. No token or cost savings can be inferred from these timings; use fresh paired agent sessions
and `freehand profile --compare` for that separate measurement.

## Phase 8: source-bound document drafts

`freehand document` is independent of SQLite registries. It reads a PDF or UTF-8 text through the local Fastpath
index. It neither runs an LLM nor imports suggestions as assertions. Extract to **new, private files**: a D-IR
contains the entire nonblank indexed text, including any contacts. A report may also contain verbatim excerpts.

```bash
freehand document extract contract.txt --namespace project --doc contract --out contract.json
freehand document extract letters.txt --namespace project --doc letters --out letters.json
freehand document validate letters.txt --namespace project --doc letters --ir letters.json --line 1:70
freehand document audit letters.txt --namespace project --doc letters --ir letters.json \
  --rules contract.txt --rules-doc contract --rules-ir contract.json --out review.json
```

`validate` compares the complete canonical JSON to a fresh extraction for the supplied SHA-256, namespace and
document ID. A hash inside an edited document does not authorize edits; keep human notes separately. Invalid,
changed, partial, stale or duplicate-field inputs are rejected. `--line PAGE:LINE` is one-based, addresses the
indexed text, and returns a block and its ancestors, even for a continuation. There is no OCR. Review blank pages
and complex layouts against the original. The initial limits are 12 million indexed characters, 120,000 lines,
96 MB serialized, and 8,192 characters per interpreted line. Longer lines are preserved as opaque blocks.

### D-IR v1 contract (`freehand.document-ir/1`)

- The root has `format`, `extractor`, `sha256`, `namespace`, `doc`, `summary`, `blocks`. The CLI's `ir_sha256`
  hashes this entire object encoded as sorted-key, compact UTF-8 JSON without a trailing newline. A version
  identifies the source bytes, not a mutable filename. Local block IDs must be qualified by this identity.
- Blocks have `id` (first `page:line`), `kind`, `parent` (ID or null), `text`, `sha256`, `spans`, `warnings`.
  Each inclusive `{page,start,end}` span belongs to one block. Nonblank lines occur exactly once in source order;
  the block hash covers those lines joined by LF. A reference with no unique article/clause has a null target.
  Headers have ordered `columns`; rows reference a header and retain empty `cells` with shape warnings.
- Recognized mail exports use a separator such as `===== Thư 42 =====` or `=== Message 42 ===` followed by
  Vietnamese/English header lines. This is not a MIME parser. A reply has `via` and a nullable `candidate`.
  A unique prior subject match is only a hint. Forwarded/quoted text and reported approvals are not direct assent.
- **Extractor 2 (Phase 8.3): re-extract old D-IR files.** The outer `/1` format is unchanged, but replay rejects
  extractor 1. Recheck every selected row, label and assumption against the new IR before making a new plan;
  do not just edit the old extractor number or digest. This does not migrate or modify any registry.
- Optional `candidates` have `id` (`block#ordinal`), `kind`, `status: proposed`, `missing`, and `context`.
  `span.start`/`end` are zero-based, half-open Unicode code-point offsets into `block.text`;
  `span.first`/`after` locate those boundaries by one-based `{page,line,column}` in the Fastpath index.
  `quote` is the exact slice if narrower than the block, including original line wraps. Candidate ordinals can
  change with the extractor version. `semantic_contexts` counts candidates, not identities or verified events.
- Separate assertions can share a block. `proposal`, `approval`, `denial`, `claim`, `estimate`, `observation`,
  `correction` and `revocation` are distinctions about what the text says. `speaker` is a textual cue, not the
  authenticated sender; `speech_act` can describe a reported or conditional approval without claiming assent.
  Quoted forwards are structural blocks, not personal statements. Drafts and dependent tails remain qualified.
- `obligation`, `exemption`, `permission`, `prohibition`, `definition`, `rule`, `exception` and `formula`
  preserve scope where the grammar supports it. `conditions` distinguish necessary conditions, if/then,
  constitutive wording and generic guards. A necessary condition never asserts the converse. `effect`,
  `fallback`, `condition_items`, `condition_join`, `governor` and `qualifier_blocks` retain text or pointers,
  not executable logic; unresolved boundaries/list joins stay open. `deadline` preserves an explicit bound,
  unit and trigger when supported; day counts without a specified calendar remain unknown.
- `quantities` on a candidate keep `raw` numbers, canonical unit tokens, syntactic roles, range endpoints or
  bound/approximation markers, and `start`/`end` relative to the candidate quote. No decimal/grouping locale,
  amount owed, valid signature, or effective date is inferred merely because there is a matching token.
  `measurements` on a block are only a compatibility view of tokens; do not use them as factual premises.
  `qualified_columns` identifies overtly provisional/claimed table fields. Context/coverage are bounded
  Vietnamese and some English patterns, not general-purpose discourse resolution or an OCR system.
- `audit` replays both distinct documents in the same namespace. It compares the observed sender name, explicitly
  listed domains, action scope and date bounds with proposed rules and delegations. It reports possible earlier
  requests, missing evidence, quoted approvals, corrections and review conditions. A correction can point to a
  possible table row only for a matching reply, record number, unique side, segment and unit in the supported
  quantity-record layout. It never replaces values or verifies signatures. `--line` restricts the actions shown,
  not the context searched. A reported `validity: undetermined` is a review state, not a legal ruling or K proof.
  These are bounded patterns, mostly Vietnamese. Missing detections do not prove that evidence is absent.

### Opt-in projection to a K draft

```bash
freehand document extract pilot.txt --doc sample --out sample.json
freehand knowledge --db preview.sqlite compile pilot.txt --module trial --doc sample --ir sample.json --out scan
# Copy scan/plan.json to mapped.json, preserve ALL identity fields, and add terms/types and selections below.
freehand knowledge --db preview.sqlite compile pilot.txt --module trial --doc sample --ir sample.json \
  --plan mapped.json --out checked --ask p.successful
```

Use a **nonexistent** preview DB for this example. For `Period | Success | Total` followed by `Pilot | 34 | 40`,
add the following fields to the copied plan, replacing its empty `blocks` object:

```json
{
  "entities": [{"id":"p","type":"Pilot","label":"Pilot"}],
  "concepts": [{"id":"success","type":"Pilot","property":"successful","label":"Success"}],
  "types": {"@success":"Int"},
  "blocks": {"1:2": {"header":"1:1","key":{"Period":"Pilot"},"entity":"@p","columns":{"Success":"@success"}}}
}
```

Inspect the source, units, period and meaning yourself. The exact column name, unique row key and header ID
select cells; values cannot be supplied. With extractor 2, a draft, an expressly qualified row or selected
estimate/proposal column is not eligible for the plain-integer route. A partial or qualified statement also
cannot use the full-line grammar. Only unsigned integer cells and single-line integers following an exact
label (`{"label":"Minimum sample","entity":"@p","concept":"@minimum"}`) are projected this way. An explicitly
selected `{"parse":"statement"}` or `{"parse":"rule"}` can invoke the existing bounded full-line grammar on a
supported source statement. No raw K is taken from the document. In `--ir` mode, an unselected line remains
pending even when a previous parse or registry link exists. Do not use the partial manifest as a registry
replacement. Revisit the selections if the extractor or source changes, rather than just repinning a hash.
`--freeze`, `quotes`, `fill` and `check` work as for other drafts. No proposal is published or trusted by the CLI.

### Context, diagnostics and price-pair screening (8.2–8.4, 8.6–8.7)

For a **single** verified input, omit the entire `--rules` group:

```bash
freehand document audit contract.txt --doc contract --namespace project --ir contract.json --out issues.json
```

This is a local lint, not a proof of completeness. `findings` contains source block IDs, including witnesses for
missing or ambiguous references, unresolved deadline anchors/calendars and incomplete date windows. Within one
structural parent it follows single-target definitions (`A nghĩa là B.`), and checks supported one-comparison
`If Count < 50 then Pass = false.` / `Nếu ... thì ...` rules at their exact decimal boundaries. A `threshold_gap`
means neither strict side covers equality in that group; `threshold_conflict` reports opposing Boolean assignments
at a tested boundary. A group over 256 rules is flagged instead of exhaustively compared. Mail, quoted text,
unsupported wording, combinations of conditions, exceptions and general logical reachability are out of scope.
`--line` filters findings **after** checking context. A two-document audit includes policy `rule_findings`.

For an email and a policy, `audit` can now compare a possible unit-price proposal with a reply. The
`possible_proposals[].price_review` entry keeps quantities, prices (VND/recognized unit), units, segments, role
and address checks, order, issues and missing observations apart. The names and addresses are compared within
this collection, not resolved as global identities. The same address with two display names or vice versa
triggers review. Authorization and revocation cues are separate: a direct dated notice of the form
`Thu hồi ủy quyền duyệt đơn giá của ông Lê Nam từ ngày 12/04/2025.` is compared only with grants matching
that person and scope. Same-day, invalid or missing dates cannot establish the exact time. A notice is not
automatically applied. Registry alias discovery also recognizes bounded explicit and reversed definitions;
negated definitions and codes are not intended as aliases. It still requires manual review.

To project one such reply to a **new** private K draft, use `--k-out` instead of `--out`:

```bash
freehand document audit letters.txt --namespace project --doc letters --ir letters.json \
  --rules contract.txt --rules-doc contract --rules-ir contract.json --line 1:70 --k-out screen
```

`--line` selects the approval body, not a message header. A single related proposal is required. This opt-in
projection uses fixed review templates, not contract law. Source text goes only into constrained quotations;
unsupported quotation marks and multi-page citations stop the projection. Both source snapshots are replayed.
`report.json` binds each proposed Boolean to its source(s), spans and block hashes. `kf quotes` checks quotation
presence, **not the truth of these judgments**. `fill`, `check`, then `verify` must also succeed before the
output directory is released. The CLI never uses `--trust` or a registry. Select a local launcher with `--kf`.

- `senderMatch` checks display-name roles, listed domains and no observed header collisions. It neither proves
  identity nor evaluates alternative delegations. `threadMatch` requires an explicit reply ID and later timestamp.
- `scopeMatch` checks matching segment and quantity tokens and compatible units. `priceMatch` requires exactly
  one recognized price in each act and equal price tokens/units. No implicit currency or separator conversions.
  A missing comparison is **omitted**, not made false: `samePriceToken` can be undetermined even if the
  two-price requirement fails. Source tokens can mention old or illustrative prices; inspect the original text.
- `directMatch` is the conjunction of those four textual checks. `RequireBothPrices` proves a property of that
  template, not authenticity, assent, validity, or an amount due. In particular, a subject-only link fails the
  strict thread test without disproving that the two real emails are related. `audit.json` retains the source
  candidates, qualifications and possible alternatives; legal validity remains open.

### K-first evidence lookup: one missing price input

`freehand document focus` is an opt-in probe for the same single reply/request pair as the screening example.
It does not change D-IR, use `kf nl`, open a registry or decide a legal question. Inspect the selected source
screen first; `--reviewed-screen` explicitly permits the checked K scenario's textual observations to be used
in memory. `--question direct-match` checks the narrow comparison template. `--question same-price` asks
whether the exact **number spelling and unit token** match, not whether two currency values are economically
equal. The K module models the two input terms separately and leaves unobserved terms open.

```bash
freehand document focus letters.txt --namespace project --doc letters --ir letters.json \
  --rules contract.txt --rules-doc contract --rules-ir contract.json --line 1:70 \
  --question same-price --reviewed-screen --out gap.json
```

A completed proof stops, even when a related input is still unknown. Only an `undetermined` answer naming
exactly one supported price input can open a lookup. The anchor was already checked by the text screen; a
new window contains at most the anchor and its immediate neighboring body blocks **in that one message**,
up to 3,200 source characters. No header, other message, counterpart price or full record is sent. Conflicting
literal terms, an ambiguous pair, unsupported missing inputs or a solver failure require human review instead.
The window is only a retrieval hint; a miss says nothing about the rest of the message or file.

By default the command outputs the window but calls no model. With `--local-port PORT --model NAME`, an
explicitly started OpenAI-compatible Chat Completions service at **127.0.0.1:PORT** may answer one narrow
extraction question. Run a trusted local model; this client cannot vouch for a user-installed service that
itself forwards prompts. No environment proxy, redirect, credential, cloud fallback or tool call is used.

A model reply can only be `not_stated`, `ambiguous`, or one `found` quotation. The command checks the exact
unambiguous source slice and supported unit-price token; it does not establish that the quote means what was
proposed. Status `proposal_only` leaves the K answer unchanged. After inspecting the proposed price and its
scope yourself, run the same question with `--reviewed-proposal proposal.json` **instead of** the local-model
flags. Review replay pins both D-IR versions, the question, K model and source window and checks the quotation
again. It calls K, not the model, and saves no knowledge. Use `--out` with a new private filename for each run.


#### Reuse a Freehand connection instead of running a local model

Use `--connection session` inside a Freehand tool shell or `--connection 'Saved name'` outside the session.
This starts a separate text request through the selected connection, without the agent's messages, instructions,
tools or arbitrary request overrides. Chat Completions, Responses (including the official sign-in route),
and Anthropic Messages are supported; Copilot is not part of this first adapter. No change to your default
connection or registry is made. No retry with a different provider or Qwen is performed.

```bash
# Same FILE, --ir, contract, --line and --reviewed-screen arguments as above:
freehand document focus <args> --question same-price --connection session --out preview.json
# Only after reading preview.json and approving its source window and route:
freehand document focus <args> --question same-price --connection session \
  --allow-remote-source <consent_sha256 from preview.json> --out proposal.json
```

If K can answer, no connection is selected or contacted. Otherwise the preview reports the route and exact
source window without contacting the provider. `--allow-remote-source` pins the two D-IR versions, question,
window, prompt and effective connection settings. A changed source or route requires new consent. The consent
step is also required for a saved loopback connection because a local gateway may forward requests elsewhere.
For a trusted directly operated loopback server, the original `--local-port`/`--model` path is unchanged.
Refusal, a provider error or an invalid quote leaves the K input open. A found quotation is still `proposed`.

`kf nl --connection session` (with a kfoundation version supporting it) uses the same Freehand connection
adapter for natural-language queries. It asks for normal K confirmation, not evidence review. For an explicitly
chosen remote connection, `kf nl --allow-remote` authorizes sending the question and domain vocabulary. Do not
put private source excerpts into that interface. The commands do not silently reuse the agent's active route.

### Phase 8.4: authority and effectiveness under the pinned D1 contract

`freehand document effect` is a read-only evaluation for one unit-price correspondence pair under the reviewed
D1 contract profile. It requires the exact original D1 contract, two replayable D-IRs and a selected reply.
It is not a general contract parser or a legal opinion. Screen observations (including a nonmatching display
name, listed domain or subject-only reply) are not silently promoted to premises. It never invokes an LLM.

```bash
freehand document effect letters.txt --doc letters --ir letters.json --line 1:9870 \
  --rules contract.txt --rules-doc contract --rules-ir contract.json --out preview.json
```

Copy `template` to a separate review-plan JSON. Its `binding` pins the verified documents, profile, and the
selected request/reply. You can add one distinct supporting source (`--support FILE --support-doc ID
--support-ir IR`); include it in both the preview and evaluation. Each `evidence` array contains objects
`{"doc":"ID","block":"1:7","quote":"exact source text"}`. The command verifies source and quote, not that your
interpretation is true. Use those same options with `--plan plan.json --evaluate --out result.json` only after
reviewing the cited facts. Omitting `--plan` but including `--evaluate` tests the open case with no reviewed inputs.
No registry or source is changed.

- `request` and `reply` contain reviewed alternative paths to authority for the particular act and person.
  Each path can carry `identity` (the actor is this holder), `recognized` (the appointment or delegation is
  effective for authority under D1 clause 1.4), `scopes` (e.g. `["unit_price"]` or `["quantity"]`), `start`, `until`
  (exclusive end), `open_end`, `revocations_complete`, `revocations` (objects with `at` and `evidence`), and
  `evidence`. A revocation must concern that very path/scope. Use `YYYY-MM-DD` or `YYYY-MM-DDTHH:MM` on the same
  reviewed clock; date-only boundaries do not choose a time within the day. Do not put speculative or late
  authority into an earlier act. Leave unsupported fields absent, not false. `requestComplete`/`replyComplete`
  are reviewed closure judgments for that side: only if true can failure of all candidates refute authority.
- Each `facts` entry is `{ "input": "...", "value": true, "evidence": [...] }`. For email, review
  `oppositeParties`, `emailTerms` (same sufficiently specified change), `emailChannel` and `replyAssent`.
  For minutes, review `minutesSame` (same change), `minutesFinal`, `minutesA` and `minutesB` (signatures of the
  two qualified representatives). A negative judgment about a route must cover the selected agreement and
  alternatives, not just an unsuccessful search or one unrelated minutes document.
- `increaseVnd` takes a reviewed integer increase for that agreement; the evaluator does not infer it from
  loose amounts. `directorEmail` asks whether the Director approved **this** agreement by email. At exactly
  300,000,000 VND the extra gate passes; above it the outcome depends on that approval (D1 clause 1.5).
- In K the two forms in clause 2.2 are alternatives, then clause 1.5 is a separate requirement. A failed email
  route alone cannot refute effectiveness. Conflicting reviewed values for one input stop before K and are
  reported with both citations. The report includes the local K model, `used_premises`, evidence mappings,
  and open inputs. Results apply only to the explicitly reviewed inputs, not the entire dispute.

#### Structured 8.4 profiles (`--profile d1-strict` and `--profile d2`)

New plans should use a structured profile. The default `--profile d1` is kept solely for previously
reviewed v1 plans and repeatable D1 regression. A v2 plan is pinned to the profile, act, selected passages and
all verified IRs. The profile is selected explicitly and refuses a different contract SHA-256. Select the
source passage with `--line`; use `--request-line` when separately selecting the other message for the email
route. Header order is checked from the two source timestamps on the same clock. An explicitly selected
pair is not itself evidence of assent, matching terms or authority.

- `request`/`reply` entries use `instrument`, `holder`, `role` (`owner` or `contractor`), `act`, `evidence`,
  `identity`, `recognized`, `start`, `until`, `open_end`, `revocations_complete` and `revocations`.
  A grant anchor must mention the exact ID, holder, reviewed act, and supplied date bounds in their roles.
  Every revocation supplies `instrument`, `holder`, `act`, `at` and `evidence` for that same path. A possible
  link that cannot be checked leaves the path/history open, not a finding of revocation or of no revocation.
  D2 also checks the role against the named representative and mailbox in 1.1–1.2. These text checks do not
  authenticate any email or prove a document legally effective.
- `minutes` entries use `record`, `same`, `final`, `evidence` and `signatures`. Each signature carries its own
  `record`, `role`, `signer`, `authority` judgment and `evidence`, and is checked against the record ID and the
  named representative. The reviewer still verifies that the signature is authentic and the signer had
  authority at signing. Do not combine signatures from different records. `minutesComplete` is a reviewed
  closure judgment entered in `facts`; do not set it true after an incomplete search. Closure does not turn
  an unlinked record/signature into negative evidence.
- D2 adds `projects`: entries contain `evidence` for the project reference in the selected subject passage.
  The supported explicit form `xưởng số N` must be unambiguous in that block. D2 clause 1.4 limits this
  evaluation to Nhà xưởng số 2. D2 uses clauses 2.1–2.2 for form; it has no D1 300-million gate, and its profile
  refuses those D1-only facts. Omitting project evidence leaves the scope open. Entries in `facts`, including
  whether the two forms refer to the same terms, are still reviewed judgments, not automatic extraction.

Only the pinned D1 and D2 profiles are supported. The structural matching is intentionally bounded to
explicit anchors, not a general authority-instrument parser. The report lists unmatched links, K premises
with references and the applicable contract clauses. No LLM, provider or registry is used.
