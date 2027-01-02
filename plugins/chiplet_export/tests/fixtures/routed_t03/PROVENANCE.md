# Provenance

The oracle was first computed in a container of the adk-tools image
`sha256:f608643e3ed84d945992d921ab951d9ccb2e556524ddeffdeb38d32ed00124d9`, with pcbnew 9.99.0-unknown and Python 3.12.3, from the
plugin at commit `96ef01410450b94dd7951e0d25e887d9fa205105` (its board-path code unchanged from its parent):

    python3 -B make_oracle.py compute --out oracle --report-pair <the unmasked export.json>

A second compute gave the same bytes. `--report-pair` checks that the masked
`inputs/export.json` gives the same oracle as the report the run wrote, whose
sha256 was `6b89739002d5d8c7c69fc46a0331e0ab12b16e757f416bc77ad4ee4f3796afbf`.

The two pin lists were computed again when the sidecar began to keep each
pin's role and direction, in the same image, from the plugin at commit
`725d415457b23810bbfdd41d166f18b8c3dad336` with one file changed:
`plugins/chiplet_export/pad_domains.py` was blob
`2c675686d1afa9e20bd862e9cc91365837e208b3`. The run used the same command but no `--report-pair`: the pin lists are written from
the board alone and never read the report, and `inputs/export.json` is
unchanged. A second compute gave the same bytes. The other five outputs came
out byte for byte as before, so the pair check above still covers them, and
the two pin lists differ from the first run's only by the added `role` and
`direction` keys. `oracle/run.json` is this second run's record; it hashes
every file under `inputs/`, so it also lists the five files added after the
first run, which the compute does not read.

The .chiplet was computed again when it began to name the method the board
gives each die, `cupillar_opt1`, where the writer had put `cupillar_opt2` for
every die. Image `sha256:381edc37bc6c527facd76668288419b5db1cabce2eea49e33dd385b8b768da90`,
plugin at commit `08219098959a2b42957d85176f0ea5f6fa5e44d7`, no `--report-pair`.
Only its two `connection` lines moved; the other outputs came out as before,
and `oracle/run.json` moved by the .chiplet's digest alone.

Inputs (sha256):

- `inputs/cf_typical_03_from_schematic.draft.kicad_pcb` `3e6e7d1d17c1a30f753c955041432d4c447c1a00bfc43291c270ed3b1ca29d90`
- `inputs/cf_typical_03_from_schematic.draft.kicad_pro` `3d935116ee350e53de2a5f05499439acfa4362997fb68b8ff4a63160d15e3ac7`
- `inputs/design.chiplet` `2ed1382f6452d556bb21c304d6fe3f9fad8cc1effd535c1276c4e4711f61da03`
- `inputs/export.json` `c78f5860605b2bce39eaf222c5344c3382113909963075044bf782230c037d58`
- `inputs/pins/PAD_FRAME_L.pins.json` `34d940dba99bc4a3c6ed0ff4f1a4fe01900f611021576926c6c859f597c192ed`
- `inputs/pins/PAD_FRAME_R.pins.json` `645c1740a0da1735ee1c65e9da06e4670968601e91b3c71b81ca11a899a8b838`

Outputs, `oracle/` (sha256):

- `U1_pins.json` `82dcc2474ecf7378f65dbbc9ad2134d53f455820f0e09e42079655eead97c389`
- `U2_pins.json` `ac17eb645cfbfd00dc4cc4114913e7744a721b9f749b1eb8d6990eff996c9981`
- `cf_typical_03_from_schematic.draft.chiplet` `de540567fd5bff78aff6109859b896476c831d8a0569647287dcce8eb4cc7407`
- `counts.json` `3f212a8c037517194c36ae9d3f28aa9b74445ed57b3449756ad82535ad14f3ce`
- `die_connections.json` `19872c2ac55430dfc80fb29ea3eb3c4279beb629cf1f87de2b9dbe94bb488f00`
- `die_thicknesses.json` `350fab2b648b9e871ef2ef1addb3a34555601e45a0598b25b57726d5d15c6006`
- `io_pads.json` `c1ad87ada319aa43b69e4b7534581fdc4ccb4bb897cced285a8edbc0c0399a06`

