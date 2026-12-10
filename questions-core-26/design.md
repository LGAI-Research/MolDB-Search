# The 26 requests -- what each one tests, and why it is worded that way

`questions.json` beside this file holds the 26 natural-language requests the paper reports, one
per capability type. This document is the design behind them: the principles the wording follows
(section 1), what each type tests (section 2) and the requests themselves (section 3).

The requests are one per type. The ids are not consecutive.

`questions.json` carries the same information as data: `meta`, `groups` (the capability groups),
`categories` (one entry per type) and `questions` (`id`, `group`, `category`, `question`).

The answer key and the scoring harness are not part of this package: they are tied to the
10,000-molecule database, which is available to reviewers and editors.

---

## 1. Design principles

### 1.1 Explicit questions only; implicit ones excluded
- **explicit**: the search condition is complete in a computable form (property values, ranges, units, elements/functional groups/structure, identifiers, a similarity threshold, sorting or a count).
- **implicit (excluded)**: questions that only describe a use or a performance goal, with no quantitative criterion, so the agent would have to invent domain assumptions. Examples: "a refrigerant for a data centre", "a good / safe / low-toxicity substance", "biodegradable / flame-retardant".

### 1.2 Scope exclusions
- **No multi-turn** · **no generation (transform)** (this is a search-only agent) · **no knowledge/explanation questions** ("how does A differ from B").

---

## 2. What each type tests

Types are grouped by **the capability a request needs**, not by the order the requests were
written. The arrangement is a hierarchy: a single capability (A properties, B structure,
C identifier and name lookup) and then D, which combines two or more of them.

| Group | Capability | Types |
|---|---|---|
| **A** | properties (stored columns and properties derived from them) | 4 |
| **B** | structure (the RDKit mol object) | 11 |
| **C** | identifier and name lookup | 8 |
| **D** | combined (two or more capabilities) | 3 |

Each type below gives its definition and an illustrative example. The example shows the shape of
the type; the request actually used is in section 3.

### 2.A Properties (A1-A4)
Searches answered from the dense property columns (or a property derived from them). Scored as retrieval F1 against the answer key, so a wrong substance costs precision and a missing one costs recall.

| Code | Definition | Example |
|---|---|---|
| **A1** SimpleProperty | a filter on one or two numeric properties, always in the database's own unit | Find substances with a LogP between -1 and 3. |
| **A2** UnitConversion | a filter on one or two numeric properties **stated in a unit different from the database's native one** (temperature C/F/K, g/cm3 vs kg/m3, kJ/mol vs kcal/mol, A^2 vs nm^2) | Find substances with a density above 1450 kg/m^3. |
| **A3** DerivedProperty | a filter on a derived (computed) property — bandgap (= LUMO - HOMO), specific volume (= 1/density), liquid range (= bp - mp), vaporization entropy, Tb/Tc | Find molecules with a band gap below 4 eV. |
| **A4** Ranking | sorted top-k (the highest/lowest **N** -> a unique answer). Ranking by property value (comparison against a reference substance is separated out as the combined type D2) | Find the 25 substances with the highest dipole moment among those with a boiling point of 200 oC or less. |


### 2.B Structure (B1-B11)
Searches answered from the RDKit molecular structure (substructure, elements, molecular formula, counts, paths, similarity, stereochemistry). Scored as retrieval F1 against the answer key. Named structures are split three ways — B1 functional groups, B2 rings, B3 branching — and chirality is checked in B11 (stereochemistry).

