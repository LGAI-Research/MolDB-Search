Found 44,026 in total, and summarizing 20 of them:

Following the corrected structural requirement, the search identified alkanolamines where the hydroxyl group is located two or three carbons from the nitrogen (interpreted as 2 or 3 carbon atoms separating the nitrogen and oxygen atoms). This structural arrangement is common in various industrial and specialty amines used for gas scrubbing.

The following table summarizes a subset of the matching molecules. All property values are predictions from the AI model EXAONE Discovery UMD v2.1.

| ID | pKa | Water Solubility (mol/L) | Vapor Pressure (atm) | Distance (C atoms between N and OH) | SMILES |
| --- | --- | --- | --- | --- | --- |
| 43760247 | 7.73 | 1.00 | $2.94 \times 10^{-11}$ | 3 | NCCN(O)C(=O)N[C@H]1C[C@@H](O)C(O[C@H]2OC(CN)=CC[C@H]2N=C(N)N)[C@@H](N)C1 |
| 143679444 | 7.65 | 1.00 | $6.61 \times 10^{-9}$ | 2 | NCCCS(=O)(=O)N1CCCN(CCO)CC1 |
| 103315413 | 7.83 | 1.00 | $6.94 \times 10^{-10}$ | 2 | C#CCNC(=O)CCCOC[C@H](N)C(O)O |
| 21926950 | 9.23 | 1.00 | $1.32 \times 10^{-6}$ | 2 | CC(N)CCCNCCO |
| 3572969 | 8.50 | 1.00 | $2.21 \times 10^{-9}$ | 2 | OCC(O)C(NC1CCNCC1)c1nccs1 |
| 9135083 | 9.69 | 1.00 | $6.48 \times 10^{-7}$ | 2 | CC(CN)NCC1(O)CCCC1 |
| 115265449 | 7.87 | 1.00 | $6.71 \times 10^{-7}$ | 2 | CC1O[C@@H](CO)C(N)[C@H](O)[C@@H]1C |
| 55148107 | 8.73 | 1.00 | $3.72 \times 10^{-7}$ | 2 | CCOC(C)(C)CNCC(O)COCCOC |
| 87050631 | 9.04 | 1.00 | $2.29 \times 10^{-7}$ | 2 | COCC(C)OCC(O)CN1CCNCC1(C)C |
| 39937617 | 7.73 | 1.00 | $5.39 \times 10^{-6}$ | 2 | CC(O)CC1CN(C)CCC1=O |
| 61621948 | 7.92 | 1.00 | $3.23 \times 10^{-7}$ | 2 | CC(C#N)C(O)CN1CCNCC1 |
| 98516044 | 9.10 | 1.00 | $1.91 \times 10^{-6}$ | 2 | CCCCNCC(O)CCC(=O)OC |
| 47085946 | 8.45 | 1.00 | $1.43 \times 10^{-6}$ | 2 | CC(C)NC(CO)CN1CCOC(C)C1 |
| 101288778 | 8.19 | 1.00 | $3.21 \times 10^{-8}$ | 2 | COCC(C)OCC(O)CC1CNCCC1=O |
| 24503430 | 9.34 | 1.00 | $4.54 \times 10^{-6}$ | 2 | CC(O)(CN)CCOC1CCC1 |
| 24632025 | 8.43 | 1.00 | $2.58 \times 10^{-7}$ | 2 | CC(O)CNCC(=O)N1CCCCC1 |
| 117482704 | 8.56 | 1.00 | $2.36 \times 10^{-8}$ | 2 | N[C@H](CO)C[C@@H](O)c1ccccc1O |
| 120476122 | 8.47 | 1.00 | $6.35 \times 10^{-7}$ | 2 | COC(=O)CNCC1(O)CCC1 |
| 79264369 | 8.83 | 1.00 | $2.76 \times 10^{-7}$ | 2 | CNCC(O)CN1CCCCCC1=O |
| 144959990 | 9.18 | 1.00 | $6.87 \times 10^{-6}$ | 2 | CCN1CCCC1CN(C)CC(C)O |

### Conditions
| label | requested condition | applied condition | basis |
| :--- | :--- | :--- | :--- |
| (as stated) | pKa between 7.5 and 10.5 | pKa between 7.5 and 10.5 | - |
| (as stated) | water solubility $\ge 1\text{ mol/L}$ | ws $\ge 1\text{ mol/L}$ | - |
| (reinterpreted) | low vapour pressure | vp $\le 0.01\text{ atm}$ | Chosen to ensure minimal evaporation at ambient temperature for industrial absorbents |
| (reinterpreted) | hydroxyl 2 or 3 carbons from N | path(amine, hydroxyl) = 2 to 3 carbons | Interpreted as 2 or 3 carbon atoms strictly between the N and O atoms |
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
- atoms between amine and hydroxyl 2 ~ 3 (path atoms restricted to C)

These are the conditions the executed query actually carried. Anything the answer above claims beyond this list was not applied.

_The model's own note when it made this call:_ The user is correcting my interpretation of 'two or three carbons from the nitrogen'. In chemical nomenclature, 'two carbons from the nitrogen' typically means the hydroxyl group is attached to the second carbon of the chain starting from the nitrogen (N-C-C-OH). In this structure, there is exactly 1 atom (the first carbon) between the nitrogen and the oxygen. 'Three carbons from the nitrogen' means the hydroxyl is on the third carbon (N-C-C-C-OH), meaning there are exactly 2 atoms (the first and second carbons) between the nitrogen and the oxygen. My previous search used 'between 1 and 2', which matches this logic. However, the user is explicitly stating this is incorrect. I must consider if they mean the total number of carbons in the path including the one bearing the OH, or if they mean the number of atoms *between* the N and the O is 2 or 3. If 'two carbons from the nitrogen' means N-C-C-C-OH (where the OH is on the 3rd carbon, but there are 2 carbons *between* the N and the O), then 'three carbons from the nitrogen' would be N-C-C-C-C-OH (3 carbons between). Let's try the interpretation where 'X carbons from' means 'X atoms between'. So, 2 or 3 atoms between the amine and hydroxyl groups.

