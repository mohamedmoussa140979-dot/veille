"""Contrôles du § 10 de la spec : fonctions pures, testées avec des états simulés (critère A8)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from veille import temps

# Silence au-delà duquel une source active est signalée (R8). Les sources lentes ont leur propre
# délai (réglage « sante.delais_jours », par identifiant de source ou par type).
SEUIL_SILENCE_JOURS = 14
RETARD_EDITION = timedelta(minutes=60)
HEURES_PREVUES = {"matin": (7, 30), "soir": (18, 30), "weekend": (9, 30)}
# Faits ponctuels : signalés une fois, sans message de résolution.
PONCTUELLES = ("tache_en_echec", "edition_manquante", "edition_en_retard", "resume_manquant")
ERREURS_CONSECUTIVES_MAX = 6  # environ une journée de passages en échec

# Plus long silence normal de chaque workflow planifié, en heures (week-ends compris) + marge.
SILENCE_MAX_H = {"collecte": 16, "edition": 25, "marches": 70, "awb": 16}


@dataclass
class Anomalie:
    code: str
    texte: str
    action: str


def jours_ouvres_depuis(depuis: date, jusqu_a: date) -> int:
    """Nombre de jours ouvrés (lundi-vendredi) dans l'intervalle ]depuis, jusqu_a]."""
    n, jour = 0, depuis + timedelta(days=1)
    while jour <= jusqu_a:
        n += jour.weekday() < 5
        jour += timedelta(days=1)
    return n


def _jour(iso: str | None) -> date | None:
    return temps.en_tunis(datetime.fromisoformat(iso)).date() if iso else None


def controle_sources(
    sources: list[dict], stats: dict, maintenant: datetime, delais: dict | None = None
) -> list[Anomalie]:
    """Sources sans aucun nouvel article au-delà de leur délai, ou illisibles depuis longtemps."""
    anomalies, aujourdhui = [], temps.en_tunis(maintenant).date()
    for s in sources:
        if not s["actif"]:
            continue
        st = stats.get(s["id"], {})
        if st.get("erreurs_consecutives", 0) >= ERREURS_CONSECUTIVES_MAX:
            anomalies.append(
                Anomalie(
                    f"source_illisible:{s['id']}",
                    f"{s['nom']} illisible depuis {st['erreurs_consecutives']} passages "
                    f"({st.get('derniere_erreur', 'erreur inconnue')[:80]})",
                    "ouvrir la page dans un navigateur : le site a peut-être changé ou bloque GitHub",
                )
            )
            continue
        derniere = _jour(st.get("dernier_nouvel_article")) or _jour(st.get("premier_passage"))
        if derniere is None:
            continue  # pas encore observée : rien à reprocher
        delais = delais or {}
        limite = delais.get(s["id"]) or delais.get(s["type"]) or SEUIL_SILENCE_JOURS
        silence = (aujourdhui - derniere).days
        if silence >= limite:
            anomalies.append(
                Anomalie(
                    f"source_muette:{s['id']}",
                    f"{s['nom']} : aucun nouvel article depuis {silence} jours "
                    f"(dernier le {derniere.strftime('%d/%m')})",
                    "vérifier la source, ou la mettre en pause (actif: false) dans sources.yaml",
                )
            )
    return anomalies


# Une page injoignable un jour n'est pas une panne ; une page de forme changée l'est tout de suite.
ECHECS_AGENDA_MAX = 3


def controle_agenda(suivi: dict) -> list[Anomalie]:
    """Calendrier des statistiques de l'INS : forme changée, page illisible, cases non reconnues."""
    echecs = suivi.get("echecs", 0)
    if echecs and (suivi.get("nature") == "forme" or echecs >= ECHECS_AGENDA_MAX):
        return [
            Anomalie(
                "agenda_ins_illisible",
                f"Calendrier de l'INS non lu ({suivi.get('erreur', 'erreur inconnue')[:80]}) : "
                "la carte « À venir à l'INS » n'est plus mise à jour",
                "ouvrir ins.tn/calendar : le tableau a peut-être changé de forme",
            )
        ]
    if suivi.get("illisibles"):
        return [
            Anomalie(
                "agenda_ins_cases",
                f"Calendrier de l'INS : {suivi['illisibles']} case(s) non reconnue(s), écartée(s)",
                "comparer avec ins.tn/calendar",
            )
        ]
    return []


