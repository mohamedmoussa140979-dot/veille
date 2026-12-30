"""Envoi d'une édition validée vers Mizeniti (contrat AC3 paragraphe 4, spec § 8.4).

`POST <mizeniti.actualites_url>/actualites/ingest`, `Authorization: Bearer $MIZENITI_INGEST_TOKEN`,
corps = le fichier `edition.v1.json` tel qu'écrit sur la branche `data`.

Règles :
- sans jeton, l'envoi est sauté (une ligne au journal) ;
- un échec (réseau, 4xx, 5xx) n'empêche rien d'autre : ni Telegram, ni l'archive Pages, ni le code
  de sortie de l'édition. Il est journalisé en `ingest_echec` (niveau erreur), que le contrôle de
  santé relit à 21:00 ;
- ni le corps ni le jeton ne sont jamais journalisés : seuls un code HTTP ou une cause générique.
"""

from __future__ import annotations

import json
import os

from veille.edition.generation import TEXTE_SANS_RESUME
from veille.http import ErreurReseau
from veille.journal import Journal

DELAI_S = 20.0
ESSAIS = 3  # spec § 8.4 : trois essais (5xx, 429 et réseau ; un 4xx n'est pas réessayé)


REFUS_DE_FORMAT = (400, 409, 415, 422)


def _rendre_les_sujets_ia(e: dict) -> None:
    """La version 1 n'a pas le bloc « Intelligence artificielle » : ses titres redeviennent des
    sujets de la technologie, pour qu'un serveur pas encore à jour ne les perde pas."""
    for n, item in enumerate(e.pop("ia", []), 1):
        ident = f"ia{n}"
        article = {k: item[k] for k in ("titre", "source", "url", "publie_le", "langue", "payant")}
        article["url_traduite"] = None
        if item.get("titre_origine"):
            article["titre_origine"] = item["titre_origine"]
        e["articles"][ident] = article
        chapitre = next(c for c in e["chapitres"] if c["cle"] == "technologie")
        chapitre["sujets"].append(
            {"titre": item["titre"], "texte": TEXTE_SANS_RESUME, "articles": [ident]}
        )


def _en_version_1(edition_json: str) -> str | None:
    """Version 1 d'une édition du matin ou du soir ; None si elle n'en a pas (13 h, déjà en 1)."""
    try:
        e = json.loads(edition_json)
        if e["version"] != 2 or e["edition"] == "midi":
            return None
        e["version"] = 1
        del e["videos"]
        _rendre_les_sujets_ia(e)
        for c in e["chapitres"]:
            for s in c["sujets"]:
                for champ in ("etat", "resume_manquant", "chiffre_a_verifier", "liens"):
                    s.pop(champ, None)
        for a in e["articles"].values():
            a.pop("heure_connue", None)
    except (ValueError, KeyError, TypeError):
        return None
    return json.dumps(e, ensure_ascii=False, indent=1) + "\n"


def envoyer_edition(client, params: dict, edition_json: str, ident: str, journal: Journal) -> str:
    """Retourne « envoye », « saute » ou « echec » ; ne lève jamais."""
    token = os.environ.get("MIZENITI_INGEST_TOKEN") or None
    if not token:
        journal.info("ingest_saute", f"édition {ident} : MIZENITI_INGEST_TOKEN absent, envoi sauté")
        return "saute"
    base = (params.get("mizeniti") or {}).get("actualites_url")
    if not base:
        journal.erreur(
            "ingest_echec",
            f"édition {ident} non envoyée : mizeniti.actualites_url absent des paramètres",
            raison="adresse du Worker absente",
            edition=ident,
        )
        return "echec"
    raison = None
    try:
        reponse = client.post(
            base.rstrip("/") + "/actualites/ingest",
            data=edition_json.encode("utf-8"),
            timeout=DELAI_S,
            essais=ESSAIS,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
                "Accept": "application/json",
                "User-Agent": "veille-actions",
            },
        )
        code = reponse.status_code
        ancien = _en_version_1(edition_json) if code in REFUS_DE_FORMAT else None
        if ancien:  # serveur pas encore à jour : on renvoie la même édition au format précédent
            journal.avertir("ingest_format_1", f"édition {ident} : envoi en version 1", statut=code)
            return envoyer_edition(client, params, ancien, ident, journal)
        if not 200 <= reponse.status_code < 300:
            raison = f"HTTP {reponse.status_code}"
    except ErreurReseau:
        raison = "serveur injoignable (réseau ou délai)"
    except Exception as exc:  # noqa: BLE001 - l'envoi ne doit jamais faire échouer l'édition
        raison = f"erreur inattendue ({type(exc).__name__})"
    if raison:
        journal.erreur(
            "ingest_echec",
            f"édition {ident} non envoyée à Mizeniti : {journal.masquer(raison)}",
            raison=raison,
            edition=ident,
        )
        return "echec"
    journal.info("ingest_ok", f"édition {ident} envoyée à Mizeniti", edition=ident)
    return "envoye"
