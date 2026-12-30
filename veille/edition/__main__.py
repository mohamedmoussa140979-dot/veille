"""Produit une édition.

Usage : `python -m veille.edition [--type matin|midi|soir|weekend] [--heures N]
[--refaire] [--a-blanc]`.

Sans option : lit l'état sur `data`, écrit `editions/AAAA-MM-JJ-<type>.json` et envoie le message
Telegram. --heures N : fenêtre forcée aux N dernières heures (premier essai, reprise).
--a-blanc : état local `_etat_local/`, aucun envoi Telegram.

Un passage dont l'édition existe déjà (secours GitHub, double lancement) ne produit et n'envoie
rien. --refaire (republication demandée), --heures (reprise) et --a-blanc refont.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import timedelta

from veille import temps
from veille.config import charger_parametres
from veille.config_distante import charger_configuration
from veille.edition import message
from veille.edition.envoi import envoyer_edition
from veille.edition.fenetre import (
    CHEMIN_HISTORIQUE,
    CRONS_SECOURS,
    calculer_fenetre,
    charger_articles,
    fichier_et_id,
    type_depuis_cron,
    type_pour,
)
from veille.edition.generation import AucuneActualite, produire_edition
from veille.edition.modele import EditionInvalide
from veille.etat import EtatGit, EtatLocal
from veille.http import Client
from veille.ia import ErreurIa, Ia
from veille.journal import Journal
from veille.marches import mizeniti, tableaux, yahoo
from veille.telegram import envoyer

# Messages déjà partis sans édition écrite : rien à publier, ou échec signalé.
CHEMIN_ECHEANCES = "state/echeances.json"
NOMS = {"matin": "du matin", "midi": "de 13 h", "soir": "du soir", "weekend": "du week-end"}


def url_pages() -> str | None:
    depot = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" not in depot:
        return None
    proprietaire, nom = depot.split("/", 1)
    return f"https://{proprietaire.lower()}.github.io/{nom}/"


def donnees_marches(client, params: dict, journal: Journal) -> dict | None:
    """Chiffres et tableaux des chapitres 3 et 4 ; une panne ne bloque jamais l'édition."""
    try:
        bourse, taux = mizeniti.charger(client, params["marches"]["mizeniti_url"], journal)
        internationaux = yahoo.lire_internationaux(client, journal)
        return {
            "chiffres": tableaux.chiffres(bourse, internationaux, taux),
            "tableaux": {
                "bourse-entreprises": tableaux.tableau_bourse(bourse),
                "international": tableaux.tableau_international(internationaux, taux),
            },
        }
    except Exception as exc:  # noqa: BLE001 - édition sans tableaux plutôt que pas d'édition
        journal.avertir("marches_indisponibles", journal.masquer(str(exc))[:160])
        return None


def option(argv: list[str], nom: str) -> str | None:
    return argv[argv.index(nom) + 1] if nom in argv and argv.index(nom) + 1 < len(argv) else None


