# intm4tm2_pdk

The smallest interposer PDK root an export runs on: the technology package
manifest `libs.tech/adk/technology.json` (the marker of a carrier root), the
stack descriptor its `stack.path` names, `libs.tech/intm4tm2_stack.json`, the
layer sheet its `layer_properties.lyp` names, and the DRC decks' rule values, from which the export draws its vias. Each is
copied verbatim from the OpenIntM4TM2 PDK; the commit that copied it names
the PDK commit it came from. `tests/test_carrier_package.py` holds them to
the sha256 below:

- `libs.tech/adk/technology.json`, sha256
  `c6b69da5b1a8df570f6ebeb309580151915ccb423d3abb05eee5d49d7f9c7603`. It also
  names members this root does not hold (`layer_properties.lyt`, the routing
  variants); a test that needs one of them reads the PDK, not this root.
- `libs.tech/intm4tm2_stack.json` (schema 1.1, which adds `beol.passivation`),
  sha256 `46a5879540ece79cec3267975a29af51d617e81fb77e358dfd5af67452d24117`.
  Its `beol.attachment_surface_z_um` is 10.8103.
- `libs.tech/klayout/tech/drc/rule_decks/interposer_tech_default.json`, sha256
  `3ffe436b68484df57029cc52ef9cbfdd86535f55fd63f8ab11c067663a5d4af2`.
- `libs.tech/klayout/tech/intm4tm2.lyp`, sha256
  `96fe744ba8ed4817a7e79800d68027d4782b649c208d9996b5de4a6fd6c823d8`. It and
  the rule values are the only files under `libs.tech/klayout/`: no cells.

Tests point `INTERPOSER_PDK_ROOT` here so the mount plane and the via rules
are read from a known file, never from whichever interposer PDK the host has,
and so the suite finalizes a `.chiplet` on a runner with no PDK at all. Refresh
it only by copying the PDK's files again: update the sha256 here, and name the
PDK commit they came from in the commit message.
