# Third-party code/data notice — AccFG

This folder vendors the actual **algorithm code** of AccFG (not just its SMARTS data), so that
golden-set generation runs the same overlap-resolution logic AccFG itself uses, rather than a
reimplementation of it.

- Project: **AccFG** — https://github.com/xuanliugit/AccFG
- Paper: Liu, X., Swaminathan, S., Zubarev, D. *et al.* "AccFG: Accurate Functional Group
  Extraction and Molecular Structure Comparison." *J. Chem. Inf. Model.* (2025).
- License: **MIT License** (`LICENSE`, copied verbatim as required by the MIT terms)
- Downloaded: 2026-08-07, from the `main` branch, commit at that date.

Files, and what (if anything) was changed from upstream `accfg/`:

- `main.py` — the `AccFG` class (naive SMARTS match + graph-based overlap resolution). **One
  change from upstream**: the `PROJECT_DIR`/csv-path lines were adjusted so the class loads
  `fgs_common.csv`/`fgs_heterocycle.csv` from this same directory (upstream expects a
  `<repo-root>/accfg/fgs_*.csv` layout; here everything lives together). No other line was
  touched — the matching and overlap-resolution logic is byte-identical to upstream.
- `fgs_common.csv`, `fgs_heterocycle.csv` — unmodified original data.

The module that calls it maps AccFG's catalogue names onto this project's group names through its
own `ACCFG_GROUP_MAP`, which is the single source for that correspondence. A few group names have
no AccFG counterpart -- AccFG's vocabulary is heteroatom-functional-group-centric, with no generic
"any aromatic atom" or "carbon bonded to four carbons" test -- and keep hand-written SMARTS there
instead.