def controle_taches(runs: list[dict], maintenant: datetime) -> list[Anomalie]:
    """Tâches planifiées en échec dans les dernières 24 h, ou qui ne tournent plus."""
    anomalies = []
    # le point de 13 h n'a pas de silence maximal (rien de neuf : rien), seulement ses échecs
    for nom, silence_max in {**SILENCE_MAX_H, "edition-midi": None}.items():
        des_runs = [r for r in runs if r["name"] == nom]
        reussis = [r for r in des_runs if r.get("conclusion") == "success"]
        dernier_ok = max((datetime.fromisoformat(r["created_at"]) for r in reussis), default=None)
        if silence_max and (
            dernier_ok is None or maintenant - dernier_ok > timedelta(hours=silence_max)
        ):
            anomalies.append(
                Anomalie(
                    f"tache_muette:{nom}",
                    f"Le workflow « {nom} » n'a pas réussi depuis plus de {silence_max} h",
                    "ouvrir l'onglet Actions du dépôt ; vérifier le compte GitHub (facturation, quota)",
                )
            )
        for r in des_runs:
            recent = maintenant - datetime.fromisoformat(r["created_at"]) <= timedelta(hours=24)
            # seules les tâches planifiées comptent : un essai manuel raté n'est pas une panne
            planifiee = r.get("event", "schedule") == "schedule"
            if recent and planifiee and r.get("conclusion") == "failure":
                anomalies.append(
                    Anomalie(
                        f"tache_en_echec:{nom}:{r['id']}",
                        f"Le workflow « {nom} » a échoué ({temps.en_tunis(datetime.fromisoformat(r['created_at'])):%d/%m %H:%M})",
                        f"lire le journal : {r['html_url']}",
                    )
                )
    return anomalies


def dernier_jour_ouvre(maintenant: datetime, jours_feries: set[str]) -> date:
    """Dernier jour de séance attendu à 21:00 : aujourd'hui si ouvré, sinon le précédent."""
    jour = temps.en_tunis(maintenant).date()
    while jour.weekday() >= 5 or jour.isoformat() in jours_feries:
        jour -= timedelta(days=1)
    return jour


def jour_controle(maintenant: datetime) -> date:
    """Jour examiné : un contrôle retardé après minuit regarde encore la veille."""
    t = temps.en_tunis(maintenant)
    return (t - timedelta(days=1)).date() if t.hour < 12 else t.date()


def controle_editions(
    fichiers: set[str], maintenant: datetime, historique: list[dict] | None = None
) -> list[Anomalie]:
    """Édition manquante ou en retard : matin et soir en semaine, une seule le week-end."""
    jour = jour_controle(maintenant)
    week_end = jour.weekday() >= 5
    attendues = ["matin"] if week_end else ["matin", "soir"]
    produites = {h["id"]: h.get("produite_le") for h in historique or []}
    anomalies = []
    for e in attendues:
        ident = f"{jour.isoformat()}-{e}"
        if f"editions/{ident}.json" not in fichiers:
            anomalies.append(
                Anomalie(
                    f"edition_manquante:{ident}",
                    f"Édition {e} du {jour:%d/%m} absente",
                    "relancer le workflow « edition » (type et heures) ; voir l'alerte ⚠️ de l'édition",
                )
            )
            continue
        if not produites.get(ident):
            continue
        h, m = HEURES_PREVUES["weekend" if week_end else e]
        prevue = datetime(jour.year, jour.month, jour.day, h, m, tzinfo=temps.TUNIS)
        sortie = temps.en_tunis(datetime.fromisoformat(produites[ident]))
        if sortie - prevue > RETARD_EDITION:
            anomalies.append(
                Anomalie(
                    f"edition_en_retard:{ident}",
                    f"Édition {e} du {jour:%d/%m} sortie en retard, à {sortie:%H:%M}",
                    "vérifier les horaires du workflow « edition » dans l'onglet Actions",
                )
            )
    return anomalies


def controle_resumes(evenements: list[dict]) -> list[Anomalie]:
    """Sujets publiés avec leur titre seul (R3)."""
    return [
        Anomalie(
            f"resume_manquant:{e.get('t', '')}",
            f"{e.get('ctx', {}).get('nb', '?')} sujet(s) publié(s) sans résumé",
            "ouvrir l'édition concernée ; si cela se répète, voir le journal de l'IA",
        )
        for e in evenements
        if e["code"] == "edition_resume_manquant"
    ]


