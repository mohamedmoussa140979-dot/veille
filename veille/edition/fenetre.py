"""Fenêtre de temps d'une édition (spec § 5) et chargement des articles de cette fenêtre."""

from __future__ import annotations

import json
from datetime import datetime, timedelta

from veille import temps

HEURE_MATIN = (7, 30)
FENETRE_PAR_DEFAUT = {
    "matin": timedelta(hours=14),
    "soir": timedelta(hours=11),
    "midi": timedelta(hours=6),
}
FENETRE_WEEKEND = timedelta(hours=24)
FENETRE_MAX = timedelta(hours=72)
CHEMIN_HISTORIQUE = "state/editions.json"


def type_pour(maintenant: datetime) -> str:
    """Type d'édition attendu à cet instant : week-end (09:30), matin (avant 13:00) ou soir."""
    t = temps.en_tunis(maintenant)
    if t.weekday() >= 5:
        return "weekend"
    return "matin" if t.hour < 13 else "soir"


CRONS = {
    "30 6 * * 1-5": "matin",  # 07:30 à Tunis
    "0 12 * * 1-5": "midi",  # 13:00
    "30 17 * * 1-5": "soir",  # 18:30
    "30 8 * * 0,6": "weekend",  # 09:30
}


# Horaires de secours, à poser dans les workflows quand Cloudflare lancera les éditions.
CRONS_SECOURS = {
    "17 7 * * 1-5": "matin",  # 08:17 à Tunis
    "47 12 * * 1-5": "midi",  # 13:47
    "17 18 * * 1-5": "soir",  # 19:17
    "17 9 * * 0,6": "weekend",  # 10:17
}
HEURE_PREVUE = {"matin": (7, 30), "midi": (13, 0), "soir": (18, 30), "weekend": (9, 30)}


def type_depuis_cron(cron: str) -> str | None:
    """Type d'édition lié à l'horaire du workflow (fiable même si GitHub retarde l'exécution)."""
    cron = (cron or "").strip()
    return CRONS.get(cron) or CRONS_SECOURS.get(cron)


AVANT_CETTE_HEURE_LA_VEILLE = {"soir": 7, "midi": 7}


def fichier_et_id(
    type_edition: str, maintenant: datetime, *, secours: bool = False
) -> tuple[str, str]:
    """(identifiant, type enregistré). Le week-end s'enregistre comme `matin` (le contrat ne
    connaît que `matin` et `soir`)."""
    enregistre = "matin" if type_edition == "weekend" else type_edition
    t = temps.en_tunis(maintenant)
    # la date est celle du créneau prévu : une exécution très retardée reste datée de la veille
    # un secours part toujours après son échéance : avant l'heure prévue, c'est celle de la veille
    if secours:
        veille = (t.hour, t.minute) < HEURE_PREVUE[type_edition]
    else:
        veille = t.hour < AVANT_CETTE_HEURE_LA_VEILLE.get(type_edition, 5)
    jour = (t - timedelta(days=1) if veille else t).date()
    # pas d'édition du soir datée d'un samedi, ni du week-end datée d'un lundi
    while (jour.weekday() >= 5) != (type_edition == "weekend"):
        jour -= timedelta(days=1)
    return f"{jour.isoformat()}-{enregistre}", enregistre


def calculer_fenetre(
    type_edition: str, maintenant: datetime, historique: list[dict], ident: str | None = None
) -> tuple[datetime, datetime]:
    """Du dernier passage d'édition (autre que celle-ci) jusqu'à maintenant."""
    ident = ident or fichier_et_id(type_edition, maintenant)[0]
    fin = maintenant
    if type_edition == "weekend":
        return fin - FENETRE_WEEKEND, fin
    precedentes = [
        datetime.fromisoformat(h["fin"])
        for h in historique
        if h["id"] != ident
        and not h["id"].endswith("-midi")  # le soir couvre toute la journée depuis le matin
        and datetime.fromisoformat(h["fin"]) < fin
    ]
    debut = max(precedentes) if precedentes else fin - FENETRE_PAR_DEFAUT[type_edition]
    return max(debut, fin - FENETRE_MAX), fin


def charger_articles(etat, debut: datetime, fin: datetime, maximum: int = 400) -> list[dict]:
    """Articles de `articles/AAAA-MM-JJ.jsonl` dont la première observation est dans la fenêtre."""
    jours, jour = [], temps.en_tunis(debut).date()
    while jour <= temps.en_tunis(fin).date():
        jours.append(jour.isoformat())
        jour += timedelta(days=1)
    retenus: dict[str, dict] = {}
    for j in jours:
        for ligne in (etat.lire(f"articles/{j}.jsonl") or "").splitlines():
            if not ligne.strip():
                continue
            a = json.loads(ligne)
            instant = a.get("vu_le") or a.get("publie_le")
            if instant and debut <= datetime.fromisoformat(instant) < fin:
                retenus.setdefault(a["id"], a)
    articles = sorted(retenus.values(), key=lambda a: a.get("publie_le") or "", reverse=True)
    return articles[:maximum]
