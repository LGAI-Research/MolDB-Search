# Case studies -- the four reported in the paper (Supplementary Notes 8-11)

One open-ended request per case, each with a reference set of molecules a domain expert would expect to see. Each folder holds the request, the answer, the reasoning trace and logs, the reference set with recovery, and the handling of each requirement.

Cases 1 and 4 ran for two turns: the request as written, then one user correction. **The paper reports the turn-1 figures**, which is what the table below gives; the folders hold the whole record, and the figure after the correction is in each `ABOUT.md`.

| case | folder | turns | reference recovery | within ceiling | returned | session |
|---|---|---:|---:|---:|---:|---:|
| 1. Aqueous amine absorbents for CO2 capture | `cs1_co2_capture_amine/` | 2 | 14/17 | 14/15 | 43,960 | 167.7 s |
| 2. Phase change materials for solar hot-water storage | `cs2_phase_change_material/` | 1 | 11/11 | 11/11 | 62,435 | 195.6 s |
| 3. Low-GWP refrigerant candidates | `cs3_refrigerant/` | 1 | 8/14 | 8/8 | 233 | 97.0 s |
| 4. Diesel blendstocks | `cs4_diesel_blendstock/` | 2 | 14/18 | 14/16 | 234,649 | 211.4 s |

All four runs used the system prompt `b00b85282a84d26b` (92,312 characters), the same one configuration (iv) received in `results-reported-in-the-paper/core-26-benchmark/arm4-agent-cot1/`.

The case studies were run with `chat.harness_extra = {"max_results": 1000000}` on each request; the `search.max_results : 100000` in the header of `logs/devlog.txt` is the configuration-file default, which this per-request value overrides.

The case studies were run against the full annotated database of about 110 million molecules, which belongs to the organisation that produced this work and is not part of this release. Only what identifies the engine is recorded here.
