"""Répare les titres enregistrés avec des accents abîmés (texte UTF-8 lu en « windows-1252 »)."""

from __future__ import annotations

import json

# Octets que windows-1252 ne définit pas : le décodage fautif les a gardés tels quels.
_SANS_EQUIVALENT = {0x81, 0x8D, 0x8F, 0x90, 0x9D}
_SIGNES = ("Ã", "Â", "â€", "Ø", "Ù")


def reparer(texte: str) -> str:
    """Texte réparé, ou inchangé s'il n'est pas abîmé (le retour en arrière doit être parfait)."""
    if not any(s in texte for s in _SIGNES):
        return texte
    try:
        octets = b"".join(
            bytes([ord(c)]) if ord(c) in _SANS_EQUIVALENT else c.encode("cp1252") for c in texte
        )
        return octets.decode("utf-8")
    except UnicodeError:
        return texte


def reparer_lignes_bct(contenu: str) -> str:
    """Fichier d'articles (une ligne JSON par article) : seuls les titres de la BCT sont touchés."""
    sorties, change = [], False
    for ligne in contenu.splitlines():
        if '"source_id": "bct' in ligne:
            a = json.loads(ligne)
            titre = reparer(a.get("titre", ""))
            if titre != a.get("titre"):
                a["titre"], change = titre, True
                ligne = json.dumps(a, ensure_ascii=False)
        sorties.append(ligne)
    return "".join(f"{x}\n" for x in sorties) if change else contenu