def main(argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):  # absent sous la capture de pytest
        sys.stdout.reconfigure(encoding="utf-8")
    a_blanc = "--a-blanc" in argv
    journal = Journal.depuis_env()
    params = charger_parametres()
    client = Client(journal=journal, essais=params["http"]["essais"])
    charger_configuration(client, params, journal).appliquer_aux_parametres(params)
    etat = (
        EtatLocal("_etat_local")
        if a_blanc
        else EtatGit.depuis_environnement(journal=journal).ouvrir()
    )
    token = None if a_blanc else os.environ.get("TG_TOKEN_VEILLE")
    chat_id = None if a_blanc else os.environ.get("TG_CHAT_ID")

    def telegram(type_message: str, corps: str) -> bool:
        if not (token and chat_id):
            return False
        try:
            envoyer(
                type_message, corps, token=token, chat_id=chat_id, client=client, journal=journal
            )
            return True
        except Exception as exc:  # noqa: BLE001 - l'édition est déjà enregistrée, on journalise
            journal.erreur("edition_telegram_echec", journal.masquer(str(exc))[:200])
            return False

    maintenant = temps.maintenant()
    demande = option(argv, "--type") or "auto"
    type_edition = (
        demande
        if demande != "auto"
        else type_depuis_cron(os.environ.get("EDITION_SCHEDULE", "")) or type_pour(maintenant)
    )
    cron = os.environ.get("EDITION_SCHEDULE", "").strip()
    ident, enregistre = fichier_et_id(
        type_edition, maintenant, secours=CRONS_SECOURS.get(cron) == type_edition
    )
    forcee = a_blanc or "--refaire" in argv or option(argv, "--heures") is not None
    suivi = {} if forcee else etat.lire_json(CHEMIN_ECHEANCES, {}).get(ident, {})
    if not forcee and (etat.lire(f"editions/{ident}.json") or suivi.get("vide")):
        print(f"Édition {ident} déjà traitée : rien à faire (--refaire pour forcer).")
        return 0

    def marquer(cle: str) -> None:
        def ajouter(d: dict) -> dict:
            d[ident] = {**d.get(ident, {}), cle: temps.en_tunis(maintenant).isoformat()}
            return dict(sorted(d.items())[-60:])

        etat.modifier_json(CHEMIN_ECHEANCES, ajouter, defaut={})

    historique = etat.lire_json(CHEMIN_HISTORIQUE, [])
    if option(argv, "--heures"):
        debut, fin = maintenant - timedelta(hours=float(option(argv, "--heures"))), maintenant
    else:
        debut, fin = calculer_fenetre(type_edition, maintenant, historique, ident)
    articles = charger_articles(etat, debut, fin)
    print(f"Édition {ident} ({type_edition}) : fenêtre {debut.isoformat()} → {fin.isoformat()}, "
          f"{len(articles)} article(s)")  # fmt: skip

    reglages = params.get("edition") or {}
    midi = enregistre == "midi"
    # au point de 13 h, Telegram n'est envoyé que si le réglage le demande (à décider)
    avec_telegram = not midi or bool(reglages.get("midi_telegram"))
    ia = Ia.depuis_environnement(params, client, journal, etat=etat)
    marches = donnees_marches(client, params, journal) if articles else None
    if marches and midi:  # pas de tableaux à 13 h
        marches = {**marches, "tableaux": {}}
    try:
        edition = produire_edition(
            ia=ia, articles=articles, type_enregistre=enregistre, ident=ident,
            maintenant=maintenant, journal=journal,
            marches=marches,
            ecart_max_chiffres_pct=reglages.get("ecart_max_chiffres_pct"),
            format_version=2 if midi else reglages.get("format", 1),
            precedentes=editions_du_jour(etat, ident),
        )  # fmt: skip
    except AucuneActualite as exc:
        journal.avertir("edition_vide", str(exc), edition=ident)
        # à 13 h, rien de neuf : pas d'édition et pas de message (un passage suivant peut réessayer)
        if not midi and telegram(
            enregistre, f"Aucune actualité retenue pour la synthèse {NOMS[type_edition]}."
        ):
            marquer("vide")
        print("Aucune actualité retenue :", exc)
        return 0
    except (ErreurIa, EditionInvalide) as exc:
        raison = journal.masquer(str(exc))[:300]
        journal.erreur("edition_non_generee", raison, edition=ident)
        # le secours réessaie de produire, sans redire la même panne
        if not suivi.get("echec_signale") and telegram(
            "sante", f"Synthèse {NOMS[type_edition]} non générée : {message_echapper(raison)}"
        ):
            marquer("echec_signale")
        print("ÉCHEC :", raison)
        _journal(etat, journal, a_blanc)
        return 1

    contenu = json.dumps(edition, ensure_ascii=False, indent=1) + "\n"

    def ecrire(tx) -> None:
        tx.ecrire(f"editions/{ident}.json", contenu)
        historique_complet = json.loads(tx.lire(CHEMIN_HISTORIQUE, "[]") or "[]")
        # heure de la première sortie : un renvoi manuel ne fait pas passer l'édition pour tardive
        produite = next(
            (h.get("produite_le") for h in historique_complet if h["id"] == ident), None
        )
        entrees = [h for h in historique_complet if h["id"] != ident]
        entrees.append(
            {
                "id": ident,
                "debut": debut.isoformat(),
                "fin": fin.isoformat(),
                "produite_le": produite or temps.en_tunis(maintenant).isoformat(),
            }
        )
        tx.ecrire(CHEMIN_HISTORIQUE, json.dumps(entrees[-60:], ensure_ascii=False) + "\n")

    etat.transaction(f"data: édition {ident}", ecrire)
    base = url_pages()
    texte = message.construire_message(edition, f"{base}editions/{ident}.html" if base else None)
    envoye = telegram(enregistre, texte) if avec_telegram else False
    if a_blanc:
        journal.info("ingest_saute", f"édition {ident} : --a-blanc, aucun envoi à Mizeniti")
    else:  # après Telegram : un Worker lent ne retarde jamais le message ; ne lève jamais
        envoyer_edition(client, params, contenu, ident, journal)
    nb = sum(len(c["sujets"]) for c in edition["chapitres"])
    etat_telegram = "envoyé" if envoye else "non envoyé"
    print(
        f"Édition {ident} écrite : {nb} sujet(s), {len(edition['articles'])} article(s), "
        f"modèle {edition['modele']}, Telegram : {etat_telegram}"
    )
    _journal(etat, journal, a_blanc)
    return 0


def editions_du_jour(etat, ident: str) -> list[dict]:
    """Éditions déjà produites ce jour-là, avant celle-ci (matin, puis 13 h)."""
    jour, type_ = ident[:10], ident[11:]
    avant = {"midi": ("matin",), "soir": ("matin", "midi")}.get(type_, ())
    editions = []
    for t in avant:
        try:
            editions.append(json.loads(etat.lire(f"editions/{jour}-{t}.json") or "null"))
        except ValueError:
            continue
    return [e for e in editions if e]


def message_echapper(texte: str) -> str:
    from veille.telegram import echapper

    return echapper(texte)


def _journal(etat, journal: Journal, a_blanc: bool) -> None:
    if a_blanc:
        return
    utiles = [
        e for e in journal.evenements
        if e["niveau"] != "info" or e["code"] == "edition_produite"
    ]  # fmt: skip
    if utiles:
        lignes = [json.dumps(e, ensure_ascii=False) for e in utiles]
        etat.ajouter_lignes(f"sante/{temps.mois()}.jsonl", lignes, "data: journal d'édition")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
