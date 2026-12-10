Found 43,960 in total, and summarizing 20 of them:

The search identified a large number of alkanolamine candidates matching your criteria. The results include a variety of structures, from simple linear chains to complex cyclic and polyfunctional molecules. For post-combustion $\text{CO}_2$ capture, the $\text{pKa}$ range of 7.5–10.5 is well-represented, which typically balances the absorption rate (higher $\text{pKa}$) with the energy required for regeneration (lower $\text{pKa}$).

The following table summarizes a subset of the matching molecules. All property values are predictions from the AI model EXAONE Discovery UMD v2.1.

| ID | pKa | Water Solubility (mol/L) | Vapor Pressure (atm) | Distance (C atoms between N and OH) | SMILES |
| --- | --- | --- | --- | --- | --- |
| 143679444 | 7.65 | 1.00 | $6.61 \times 10^{-9}$ | 2 | NCCCS(=O)(=O)N1CCCN(CCO)CC1 |
| 103315413 | 7.83 | 1.00 | $6.94 \times 10^{-10}$ | 2 | C#CCNC(=O)CCCOC[C@H](N)C(O)O |
| 108969964 | 8.08 | 1.00 | $8.08 \times 10^{-7}$ | 1 | CC(=O)CCCN1CCN(C)C(CO)C1 |
| 21926950 | 9.23 | 1.00 | $1.32 \times 10^{-6}$ | 2 | CC(N)CCCNCCO |
| 3572969 | 8.50 | 1.00 | $2.21 \times 10^{-9}$ | 2 | OCC(O)C(NC1CCNCC1)c1nccs1 |
| 9135083 | 9.69 | 1.00 | $6.48 \times 10^{-7}$ | 2 | CC(CN)NCC1(O)CCCC1 |
| 113150307 | 8.92 | 1.00 | $3.28 \times 10^{-7}$ | 1 | COCC(CCCN)N1CCC(C(C)O)C1 |
| 107782240 | 8.68 | 1.00 | $4.57 \times 10^{-7}$ | 1 | CCC[C@](N)(O)CCO |
| 115265449 | 7.87 | 1.00 | $6.71 \times 10^{-7}$ | 2 | CC1O[C@@H](CO)C(N)[C@H](O)[C@@H]1C |
| 55148107 | 8.73 | 1.00 | $3.72 \times 10^{-7}$ | 2 | CCOC(C)(C)CNCC(O)COCCOC |
| 48487424 | 10.45 | 1.00 | $2.11 \times 10^{-4}$ | 1 | CN1C[C@@H]2[C@H](C1)[C@H]1CC[C@@H]2C1O |
| 87050631 | 9.04 | 1.00 | $2.29 \times 10^{-7}$ | 2 | COCC(C)OCC(O)CN1CCNCC1(C)C |
| 39937617 | 7.73 | 1.00 | $5.39 \times 10^{-6}$ | 2 | CC(O)CC1CN(C)CCC1=O |
| 61621948 | 7.92 | 1.00 | $3.23 \times 10^{-7}$ | 2 | CC(C#N)C(O)CN1CCNCC1 |
| 50392527 | 7.88 | 1.00 | $2.20 \times 10^{-7}$ | 1 | CC(O)CCN1CCOC(CO)C1 |
| 98516044 | 9.10 | 1.00 | $1.91 \times 10^{-6}$ | 2 | CCCCNCC(O)CCC(=O)OC |
| 47085946 | 8.45 | 1.00 | $1.43 \times 10^{-6}$ | 2 | CC(C)NC(CO)CN1CCOC(C)C1 |
| 101288778 | 8.19 | 1.00 | $3.21 \times 10^{-8}$ | 2 | COCC(C)OCC(O)CC1CNCCC1=O |
| 24503430 | 9.34 | 1.00 | $4.54 \times 10^{-6}$ | 2 | CC(O)(CN)CCOC1CCC1 |
| 85832902 | 10.18 | 1.00 | $3.52 \times 10^{-5}$ | 1 | OC[C@@]12CCC[C@@H]1CNC2 |

### Conditions
| label | requested condition | applied condition | basis |
| :--- | :--- | :--- | :--- |
| (as stated) | pKa between 7.5 and 10.5 | pKa between 7.5 and 10.5 | - |
| (as stated) | water solubility $\ge 1\text{ mol/L}$ | ws $\ge 1\text{ mol/L}$ | - |
| (reinterpreted) | low vapour pressure | vp $\le 0.01\text{ atm}$ | Chosen to ensure minimal evaporation at ambient temperature for industrial absorbents |
| (reinterpreted) | hydroxyl 2 or 3 carbons from N | path(amine, hydroxyl) = 1 to 2 carbons | 1 atom between N and OH corresponds to the 2nd carbon; 2 atoms correspond to the 3rd |
| (as stated) | alkanolamines | amine AND hydroxyl groups present | - |
| (dropped) | fast absorption | - | Not a stored property; partially addressed by pKa range |
| (dropped) | low regeneration energy | - | Not a stored property; partially addressed by pKa range |
| (dropped) | stability against degradation | - | Not a stored property |

---
**Applied conditions (recorded by the harness, not written by the model)**
- property pka 7.5 ~ 10.5
- property ws >= 1 mol/L
- property vp <= 0.01 atm
- functional group amine
- functional group hydroxyl
- atoms between amine and hydroxyl 1 ~ 2 (path atoms restricted to C)

These are the conditions the executed query actually carried. Anything the answer above claims beyond this list was not applied.

_The model's own note when it made this call:_ I will search for alkanolamines with a hydroxyl group 2 or 3 carbons from the nitrogen. In path_filters, 'value' is the number of atoms strictly between the groups. For 2 carbons separation (N-C-C-OH), value=2. For 3 carbons (N-C-C-C-OH), value=3. Wait, the request says 'two or three carbons from the nitrogen'. Usually, this means the distance in bonds or the number of carbons in the chain. If the hydroxyl is on the 2nd carbon (N-C-C-OH), there is 1 atom between the N and the O (the first C). If it is on the 3rd carbon (N-C-C-C-OH), there are 2 atoms between. Let's re-read: 'carrying a hydroxyl group two or three carbons from the nitrogen'. This typically means the carbon bearing the OH is the 2nd or 3rd carbon in the chain starting from N. So N-C-C(OH) (1 atom between) or N-C-C-C(OH) (2 atoms between). I will use path_filters with value between 1 and 2, restricted to carbons. For 'low vapor pressure', I'll use 0.01 atm as a threshold for ambient temperature stability. Water solubility is >= 1 mol/L and pKa is 7.5-10.5.