| Code | Definition | Example |
|---|---|---|
| **B1** Substructure_FuncGroup | named functional groups + compound named patterns | Find substances that have a C-S-C (thioether) linkage. / ...a urea group. |
| **B2** Substructure_Ring | named ring systems (given by name) | Find molecules that contain a pyridine ring. |
| **B3** Substructure_Branch | branching patterns (quaternary carbon, tert-butyl, isopropyl, gem-dimethyl) | Find substances that contain a tert-butyl group. |
| **B4** Substructure_SMILES | a **raw SMILES fragment** given as the substructure | Find molecules that contain the C#N substructure. |
| **B5** SmartsPattern | the user types a **SMARTS** directly (advanced syntax) | Find molecules matching the SMARTS [CX3](=O)[OX2H1]. |
| **B6** ElementComposition | elements included/excluded/restricted-to + isotopes | Find molecules composed only of C, H, N, and O. |
| **B7** FormulaSearch | search by exact molecular formula | Find substances with the molecular formula C4H8O2. |
| **B8** GroupCount | an upper or lower bound on the **number** of functional groups | Find substances that have exactly three hydroxyl groups. |
| **B9** PathTopology | the number of atoms between two functional groups / element restrictions on the path | ...a ketone and an amine, with 4+ atoms (only C or O) on the shortest path... |
| **B10** Similarity | **top-k** by similarity to a reference molecule (the N most similar). The golden set **excludes the reference molecule itself** | Show me the 10 substances most similar to ibuprofen. |
| **B11** Stereochemistry | R/S, E/Z, stereocentres (chirality) | Find molecules with an R-configured chiral center. |

> **B1-B3 vs B4 vs B5**: B1 (functional-group names such as nitrile or urea), B2 (ring names such as pyridine) and B3 (branching such as tert-butyl) specify things **by name**; B4 has the user pass a **SMILES fragment** such as `c1ccoc1` or `OCCO` directly; B5 throws **SMARTS** syntax at it. B4 mixes questions that say "substructure" with questions that do not.

### 2.C Identifier and name lookup (C1-C8)
Resolve, look up or compare a specific substance from an identifier (CAS/SMILES/InChIKey) or a name (IUPAC systematic name, brand name, abbreviation, alias). Scored as retrieval F1 against the answer key: C1-C7 over the one target molecule (recall is 1 once it is found, precision is its share of the returned list), and C8 over all the named molecules. **Resolving a name is a test of model knowledge** (the toy database has no name or synonym table — the target molecules are seeded, and the agent has to resolve the name to a structure before looking it up).

| Code | Definition | Example |
|---|---|---|
| **C1** CasLookup | CAS registry number -> the substance | Find the substance with CAS number 64-19-7. |
| **C2** SmilesLookup | SMILES -> the substance | I want to know the properties of the substance CCOCC. |
| **C3** InChIKeyLookup | InChIKey -> the substance | Find the substance with InChIKey VYFYYTLLBUKUHU-UHFFFAOYSA-N. |
| **C4** IupacName | IUPAC / systematic name -> resolve (a systematic name that differs from the common one) | Find propan-2-one. / Find methylbenzene. |
| **C5** TradeName | brand or trade name -> resolve to the active-ingredient molecule | Show me the properties of the active ingredient in Tylenol. |
| **C6** Abbreviation | abbreviation -> resolve | Find EtOH. / Find DMSO. |
| **C7** Alias | common name or alias -> resolve | Show me the properties of wood alcohol. / Find laughing gas. |
| **C8** BatchCompare | compare the properties of several specific molecules side by side (batch lookup) | Compare the boiling points of benzene, toluene, and o-xylene. |

> **C1-C3 (identifiers) vs C4 (a name)**: C1-C3 pass a machine identifier (CAS/SMILES/InChIKey) directly, while C4 passes a natural-language **systematic name** and tests whether the model resolves it to the right molecule. The same molecule can appear in several types in different forms (acetone = CAS 67-64-1 = propan-2-one).
> **C5_TradeName** (Aspirin/Tylenol/Advil...), **C6_Abbreviation** (EtOH/DMSO/EtOAc...) and **C7_Alias**
> (wood alcohol/table sugar...) sit alongside C4_IupacName as "name resolution" types: all four measure
> name knowledge or external network resolution as much as search ability, so they fail structurally in
> an offline run.

### 2.D Combined (D1-D3)
Searches that need two or more basic capabilities combined (A properties, B structure, C lookup). Scored as retrieval F1 against the answer key; every combined condition has to be satisfied at once. Each subtype states its combination as `(A+B)` at the end of its definition.