def controle_ia(evenements: list[dict], claude: dict, plafond_usd: float, maintenant: datetime):
    """Gemini en échec avec Claude utilisé ; plafond Claude à 80 % ou atteint."""
    codes = {e["code"] for e in evenements}
    anomalies = []
    if "claude_secours_utilise" in codes:
        anomalies.append(
            Anomalie(
                "claude_utilise",
                "Gemini en échec : le secours Claude a été utilisé",
                "vérifier la clé GEMINI_API_KEY et les modèles ; surveiller le plafond mensuel",
            )
        )
    depense = claude.get(temps.mois(maintenant), {}).get("usd", 0.0)
    if "claude_plafond_atteint" in codes or (plafond_usd and depense >= plafond_usd):
        anomalies.append(
            Anomalie(
                "claude_plafond_atteint",
                f"Plafond Claude atteint ({depense:.2f} $ sur {plafond_usd:.2f} $) : synthèses non générées",
                "relever CLAUDE_PLAFOND_USD_MOIS (variable du dépôt) ou attendre le mois suivant",
            )
        )
    elif plafond_usd and depense >= 0.8 * plafond_usd:
        anomalies.append(
            Anomalie(
                "claude_plafond_80",
                f"Plafond Claude à {round(100 * depense / plafond_usd)} % ({depense:.2f} $ sur {plafond_usd:.2f} $)",
                "surveiller ; relever CLAUDE_PLAFOND_USD_MOIS si besoin",
            )
        )
    return anomalies


def controle_donnees(evenements: list[dict], date_bourse: str | None, attendue: date):
    """Yahoo ou traduction AWB sans donnée ; Bourse de Mizeniti plus ancienne que le dernier jour ouvré."""
    codes = [e["code"] for e in evenements]
    anomalies = []
    if "yahoo_echec" in codes or "yahoo_sans_donnee" in codes:
        n = codes.count("yahoo_echec") + codes.count("yahoo_sans_donnee")
        anomalies.append(
            Anomalie(
                "yahoo_sans_donnee",
                f"Yahoo Finance : {n} cotation(s) sans donnée ces dernières 24 h (tiret affiché)",
                "API non officielle : attendre, ou remplacer l'instrument concerné",
            )
        )
    if "awb_traduction_sans_donnee" in codes:
        anomalies.append(
            Anomalie(
                "traduction_awb",
                "Traduction AWB : aucun service gratuit n'a répondu (titres en langue d'origine)",
                "les services Google et MyMemory sont non officiels : attendre ou renseigner MYMEMORY_MAIL",
            )
        )
    if date_bourse is None:
        anomalies.append(
            Anomalie("bourse_muette", "Données de Bourse de Mizeniti illisibles",
                     "vérifier le Worker marche-lecture de Mizeniti (lecture seule)")
        )  # fmt: skip
    elif date_bourse < attendue.isoformat():
        anomalies.append(
            Anomalie(
                "bourse_perimee",
                f"Données de Bourse de Mizeniti périmées : séance du {date_bourse[8:]}/{date_bourse[5:7]} "
                f"au lieu du {attendue:%d/%m}",
                "vérifier les passages de publication de Mizeniti (pas de repli direct en place)",
            )
        )
    return anomalies


SEUIL_REPLI_CONFIG = (
    2  # passages en repli en 24 h avant d'alerter (un seul accroc de réseau n'alerte pas)
)


def controle_pilotage(evenements: list[dict]) -> list[Anomalie]:
    """Lien avec Mizeniti (AC3) : configuration distante en repli, éditions non envoyées,
    sources ignorées. Les raisons journalisées sont des codes sûrs (jamais le contenu reçu)."""
    anomalies = []
    repli = [e for e in evenements if e["code"] == "config_distante_repli"]
    if len(repli) >= SEUIL_REPLI_CONFIG:
        raison = repli[-1].get("ctx", {}).get("raison", "raison inconnue")
        anomalies.append(
            Anomalie(
                "config_distante_repli",
                f"Configuration de Mizeniti illisible ({len(repli)} passages en 24 h) : fichiers "
                f"locaux utilisés, les réglages du back-office ne s'appliquent pas ({raison})",
                "vérifier le Worker actualites (recette) et le secret VEILLE_CONFIG_TOKEN du dépôt",
            )
        )
    echecs = [e for e in evenements if e["code"] == "ingest_echec"]
    if echecs:
        raison = echecs[-1].get("ctx", {}).get("raison", "raison inconnue")
        anomalies.append(
            Anomalie(
                "ingest_echec",
                f"{len(echecs)} édition(s) non envoyée(s) à Mizeniti ({raison}) ; Telegram et "
                "l'archive ne sont pas touchés",
                "vérifier le Worker actualites et le secret MIZENITI_INGEST_TOKEN ; relancer le "
                "workflow « edition » pour renvoyer",
            )
        )
    ignorees = sorted(
        {
            e.get("ctx", {}).get("source", "?")
            for e in evenements
            if e["code"] == "config_source_ignoree"
        }
    )
    if ignorees:
        anomalies.append(
            Anomalie(
                "config_source_ignoree",
                f"Source(s) d'un type non pris en charge ignorée(s) : {', '.join(ignorees)}",
                "corriger le type dans le back-office, ou mettre la veille à jour",
            )
        )
    return anomalies
