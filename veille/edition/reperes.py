"""R5 : un chiffre de presse qui contredit nos repères est signalé.

La tolérance acceptée n'est pas encore décidée : sans elle (réglage vide), rien n'est signalé.
"""

from __future__ import annotations

import re

# (clé du repère, nom cherché dans le texte, le chiffre est-il un pourcentage ?)
_REPERES = [
    ("tmm", r"\bTMM\b", True),
    ("tunindex", r"\bTUNINDEX\b", False),
    ("brent", r"\bBrent\b", False),
    ("eur_tnd_bct", r"\b(?:l['’]euro|EUR/TND)\b", False),
]
_NOMBRE = r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)(\s*%)?"


def chiffres_contredits(texte: str, chiffres: list[dict], tolerance_pct: float | None) -> list[str]:
    """Clés des repères dont le texte donne une valeur trop éloignée de la nôtre."""
    if tolerance_pct is None:
        return []
    valeurs = {c["cle"]: c.get("valeur") for c in chiffres}
    contredits = []
    for cle, nom, pourcentage in _REPERES:
        reference = valeurs.get(cle)
        if not reference:
            continue
        for m in re.finditer(nom + r"[^\d.;]{0,40}?" + _NOMBRE, texte, re.IGNORECASE):
            if bool(m.group(2)) != pourcentage:  # « en hausse de 0,5 % » n'est pas un niveau
                continue
            lu = float(re.sub(r"\s", "", m.group(1)).replace(",", "."))
            if abs(lu - reference) / abs(reference) * 100 > tolerance_pct:
                contredits.append(cle)
                break
    return contredits