`inputs/routed-geometry.json` and `inputs/routed-io-pads.json` are what the
interposer-pnr routed geometry writer (commit
`2eb026ae9dcc086b538574a82791fb69d3d9ac6c`) wrote from its own copy of this
run, `tests/data/routed_geometry_typical_03`, with the arguments its tests use
(`--layout U1=../../dies/PAD_FRAME_L/layout.gds`, the same for U2,
`--board-relative-layout`). The io_pads manifest is unchanged, sha256
`b35b256a4470812360da3959738ca32e587eaedd94ff9975ccfd1ab3be8e8ff0`. The
document, as written (sha256
`83aa669b6a4ec49ee273da47c7131371e51a4d8777cb755e6dcaa0c5a7fc90ad`), had two
changes, digests untouched:

- the absolute folder of that copy became `<RUN>` (in `inputs.pins` and
  `inputs.form`, which the export does not read);
- each `devices[].layout.path` became the GDS_FILE text this board gives the
  die, `../../../../dies/...`, as the flow passes it with `--layout`. The
  writer's copy keeps its layouts two folders up.

Result: sha256 `41cc95805d4c27311fb31cb915a6f02c33b54f2ab8bc00c11435ab896faaefb4`.

The one normalising rule: the absolute folder of `inputs/` at run time becomes
`<RUN>` in the oracle files. On this run it matched nothing.

The die layouts are in `dies/`, copied from interposer-pnr's
`tests/data/routed_geometry_typical_03/dies` (commit `2eb026ae9dcc086b538574a82791fb69d3d9ac6c`):
`dies/PAD_FRAME_L/layout.gds` `36aa050b9898a580b7e18cd65d73aaa890e5ef951d5d09b1fb6da313e5863dd4` and `dies/PAD_FRAME_R/layout.gds` `3ba2845013c5475411298a6016db49c6db4c663b0fe25229747e8e44bfb8d3d9`, the
sha256 the routed geometry binds and `inputs/export.json` records. The board
names them `../../../../dies/PAD_FRAME_L/layout.gds` and
`../../../../dies/PAD_FRAME_R/layout.gds`; tests that read them stage the
document four folders below a copy of `dies/`.

`inputs/board-path.hyp` is the board path's .hyp from the sealed typical_03
golden run, `goldens/out/export/cf_typical_03_from_schematic.draft.hyp`,
copied byte for byte: sha256 `68119e97df4db9bd48ade14eee98a60889e04cb48d81664291c7f8c467a3d5ac`, the digest the seal
lists for it. It is the oracle of the routed model test: the worker's
HYPParser reads it, and the routed geometry must give the same model. Its
`{BOARD}` header and `GDS_FILE` paths are the container's; the test resolves
a `GDS_FILE` against the staged document's folder and compares layouts by
sha256, never by path text.

`inputs/board-path.chiplet` is the finalized .chiplet of the same golden run,
`goldens/out/export/cf_typical_03_from_schematic.draft.chiplet`, copied byte
for byte: sha256 `706b10aaf6d51d1d3ab6cb374efc700a8b56971eec8e0da050acb1579efe54da`, the digest the seal
lists for it. The routed finalize test compares its dies' positions and
anchors and its interposer io pads with what the routed path writes.

`inputs/board-path.worker.log` is the worker's output in the same golden
run: lines 15 to 140 of its run log,
`goldens/out/export/logs/20261119_205013_cf_typical_03_from_schematic.draft.log`
(sha256 `f11d15436b6203ae3ae8bf63c94daff07e6a88fc56ae13f1044c72862ec3a0f7`, the digest the seal lists for it), from the line after
the worker's command to the worker's last line, `Seal ring: carried into the
complete GDS`; sha256 `7abc0ce3a3bf5b96f2deddbdebeda723031d5df4c8b588cc257597eb009ab9ff`. Its paths are the container's. The
one-body test replays it as the worker's stdout on both sources.