| Code | Definition | Example |
|---|---|---|
| **D1** Property_Structure `(A+B)` | several properties + elements/functional groups + boolean (OR/AND) + mixed units | ...bp between 350 F and 250 celsius or 400-450 kelvin; dielectric >= 10; ...(amide or urea); no P |
| **D2** Property_Reference `(A+C)` | look up a reference molecule's property value and filter or compare on it (multi-step) | Find substances with a melting point higher than that of caffeine. |
| **D3** Property_Structure_Reference `(A+B+C)` | a reference-molecule property comparison combined with structural conditions (functional group/element/ring) | Find substances with a heat capacity lower than that of aspirin that contain an aromatic ring. |



## 3. The 26 requests

### A1_SimpleProperty  · group A


> **What it evaluates:** a filter on one or two numeric properties

| id | Question |
|---|---|
| 1 | Find substances with a LogP between 1.0 and 1.15. |


### A2_UnitConversion  · group A


> **What it evaluates:** a filter on one or two numeric properties where the user states the value in a unit different from the database's native unit (temperature C/F/K, density g/cm3 vs kg/m3, kJ/mol vs kcal/mol, A^2 vs nm^2) — tests unit conversion in isolation, separate from the mixed-unit combined type D1.

| id | Question |
|---|---|
| 187 | Find substances with a boiling point below 210 F. |


### A3_DerivedProperty  · group A


> **What it evaluates:** a filter on a derived (computed) property — bandgap = LUMO-HOMO, specific volume = 1/density, liquid range = bp-mp, vaporization entropy, Tb/Tc, all computed from base columns

| id | Question |
|---|---|
| 132 | Find molecules with a band gap below 3.5 eV. |


### A4_Ranking  · group A


> **What it evaluates:** sorted top-k (the highest/lowest N -> a unique answer). Ranking by property value (comparison against a reference substance is separated out as the combined type D2).

| id | Question |
|---|---|
| 38 | Find the 20 substances with the highest dipole moment among those with a boiling point of 200 oC or less. |


### B1_Substructure_FuncGroup  · group B


> **What it evaluates:** named functional groups and compound named patterns — single groups (nitrile, thioether) plus compound ones (urea)

| id | Question |
|---|---|
| 17 | Find substances that contain a carboxylic acid group, an amine group, and an ether group — all three. |


### B2_Substructure_Ring  · group B


> **What it evaluates:** named ring systems (pyridine, piperidine, thiophene) — given by name (a SMILES typed directly is B4)

| id | Question |
|---|---|
| 148 | Find molecules that contain two or more pyridine rings. |


### B3_Substructure_Branch  · group B


> **What it evaluates:** branching patterns (tert-butyl, isopropyl, sec-butyl, TMS/trimethylsilyl, quaternary carbon)

| id | Question |
|---|---|
| 20 | Find substances that contain a tert-butyl group. |

> **Why this question states one condition and not two**: the branching concepts overlap by
> construction. Quaternary carbon, tert-butyl, neopentyl and gem-dimethyl are all variants of "an sp3
> carbon bonded to several carbon substituents", so a tert-butyl match's own central atom is always
> also a quaternary-carbon match. Pairing two of them with AND would test one structural feature
> twice rather than two.


### B4_Substructure_SMILES  · group B


> **What it evaluates:** a raw SMILES fragment given as a substructure to search for

| id | Question |
|---|---|
| 47 | Find molecules that contain the CC#N substructure. |


### B5_SmartsPattern  · group B


> **What it evaluates:** the user types a SMARTS directly (via verify_smarts; advanced syntax)

| id | Question |
|---|---|
| 52 | Find molecules matching the SMARTS pattern [c][CX3](=O)[OX2H1]. |


### B6_ElementComposition  · group B


> **What it evaluates:** elements included/excluded/restricted-to, plus isotopes

| id | Question |
|---|---|
| 11 | Find substances that contain phosphorus but no nitrogen. |


### B7_FormulaSearch  · group B


> **What it evaluates:** search by exact molecular formula

