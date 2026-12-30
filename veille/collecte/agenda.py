"""Calendrier des prochaines statistiques de l'INS (spec Mizeniti I-2), lu une fois par jour.

La page est un tableau indicateurs × mois ; chaque case remplie dit « (période) jj/mm/aaaa ».
Elle pèse plus d'un Mo : elle est lue ici, pas dans le Worker, qui ne sert que le petit fichier
écrit sur la branche de données (`agenda/ins.json`).

Rien n'est deviné : une page de forme différente lève `ErreurLecture` (l'ancien fichier reste,
et la santé le signale) ; une case illisible est écartée et comptée. Le texte de la page est une
donnée, jamais une instruction : il n'en sort que des intitulés bornés et des dates vérifiées.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime

from bs4 import BeautifulSoup

from veille import temps
from veille.collecte.article import nettoyer_espaces
from veille.collecte.lecteurs import ErreurLecture
from veille.http import ErreurReseau
from veille.journal import Journal

URL_CALENDRIER = "https://www.ins.tn/calendar"
CHEMIN_AGENDA = "agenda/ins.json"
CHEMIN_ETAT = "state/agenda.json"
VERSION = 1
MAX_EVENEMENTS = 100
MAX_TITRE = 120

_CASE = re.compile(r"\(\s*([^()\d]+?|T[1-4]|S[12])\s*-\s*(\d{4})\s*\)\s*(\d{2})/(\d{2})/(\d{4})")
_MOIS = {
    "jan": 1, "fev": 2, "mar": 3, "avr": 4, "mai": 5, "juin": 6,
    "juil": 7, "aou": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}  # fmt: skip


def _periode(code: str, annee: int) -> dict | None:
    brut = unicodedata.normalize("NFD", code)
    mot = "".join(c for c in brut if not unicodedata.combining(c)).lower().strip(". ")
    if re.fullmatch(r"t[1-4]", mot):
        return {"type": "trimestre", "n": int(mot[1]), "annee": annee}
    if mot == "ans":
        return {"type": "annee", "annee": annee}
    cle = mot[:4] if mot.startswith("jui") else mot[:3]
    if cle not in _MOIS:
        return None
    return {"type": "mois", "n": _MOIS[cle], "annee": annee}


def lire_agenda_ins(contenu: bytes) -> tuple[list[dict], int]:
    """(événements triés par date, nombre de cases remplies mais illisibles)."""
    tableau = BeautifulSoup(contenu, "lxml").select_one("div.calendar-table table")
    lignes = tableau.find_all("tr") if tableau else []
    entete = (
        [c.get_text(" ", strip=True) for c in lignes[0].find_all(["th", "td"])] if lignes else []
    )
    if entete[:2] != ["Chiffres clés", "Dernière Maj"]:
        raise ErreurLecture("calendrier de l'INS : tableau non reconnu")
    evenements, illisibles = [], 0
    for ligne in lignes[1:]:
        if "node" not in (ligne.get("class") or []):
            continue
        cases = ligne.find_all(["th", "td"], recursive=False)
        titre = nettoyer_espaces(cases[0].get_text(" "))[:MAX_TITRE] if cases else ""
        for case in cases[2:]:
            texte = nettoyer_espaces(case.get_text(" "))
            if not texte:
                continue
            m = _CASE.fullmatch(texte)
            periode = _periode(m.group(1), int(m.group(2))) if m else None
            try:
                jour = date(int(m.group(5)), int(m.group(4)), int(m.group(3))) if m else None
            except ValueError:
                jour = None
            if not titre or periode is None or jour is None:
                illisibles += 1
                continue
            evenements.append({"date": jour.isoformat(), "titre": titre, "periode": periode})
    if not evenements:
        raise ErreurLecture("calendrier de l'INS : aucune date reconnue")
    evenements.sort(key=lambda e: (e["date"], e["titre"]))
    return evenements, illisibles


def actualiser_agenda(client, etat, journal: Journal, maintenant: datetime) -> bool:
    """Un seul essai par jour (heure de Tunis). True si le fichier publié a été récrit.

    Ne lève jamais : la collecte des articles passe avant.
    """
    aujourdhui = temps.en_tunis(maintenant).date().isoformat()
    suivi = etat.lire_json(CHEMIN_ETAT, {})
    if suivi.get("dernier_essai") == aujourdhui:
        return False
    avenir, illisibles, erreur, nature = [], 0, "", ""
    try:
        r = client.get(URL_CALENDRIER, essais=2)
        if r.status_code != 200:  # un refus n'est pas contourné : on le signale
            raise ErreurReseau(f"HTTP {r.status_code}")
        evenements, illisibles = lire_agenda_ins(r.content)
        avenir = [e for e in evenements if e["date"] >= aujourdhui][:MAX_EVENEMENTS]
    except ErreurLecture as exc:
        erreur, nature = str(exc), "forme"
    except (ErreurReseau, ValueError) as exc:
        erreur, nature = str(exc), "lecture"

    def noter(tx) -> None:
        s = json.loads(tx.lire(CHEMIN_ETAT, "{}") or "{}")
        s["dernier_essai"] = aujourdhui
        if erreur:
            s["echecs"] = s.get("echecs", 0) + 1
            s["nature"] = nature
            s["erreur"] = journal.masquer(erreur)[:200]
        else:
            s.update(echecs=0, nature="", erreur="", illisibles=illisibles)
            corps = {"version": VERSION, "releve_le": maintenant.isoformat(), "evenements": avenir}
            tx.ecrire(
                CHEMIN_AGENDA,
                json.dumps(corps, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n",
            )
        tx.ecrire(CHEMIN_ETAT, json.dumps(s, ensure_ascii=False, sort_keys=True) + "\n")

    etat.transaction("data: calendrier de l'INS", noter)
    if erreur:
        journal.avertir("agenda_ins_erreur", erreur[:200])
        return False
    if illisibles:
        journal.avertir("agenda_ins_cases_illisibles", f"{illisibles} case(s) non reconnue(s)")
    journal.info("agenda_ins", f"{len(avenir)} date(s) à venir")
    return True
