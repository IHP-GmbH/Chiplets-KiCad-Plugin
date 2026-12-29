# Vendored copies

Files in this plugin that are another repository's bytes, copied in. Each entry names
the upstream revision (a commit, or a release tag where the upstream is not public) and
the sha256 of the copy, and each is gated by a test, so a local
edit fails the suite instead of drifting quietly into a second, diverging original.

Re-vendor with a plain copy of the upstream file. The same commit updates the revision and
sha256 in the copy's SOURCE file, which the gates read the pin from, and in its entry here.
For the reader it also updates the release in its entry and in the heading of its standing
rules, any rule the new copy changed, and, when the release moves, its table of moves.
`tests/test_vendored_copies.py` holds the pin, the release and each rule's value to the
copy. Never edit a vendored file in place: change it upstream and re-vendor. A copy edited locally is no longer a copy, and
what gets edited away first is exactly the property that made it trustworthy.

## chiplet-system-spec

Upstream `git@github.com:IHP-GmbH/chiplet-system-spec.git`. The gates look for a checkout
named `chiplet-spec` beside this repository (clone it under that name), or at
`CHIPLET_SPEC_ROOT`, and skip where there is none, so the suite still runs standalone.
Under a tiered runner (`HCDP_CI`), the gates read the staged chiplet-spec, at whatever
commit it is. A copy passes while its bytes equal that checkout's. So a pin move that
leaves the copied bytes alone needs no commit here, and one that changes them fails
until they are re-vendored.

The reader and the fixture record one source: the commit named in `vendor/chiplet_format_io.SOURCE`,
which their bytes were copied from. A host reads that commit from its checkout's history;
a tiered runner reads the staged commit. The record says where the bytes came from, not
which chiplet-spec they must run with. Each copy keeps its own sha256 and its own
gate, and the two gates below ask different questions. The record names a commit on `dev`, the
release commit `dev` fast-forwards to when it is published, or a commit on a release branch
that is kept and never rebased, squashed or deleted; never the head of a branch that merges,
because a record has to name a commit that survives whatever the merge does.

**`vendor/chiplet_format_io/__init__.py`**
from `reference/python/chiplet_format_io/__init__.py` at commit `a5f6e98e`,
sha256 `5c5d1c7157add27383f52d0cf1b782cce5f33137eeec3928ab3692ef337c07a6`,
reader release 1.48.0.
Gated by `tests/test_vendored_copies.py`. `vendor/chiplet_format_io.SOURCE` states the
same pin in the format gds_to_kicad's copy uses, and the gate checks it too.
Its license is the repository's `LICENSES/Apache-2.0.txt`, the bytes of upstream's
`LICENSES/Apache-2.0.txt` at the same commit (no NOTICE upstream), as gds_to_kicad carries
it. Not gated: re-copy it only if upstream changes it. It sits outside the package directory
because adk-tools' `ci/check_vendored_reader.py` holds every file under a copy to a file of
the reference, and the reference directory carries no license.

What this copy holds the plugin to, at 1.48.0:

- A document of format `1.8` or below reads without the newer-minor warning
  (`ACCEPTED_FORMAT_VERSIONS`). The assembly stamp `SUPPORTED_FORMAT_VERSION` is `1.0`.
  The exporter stamps `1.0`; the finalizer keeps the stamp of the file it re-emits, an
  accepted higher minor included, and raises it to the minor its content needs. A
  technology key this copy does not know takes the design's version (`_format_stamp` in `hyp_to_gds.py`).
- `assembly.units` is closed to `um`, which is what the writer emits.
- A source document (one with a top-level `system` block) is refused unless the caller
  passes `allow_source=True`. The plugin never passes it: every read here is of an
  assembly, including the `--system-chiplet` input, which is the elaborated
  `design.chiplet`.
- An assembly that carries a top-level `unplaced` block is refused. That block belongs to
  a source; the writer emits none.
- A closed-vocabulary member newer than the document's stamp is refused (`MEMBER_SINCE`;
  today only `solder_bump`, since 1.1). The writer emits no `solder_bump` interface.
- A key newer than the document's stamp is refused too (`DESIGN_KEY_SINCE`). The export
  copies one of them, a technology's `package_revision`, since 1.7.
- A die orientation other than `face_up` or `flip_chip` is not refused by the reader. It is carried as
  written, and reported only to a caller that passes `on_warn` (`KNOWN_ORIENTATIONS`); no `.chiplet` load
  here passes one. The plugin refuses such a value itself, against the copy's `KNOWN_ORIENTATIONS`:
  a run with `--update-chiplet-file` refuses it before it writes any layout, sidecar or `.chiplet`.
- The plugin calls neither `split_top_level_keys` nor the root block capture
  (`capture_top_level_blocks`).

