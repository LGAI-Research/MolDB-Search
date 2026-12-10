"""Name -> structure (SMILES/InChIKey) resolution.

The molecules table has no name column, so a question about "aspirin", "benzene" or "TNT" has
to resolve the name to a structure first. NCI CACTUS is tried first and PubChem PUG REST
second.
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from typing import Any

from rdkit import Chem, RDLogger

RDLogger.DisableLog("rdApp.*")

_SYNONYM = {
    "벤젠": "benzene", "아스피린": "aspirin", "타이레놀": "tylenol",
    "아세트아미노펜": "acetaminophen", "파라세타몰": "paracetamol",
    "톨루엔": "toluene", "트라이나이트로톨루엔": "trinitrotoluene",
    "트리니트로톨루엔": "trinitrotoluene", "티엔티": "tnt",
    "물": "water", "에탄올": "ethanol", "카페인": "caffeine",
}


def _canonical(smiles: str) -> str | None:
    m = Chem.MolFromSmiles(smiles)
    return Chem.MolToSmiles(m) if m else None


def _http_get(url: str, timeout: int = 12) -> str | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "molecule-search-agent/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace").strip()
    except Exception:
        return None


def _from_cactus_raw(name: str) -> tuple[str | None, dict]:
    """Call CACTUS and also return audit metadata (request URL / raw response)."""
    q = urllib.parse.quote(name)
    url = f"https://cactus.nci.nih.gov/chemical/structure/{q}/smiles"
    txt = _http_get(url)
    meta = {"request_url": url, "raw_response": txt}
    if txt and "\n" not in txt and "Page not found" not in txt and "<" not in txt:
        return (txt.split()[0] if txt.split() else None), meta
    return None, meta


def _from_cactus(name: str) -> str | None:
    smi, _meta = _from_cactus_raw(name)
    return smi


def _from_pubchem_raw(name: str, retries: int = 2) -> tuple[str | None, dict]:
    """Call PubChem and also return audit metadata (request URL / raw response). See `_from_cactus_raw`."""
    q = urllib.parse.quote(name)
    url = (f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{q}"
           f"/property/ConnectivitySMILES/JSON")
    last_txt = None
    for i in range(retries + 1):
        txt = _http_get(url, timeout=15)
        last_txt = txt or last_txt
        if txt:
            try:
                d = json.loads(txt)
                props = d["PropertyTable"]["Properties"][0]
                # PubChem PUG-REST has used two names for these fields; accept either schema.
                for key in ("ConnectivitySMILES", "CanonicalSMILES", "SMILES", "IsomericSMILES"):
                    if key in props:
                        return props[key], {"request_url": url, "raw_response": txt}
            except Exception:
                pass
        time.sleep(1.5)
    return None, {"request_url": url, "raw_response": last_txt}


def _from_pubchem(name: str, retries: int = 2) -> str | None:
    smi, _meta = _from_pubchem_raw(name, retries)
    return smi


def resolve_name(name: str, use_online: bool = True) -> dict[str, Any]:
    """Resolve a name to {name, query, smiles, inchikey, source}; on failure, status=not_found.

    source is cactus or pubchem.
    """
    if not name or not str(name).strip():
        return {"status": "error", "reason": "empty name"}
    raw = str(name).strip()
    query = _SYNONYM.get(raw, raw)
    key = query.lower()

    if not use_online:
        return {"status": "not_found", "name": raw, "query": query,
                "reason": "offline"}

    smi = _from_cactus(query)
    source = "cactus"
    if not smi:
        smi = _from_pubchem(query)
        source = "pubchem"
    if not smi:
        return {"status": "not_found", "name": raw, "query": query,
                "reason": "not found in CACTUS/PubChem"}

    return _pack(raw, query, _canonical(smi) or smi, source)


def _pack(name: str, query: str, smiles: str | None, source: str) -> dict[str, Any]:
    if not smiles:
        return {"status": "not_found", "name": name, "query": query, "source": source}
    m = Chem.MolFromSmiles(smiles)
    inchikey = Chem.MolToInchiKey(m) if m else None
    return {"status": "ok", "name": name, "query": query,
            "smiles": smiles, "inchikey": inchikey, "source": source}