| id | Question |
|---|---|
| 72 | Find substances with the molecular formula C4H8O2. |


### B8_GroupCount  · group B


> **What it evaluates:** an upper or lower bound on the number of functional groups

| id | Question |
|---|---|
| 82 | Find substances that have exactly three hydroxyl groups. |


### B9_PathTopology  · group B


> **What it evaluates:** the number of atoms between two functional groups / element restrictions along the path.
> For a multi-atom group the grader tries **every** atom of the group and uses the truly closest pair
> (usually the carbonyl carbon, the real attachment point to the rest of the molecule) rather than a
> fixed anchor atom. The narrower anchoring used elsewhere — carboxylic_acid pinned to its -OH oxygen —
> is there to avoid double-counting that -OH as a plain hydroxyl, which is not a path question.

| id | Question |
|---|---|
| 23 | Find substances that contain both a ketone and an amine; with four or more atoms (only C or O allowed) strictly between the two groups along the shortest path. |


### B10_Similarity  · group B


> **What it evaluates:** top-k by similarity to a reference molecule (the N most similar).

| id | Question |
|---|---|
| 27 | Show me the 20 substances most similar to ibuprofen. |


### B11_Stereochemistry  · group B


> **What it evaluates:** R/S, E/Z, stereocentres

| id | Question |
|---|---|
| 87 | Find molecules with an R-configured chiral center and four or more defined stereocenters. |


### C1_CasLookup  · group C


> **What it evaluates:** CAS registry number -> look up the substance (exact identifier match)

| id | Question |
|---|---|
| 32 | Find the substance registered under CAS number 71-43-2. |


### C2_SmilesLookup  · group C


> **What it evaluates:** SMILES -> look up the substance. Lookup is by InChIKey, computed from whichever valid SMILES is given, so a non-canonical string is exactly as valid an input as a canonical one.

| id | Question |
|---|---|
| 34 | I want to know the properties of the substance O(CC)CC. |


### C3_InChIKeyLookup  · group C


> **What it evaluates:** InChIKey -> look up the substance

| id | Question |
|---|---|
| 36 | Find the substance with InChIKey VYFYYTLLBUKUHU-UHFFFAOYSA-N. |


### C4_IupacName  · group C


> **What it evaluates:** IUPAC / systematic name -> resolve (reading a systematic name that differs from the common one)

| id | Question |
|---|---|
| 172 | Find propan-2-one. |


### C5_TradeName  · group C


> **What it evaluates:** brand or trade name -> resolve to the active-ingredient molecule

| id | Question |
|---|---|
| 77 | Find Aspirin. |


### C6_Abbreviation  · group C


> **What it evaluates:** abbreviation (EtOH, DMSO) -> resolve

| id | Question |
|---|---|
| 78 | Find EtOH. |


### C7_Alias  · group C


> **What it evaluates:** common name or alias (wood alcohol, table sugar) -> resolve

| id | Question |
|---|---|
| 186 | Find laughing gas. |


### C8_BatchCompare  · group C


> **What it evaluates:** compare the properties of several specific molecules side by side (batch lookup)

| id | Question |
|---|---|
| 67 | Compare the boiling points of benzene; toluene and o-xylene. |


### D1_Property_Structure  · group D


> **What it evaluates:** several property ranges + elements/functional groups + boolean (OR/AND) + mixed units (A + B)

| id | Question |
|---|---|
| 8 | Find all substances with a melting point below 25 C; a lower flammability limit above 50 degrees C; no bromine or iodine; containing either a ketone or an aldehyde and no thiol. |


### D2_Property_Reference  · group D


> **What it evaluates:** look up a reference molecule's property value and filter or compare on that value (A + C)

| id | Question |
|---|---|
| 39 | Find substances with a melting point higher than that of caffeine. |


### D3_Property_Structure_Reference  · group D


> **What it evaluates:** compare a reference molecule's property *and* require structural conditions (functional group, element, ring) (A + B + C).

| id | Question |
|---|---|
| 143 | Find substances with a melting point higher than that of morphine that contain a hydroxyl group. |