Each move of the reader's release since 1.4.0, newest first. Rows up to 2026-11-10 also
record moves of the pin within a release; since then such a move changes only the commit
named above and gets no row. "Frontier identical" means the two readers refuse the same
oracle documents, which
`test_a_reader_whose_answers_changed_moved_more_than_the_patch` checks on every re-vendor;
on those rows the refusal messages were compared too, and match. The corpus is the
line-break and grammar oracle, so that is the frontier it covers.

| date | move | what changed for this plugin |
|---|---|---|
| 2026-12-29 | 1.45.0 to 1.48.0 | The version only. 1.46.0 and 1.47.0 change `ready_die_names` and the description, which this plugin does not vendor. 1.48.0 reads technology package 2.0, in the modules of `vendor/package_rules/`, which have a record of their own below. Oracle bytes unchanged. |
| 2026-12-26 | 1.44.0 to 1.45.0 | The version only: 1.45.0 adds `carrier_device_groups`, which says which nets a carrier device joins for direct current, a module this copy does not hold. Oracle bytes unchanged. |
| 2026-12-25 | 1.43.0 to 1.44.0 | The refusal of a document that still needs its finalizer names the command as it is installed, `hyp-to-gds`. The rest of 1.44.0, two new words for an LVS view, is in a module this copy does not hold. Oracle bytes unchanged. |
| 2026-12-24 | 1.42.0 to 1.43.0 | Format 1.8 (the current of a die, `dies[].power`, and the voltage drop of a rail, `rails[].ir_drop_limit_percent` and `power_rail`): `ACCEPTED_FORMAT_VERSIONS` `1.7` to `1.8`. All three are keys of a source, which the plugin never reads, so no assembly reads differently but one stamped `1.8`, which no longer warns. Oracle bytes unchanged. |
| 2026-12-23 | 1.41.0 to 1.42.0 | The version only: 1.42.0 reads technology package format 1.5, in a module this copy does not hold. Oracle bytes unchanged. |
| 2026-12-23 | 1.40.0 to 1.41.0 | Format 1.7 (an assembly's carrier devices: `device`, `params` and the technology's `package_revision`): `ACCEPTED_FORMAT_VERSIONS` `1.6` to `1.7`. A `carrier_macro` that lacks one of them, or is stamped below 1.7, is now refused by the reader itself. The exporter copies `package_revision` with the design's technologies and then stamps the file `1.7`; it writes neither of the other two. Oracle bytes unchanged. |
| 2026-12-23 | 1.39.0 to 1.40.0 | The version only: 1.40.0 reads technology package format 1.3, in a module this copy does not hold. Oracle bytes unchanged. |
| 2026-12-22 | 1.35.0 to 1.39.0 | The version only: what 1.36.0 to 1.39.0 change lies outside the reader and is not run here. Oracle bytes unchanged. |
| 2026-12-20 | 1.34.0 to 1.35.0 | The version only: 1.35.0 changes the description's `show --json-out`, which nothing here runs. Oracle bytes unchanged. |
| 2026-12-20 | 1.33.0 to 1.34.0 | Format 1.6 (a source's carrier device entries under `system.macros`, and its `requires_reader` root key, never read here): `ACCEPTED_FORMAT_VERSIONS` `1.5` to `1.6`. Every read here refuses a source whole, so a file with entries is refused, never read without them (`tests/test_source_carrier_entries.py`). Oracle bytes unchanged. |
| 2026-12-20 | 1.31.0 to 1.33.0. 1.32.0: the description reads the carrier through the host, a sheet or a table lifts onto an unplaced file, and `technology_package` gains `package_value`. 1.33.0: an empty `Method` or `Thickness_um` on a classic sheet keeps the project file's value for a die drawn from the same folder | Release number only. The changes are in the description package and in `technology_package`, which this plugin neither vendors nor calls. Oracle bytes unchanged. |
| 2026-12-19 | 1.30.0 to 1.31.0, the technology package schema 1.1 (a default attach method, the default adapters, wire-bond profiles and their default, a default top cell) in `technology_package`, whose routing checks move to `technology_package_routing` | Release number only. The plugin reads none of the new members, and both modules are ones this plugin does not vendor. Oracle bytes unchanged. |
| 2026-12-07 | 1.29.0 to 1.30.0, the two die orientations (`KNOWN_ORIENTATIONS`) and a warning on any other | No change in behaviour here: the warning goes only to `on_warn`, which no `.chiplet` load here passes, and nothing new is refused. Oracle bytes unchanged. |
| 2026-12-07 | 1.28.0 to 1.29.0, the saved state's schema (`schemas/saved_state.schema.json`) and its reader in `saved_state` | Release number only. The schema is not read here, and `saved_state` is a module this plugin does not vendor. Oracle bytes unchanged. |
| 2026-12-04 | 1.27.0 to 1.28.0, the die abstract's schema (`schemas/die_abstract.schema.json`) and its names in `ready_die_names` | Release number only. The schema is not read here, and `ready_die_names` is a module this plugin does not vendor. Oracle bytes unchanged. |
| 2026-11-22 | 1.26.0 to 1.27.0, the version 2 content form of a die's build record and contract (`die_content`) | Release number only. The change is in `die_content`, which this plugin does not vendor. Oracle bytes unchanged. |
| 2026-11-20 | 1.24.0 to 1.26.0, a method's pad parameters under their interconnect methods 1.2 names (`technology_package.method_fab_params`), and `die_content`, the content form of a die's build record and contract | Release number only. Both changes are in modules this plugin does not vendor; the plugin applies the pad parameter rule in `carrier_profile.method_fab_params`. Oracle bytes unchanged. |
| 2026-11-20 | 1.23.0 to 1.24.0, the pin list's derived `type` (role and direction) | Release number only. The change is in `pins` and `technology_package`, which this plugin does not vendor. Oracle bytes unchanged. |
| 2026-11-20 | 1.22.0 to 1.23.0, the merge of the routed-geometry schema and reader helper into dev | Release number only. Adds `routed_geometry` (the routed-geometry reader helper, which needs `die_contract`, the schema file and `jsonschema`); this plugin does not vendor it, and reads the routed geometry with its own reader through the shared version policy. Oracle bytes unchanged. |
| 2026-11-10 | pin moved within 1.22.0, off a commit that never reached the published `dev`, onto the `dev` commit with the same tree | None: identical tree, so reader and oracle bytes are unchanged. |
| 2026-11-09 | pin moved within 1.22.0, onto the mount-plane commits that `dev` fast-forwards to | None: mount-plane conformance cases, the description, docs and reader tests only. Reader and oracle bytes unchanged. |
| 2026-11-08 | 1.21.0 to 1.22.0, the merge of the v2026.11 release into dev | Release number only. `technology_package` (the technology package validator) stays unvendored and unread here. Oracle bytes unchanged. |
| 2026-11-06 | pin moved within 1.21.0, onto the v2026.11 release branch | None: the chiplet pad vocabulary's version, under `schemas/`, only. Reader and oracle bytes unchanged. |
| 2026-11-03 | 1.22.0 back to 1.21.0 | Release number only: this release keeps the 1.21.0 pin, so the copy returns to it. Oracle bytes unchanged. |
| 2026-11-01 | 1.21.0 to 1.22.0, a dev commit after the release commit | Release number only. Adds `technology_package` (the technology package validator), which this plugin does not vendor or read. Oracle bytes unchanged. |
| 2026-10-31 | pin moved within 1.21.0 | None: the source elaborator's carrier refusal and its test, under `description/`, only. Reader and oracle bytes unchanged. |
| 2026-10-30 | 1.20.0 to 1.21.0 | Release number only. Adds `sheet_names` (the names a KiCad sheet carries verbatim), which this plugin does not vendor or read. Oracle bytes unchanged. |
| 2026-10-30 | 1.19.0 to 1.20.0, a dev commit after the release commit | Format 1.5 (a rail's routing requirement in the source, never read here): `ACCEPTED_FORMAT_VERSIONS` `1.4` to `1.5`. Oracle bytes unchanged. |
| 2026-10-29 | 1.18.0 to 1.19.0 | Release number only (ihp-sg13cmos5l rows of `ready_die_names`, not vendored). Oracle bytes unchanged. |
| 2026-10-29 | 1.17.0 to 1.18.0 | Format 1.4 (a die's `admission` file in the source, never read here): `ACCEPTED_FORMAT_VERSIONS` `1.3` to `1.4`. Oracle bytes unchanged. |
| 2026-10-29 | pin moved within 1.17.0 | None: the connectivity-form reader, its test and `docs/VERSION_POLICY.md` only. |
| 2026-10-28 | pin moved within 1.17.0 | None: `README.md` and the format and coordinate-frame documents only. |
| 2026-10-28 | pin moved within 1.17.0 | None: `conformance/manifest.yaml` and `conformance/run_conformance.py` only. |
| 2026-10-27 | 1.16.0 to 1.17.0 | Version only. `footprint_ids.py` is added beside the reader; this copy does not import it and the plugin does not vendor it. |
| 2026-10-27 | 1.14.1 to 1.16.0 | Formats 1.2 (a power rail's volts) and 1.3 (the unplaced source): `ACCEPTED_FORMAT_VERSIONS` `1.1` to `1.3`, and an assembly's `unplaced` block is refused. Frontier identical. |
| 2026-10-25 | pin moved within 1.14.1, cut again | None: cut again for its own description tests. |
| 2026-10-24 | pin moved within 1.14.1, cut again | None: cut so its tree cites only published commits. |
| 2026-10-24 | 1.14.0 to 1.14.1 | One message: the source-document refusal names the `chiplet_system_description` package. Frontier identical. |
| 2026-10-19 | 1.13.0 to 1.14.0 | The format 1.1 reader: `assembly.units` closed to `um`, a source document refused without `allow_source`, `ACCEPTED_FORMAT_VERSIONS` `1.0` to `1.1`, `MEMBER_SINCE` refusals. Frontier identical. |
| 2026-10-17 | 1.5.0 to 1.13.0 | Additive: the root block capture API and the version. Frontier identical. |
| 2026-09-05 | 1.4.0 to 1.5.0 | Additive: `split_top_level_keys` and `TopLevelKeys`. |

**`tests/fixtures/top_level_blocks_cases.json`**
from `conformance/fixtures/top_level_blocks_cases.json` at commit `a5f6e98e`,
sha256 `45c37f47f142d88c63dfd3056a3dceba07afe6f2035d25243b7f87f2c37bccd0`,
oracle version 5. Its commit is the reader's pin.
Gated by `tests/test_top_level_block_grammar.py`
(`test_oracle_copy_is_unmodified`, `test_spec_carries_the_oracle_bytes` and
`test_oracle_copy_matches_the_spec_checkout_when_present`),
which also asserts the oracle version it was written against, because a consumer
reading `refused_by` off a version 1 copy gets `None` for every row and tests
nothing while staying green.

The two gates ask different questions on purpose. The reader is held to the bytes it was
copied from. A host reads them at the commit SOURCE records, never the sibling checkout's
current file, because a checkout sitting on a feature branch is not evidence that the copy
drifted. A tiered runner reads them at the staged commit. If its history also holds the
recorded commit, the two must agree. This only partly checks SOURCE: the staged clone is
one commit deep, so its history holds the recorded commit only when that is the staged
commit. The fixture is an oracle: it is also compared against the
checkout's working tree, so when the oracle moves upstream this repo goes red and has to
decide, which is the whole reason the fixture is consumed here instead of transcribed.

**`vendor/package_rules/`**
Four files of `reference/python/chiplet_format_io`, from chiplet-spec `a5f6e98e`:
`technology_package_manifest.py` (the one opening of `technology.json`, for every tool),
`technology_package_version.py` (the versions of a technology package a tool takes, and the
keys it must obey), `technology_package_landings.py` (what a package of 2.x has to state, and
the shapes of a landing) and `technology_package_rules_file.py`, of which the export uses only
the reading that finds a name stated twice; the ADK reads the rules file. Their digests are in `vendor/package_rules.SOURCE`. They are apart
from the reader because `layer_map` loads in the KiCad process, which has no PyYAML, and the
reader needs it; `vendor/package_rules/__init__.py` is this plugin's own and gives them the
four names they take from their package. Gated by `tests/test_vendored_copies.py`, and by
`tests/test_carrier_package.py`, which holds the refusals of both readers equal, word by word.
A key that a later package version adds arrives with the next copy; the export then refuses a
package that states it until the key is used and named in `layer_map.PACKAGE_KEYS`.

**A rule in `layer_map.py`, copied, not a file**
`_unportable` is chiplet-spec's `technology_package._unportable`, at the commit
`vendor/chiplet_format_io.SOURCE` records. That module needs jsonschema, so it cannot be copied
whole. Gated by `tests/test_carrier_package.py`, which runs both on a list of inputs against the
checkout and requires the same answers; when the copied bytes move, the rule is copied again.

## interposer-pnr

**`vendor/round_trip_names.py`**
from `src/interposer_pnr/round_trip_names.py` at release `v2026.11.1`,
sha256 `e7a11170121cc17dcbdefa6ffb0efdf5319c6474950ce2751bcb2ce34e6d1060`.
interposer-pnr's reader of an export report's net names and its rules for reading a
board's carriers against a report (`read_board_carriers`: each carrier's io_pad id, and
whether the board follows a sheet), by which the draft's io_pad ids and nets are named
(`draft_net_names.py`, `writers/chiplet_writer.py`); gds_to_kicad vendors this file too,
so both readers keep one rule. The pin
is also in `vendor/round_trip_names.SOURCE`, in the format gds_to_kicad's copy uses.
This copy reads round_trip version 6, whose record lists its features; a
report names carrier nets by the `sheet` feature, and a feature it does not know is ignored.
Gated by `tests/test_vendored_copies.py`, on the local copy only: no gate here reads
interposer-pnr.
