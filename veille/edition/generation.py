"""Produit un fichier d'édition valide à partir des articles collectés (deux appels IA au plus)."""

from __future__ import annotations

from datetime import datetime

from veille import temps
from veille.collecte.dates import heure_donnee
from veille.collecte.dedup import similaires, titre_normalise
from veille.edition import prompts
from veille.edition.modele import (
    CHAPITRES,
    CHIFFRES_VIDES,
    MAX_ESSENTIEL,
    MAX_SUJETS,
    MAX_VIDEOS,
    TITRES,
    valider_edition,
)
from veille.edition.reperes import chiffres_contredits
from veille.journal import Journal


class AucuneActualite(Exception):
    """Rien de retenu dans la fenêtre : pas d'édition (jamais d'édition vide)."""


def _classer(ia, articles: list[dict], journal: Journal) -> tuple[list[dict], list[str], str]:
    """Appel 1. Renvoie les sujets classés par importance et les vidéos retenues (R : 3 au plus,
    une par chaîne)."""
    par_id = {a["id"]: a for a in articles}
    res = ia.generer_json(
        prompts.prompt_classement(articles),
        prompts.SCHEMA_CLASSEMENT,
        systeme=prompts.LIGNE_EDITORIALE,
        normaliser=prompts.normaliser_classement,
    )
    inconnus = 0
    sujets: dict[tuple[str, str], dict] = {}
    videos: dict[str, int] = {}
    for c in res.donnees["articles"]:
        if c["id"] not in par_id:
            inconnus += 1  # identifiant inventé : ignoré
            continue
        if par_id[c["id"]].get("video"):
            if c["chapitre"] == "video":
                videos[c["id"]] = c.get("importance") or 1
            continue
        if c["chapitre"] in ("hors-ligne", "video"):
            continue
        cle = (c["chapitre"], c.get("sujet") or c["id"])
        s = sujets.setdefault(
            cle,
            {"chapitre": c["chapitre"], "rubrique": None, "articles": [], "importance": 1},
        )
        if c["id"] not in s["articles"]:
            s["articles"].append(c["id"])
        s["importance"] = max(s["importance"], c.get("importance") or 1)
        if c["chapitre"] == "eco-tunisie" and not s["rubrique"]:
            s["rubrique"] = c.get("rubrique") or "presse"
    if inconnus:
        journal.avertir("edition_ids_inconnus", f"{inconnus} identifiant(s) inconnus ignorés")
    retenus: list[dict] = []
    for cle, _ in CHAPITRES:
        du_chapitre = [s for s in sujets.values() if s["chapitre"] == cle]
        du_chapitre.sort(key=lambda s: (-s["importance"], -len(s["articles"])))
        retenus += du_chapitre[:MAX_SUJETS]
    for i, s in enumerate(retenus, 1):
        s["cle"] = f"s{i}"
    ordre = sorted(videos, key=lambda i: par_id[i].get("publie_le") or "", reverse=True)
    ordre.sort(key=lambda i: -videos[i])  # tri stable : importance d'abord, puis date
    chaines: set[str] = set()
    retenues = []
    for i in ordre:
        if par_id[i]["source"] not in chaines:
            chaines.add(par_id[i]["source"])
            retenues.append(i)
    return retenus, retenues[:MAX_VIDEOS], res.modele


TEXTE_SANS_RESUME = "Résumé non disponible."

# Sources qui ne publient que sur l'intelligence artificielle (`config/sources.yaml`, ou la
# configuration du back-office : mêmes identifiants). L'IA lue dans un média généraliste reste
# un sujet ordinaire : le classement ne la distingue pas de façon fiable.
SOURCES_IA = frozenset({"actuia", "the-decoder", "openai", "google-ia"})
MAX_IA = 5


def _sortir_ia(sujets: list[dict], par_id: dict) -> tuple[list[dict], list[dict]]:
    """(sujets restants, sujets « Intelligence artificielle »), ces derniers par importance.

    S'il ne restait aucun sujet, rien ne sort : l'essentiel se rédige à partir des sujets."""
    ia = [
        s
        for s in sujets
        if s["chapitre"] == "technologie"
        and all(par_id[i].get("source_id") in SOURCES_IA for i in s["articles"])
    ][:MAX_IA]
    restants = [s for s in sujets if s not in ia]
    return (restants, ia) if restants else (sujets, [])


def _resume_valable(texte: str | None, titres: set[str]) -> bool:
    """Un résumé vide, ou qui n'est qu'un titre recopié, n'en est pas un (R3)."""
    return bool((texte or "").strip()) and titre_normalise(texte) not in titres


def _titres_du_sujet(sujet: dict, redige: dict, par_id: dict, titres_fr: dict) -> set[str]:
    titres = [(redige.get(sujet["cle"]) or {}).get("titre")]
    for i in sujet["articles"]:
        titres += [par_id[i]["titre"], titres_fr.get(i)]
    return {titre_normalise(t) for t in titres if t}


def _completer_resumes(ia, sujets, redige, par_id, titres_fr, journal) -> set[str]:
    """Un seul nouvel essai pour les sujets sans résumé ; renvoie les clés restées sans résumé."""

    def manquants() -> list[dict]:
        return [
            s
            for s in sujets
            if not _resume_valable(
                (redige.get(s["cle"]) or {}).get("texte"),
                _titres_du_sujet(s, redige, par_id, titres_fr),
            )
        ]

    a_refaire = manquants()
    if a_refaire:
        try:
            res = ia.generer_json(
                prompts.prompt_resumes(a_refaire, par_id),
                prompts.SCHEMA_REDACTION,
                systeme=prompts.LIGNE_EDITORIALE,
            )
            for s in res.donnees["sujets"]:
                if any(x["cle"] == s["cle"] for x in a_refaire) and s["texte"].strip():
                    redige[s["cle"]] = {**redige.get(s["cle"], {}), **s}
        except Exception as exc:  # noqa: BLE001 - l'édition sort avec le titre seul
            journal.avertir("edition_resume_essai_echec", str(exc)[:160])
    restants = {s["cle"] for s in manquants()}
    if restants:
        journal.avertir(
            "edition_resume_manquant", f"{len(restants)} sujet(s) sans résumé", nb=len(restants)
        )
    return restants


def _deja_traite(precedentes: list[dict]) -> tuple[set[str], list[str]]:
    """Articles et titres déjà publiés dans les éditions précédentes du jour."""
    ids: set[str] = set()
    titres: list[str] = []
    for e in precedentes:
        for c in e.get("chapitres", []):
            for s in c.get("sujets", []):
                ids.update(s["articles"])
                titres.append(titre_normalise(s["titre"]))
                titres += [titre_normalise(e["articles"][i]["titre"]) for i in s["articles"]]
    return ids, titres


def _est_suite(sujet: dict, par_id: dict, ids: set[str], titres: list[str]) -> bool:
    if ids.intersection(sujet["articles"]):
        return True
    nouveaux = [titre_normalise(par_id[i]["titre"]) for i in sujet["articles"]]
    return any(similaires(n, t) for n in nouveaux for t in titres)


def _articles_tries(ids: list[str], par_id: dict[str, dict]) -> list[str]:
    return sorted(ids, key=lambda i: par_id[i].get("publie_le") or "", reverse=True)


def produire_edition(
    *,
    ia,
    articles: list[dict],
    type_enregistre: str,
    ident: str,
    maintenant: datetime,
    journal: Journal,
    marches: dict | None = None,
    ecart_max_chiffres_pct: float | None = None,
    format_version: int = 1,
    precedentes: list[dict] = (),
) -> dict:
    """Édition conforme au schéma de sa version (lève `AucuneActualite` ou `EditionInvalide`).

    L'édition de 13 h n'existe qu'en version 2. `precedentes` : éditions déjà sorties ce jour-là.

    `marches` (lot V3) : {"chiffres": [...], "tableaux": {chapitre: tableau}} ; sans lui, les
    quatre chiffres valent `null` et les chapitres n'ont pas de tableau.
    """
    midi = type_enregistre == "midi"
    ids_vus, titres_vus = _deja_traite(precedentes)
    if format_version == 1:
        articles = [a for a in articles if not a.get("video")]
    if midi:  # seulement le neuf depuis le matin
        ids_vus |= {v["url"] for e in precedentes for v in [*e.get("videos", []), *e.get("ia", [])]}
        articles = [a for a in articles if a["id"] not in ids_vus and a["url"] not in ids_vus]
    if not articles:
        raise AucuneActualite("aucun article dans la fenêtre")
    par_id = {a["id"]: a for a in articles}
    articles = [{**a, "chapitre": "video", "resume": ""} if a.get("video") else a for a in articles]
    sujets, videos, modele = _classer(ia, articles, journal)
    if midi:
        sujets = [s for s in sujets if not _est_suite(s, par_id, ids_vus, titres_vus)]
    if not sujets:
        raise AucuneActualite("aucun article retenu par le classement")

    ia_titres: list[str] = []
    if format_version == 2 and not midi:
        sujets, a_part = _sortir_ia(sujets, par_id)
        ia_titres = [_articles_tries(s["articles"], par_id)[0] for s in a_part]

    cites = [i for s in sujets for i in s["articles"]]
    a_traduire = [i for i in cites + ia_titres + videos if par_id[i]["langue"] != "fr"]
    res = ia.generer_json(
        prompts.prompt_redaction(sujets, par_id, a_traduire, videos, ia_titres),
        prompts.SCHEMA_REDACTION,
        systeme=prompts.LIGNE_EDITORIALE,
    )
    modele = res.modele
    redige = {s["cle"]: s for s in res.donnees["sujets"]}
    titres_fr = {
        t["id"]: t["titre"].strip() for t in res.donnees.get("titres_fr", []) if t["id"] in par_id
    }

    sans_resume = _completer_resumes(ia, sujets, redige, par_id, titres_fr, journal)

    a_verifier = set()
    for s in sujets:  # R5
        r = redige.get(s["cle"]) or {}
        texte = f"{r.get('titre', '')}. {r.get('texte', '')}"
        cles = chiffres_contredits(
            texte, (marches or {}).get("chiffres") or [], ecart_max_chiffres_pct
        )
        if cles:
            a_verifier.add(s["cle"])
            journal.avertir("edition_chiffre_a_verifier", f"{s['cle']} : {', '.join(cles)}")

    chapitres = []
    for cle, titre in CHAPITRES:
        du_chapitre = []
        for s in (x for x in sujets if x["chapitre"] == cle):
            r = redige.get(s["cle"])
            premier = par_id[s["articles"][0]]
            ligne = {
                "titre": (r or {}).get("titre") or titres_fr.get(premier["id"]) or premier["titre"],
                "texte": TEXTE_SANS_RESUME if s["cle"] in sans_resume else r["texte"].strip(),
                "articles": _articles_tries(s["articles"], par_id),
            }
            if cle == "eco-tunisie":
                ligne["rubrique"] = s["rubrique"]
                ligne["impact_menage"] = (r or {}).get("impact_menage") or None
            elif (r or {}).get("impact_menage"):  # R6 : tout sujet tunisien, pas seulement ici
                ligne["impact_menage"] = r["impact_menage"]
            if format_version == 2:
                ligne["resume_manquant"] = s["cle"] in sans_resume
                if s["cle"] in a_verifier:
                    ligne["chiffre_a_verifier"] = True
                if type_enregistre != "matin" and precedentes:
                    suite = _est_suite(s, par_id, ids_vus, titres_vus)
                    ligne["etat"] = "suite" if suite else "nouveau"
            du_chapitre.append(ligne)
        tableau = ((marches or {}).get("tableaux") or {}).get(cle)
        a_part = cle == "technologie" and bool(ia_titres)
        if du_chapitre or tableau or a_part:  # un chapitre sans sujet garde son tableau fixe
            chapitres.append(
                {"cle": cle, "titre": titre, "tableau": tableau, "sujets": du_chapitre}
            )

    par_cle = {s["cle"]: s for s in sujets}
    essentiel = []
    for point in res.donnees["essentiel"][:MAX_ESSENTIEL]:
        ids = []
        for k in point["sujets"]:
            ids += par_cle[k]["articles"] if k in par_cle else []
        ids = list(dict.fromkeys(ids))
        if ids and point["texte"].strip():
            essentiel.append(
                {"texte": point["texte"].strip(), "articles": _articles_tries(ids, par_id)}
            )
    if not essentiel:  # « Toujours présent » : repli sur les premiers sujets
        journal.avertir("edition_essentiel_repli", "essentiel vide, repli sur les premiers sujets")
        for c in chapitres:
            essentiel += [{"texte": s["titre"], "articles": s["articles"][:1]} for s in c["sujets"]]
        essentiel = essentiel[:3]

    utilises = {i for c in chapitres for s in c["sujets"] for i in s["articles"]}
    utilises |= {i for p in essentiel for i in p["articles"]}
    carte = {}
    for i in sorted(utilises):
        a = par_id[i]
        entree = {
            "titre": titres_fr.get(i) or a["titre"],
            "source": a["source"],
            "url": a["url"],
            "url_traduite": a.get("url_traduite"),
            "publie_le": a.get("publie_le"),
            "langue": a["langue"],
            "payant": bool(a["payant"]),
        }
        if format_version == 2:
            # les articles enregistrés avant R4 n'ont pas le repère : on relit leur date
            donnee = heure_donnee(a.get("publie_le"))
            entree["heure_connue"] = donnee and a.get("heure_connue") is not False
        if a["langue"] != "fr":
            entree["titre_origine"] = a.get("titre_origine") or a["titre"]
        carte[i] = entree

    edition = {
        "version": format_version,
        "id": ident,
        "date": ident[:10],
        "edition": type_enregistre,
        "genere_le": temps.en_tunis(maintenant).replace(microsecond=0).isoformat(),
        "modele": modele,
        "chiffres": (marches or {}).get("chiffres")
        or [
            {**c, "valeur": None, "variation_pct": None, "source_url": None, "au": None}
            for c in CHIFFRES_VIDES
        ],
        "essentiel": essentiel,
        "chapitres": chapitres,
        "articles": carte,
    }
    if format_version == 2:
        edition["videos"] = [
            {
                "titre": titres_fr.get(i) or par_id[i]["titre"],
                "titre_origine": par_id[i]["titre"] if par_id[i]["langue"] != "fr" else None,
                "chaine": par_id[i]["source"],
                "url": par_id[i]["url"],
                "publie_le": par_id[i].get("publie_le"),
                "langue": par_id[i]["langue"],
            }
            for i in videos
        ]
    if ia_titres:
        edition["ia"] = [
            {
                "titre": titres_fr.get(i) or par_id[i]["titre"],
                "titre_origine": par_id[i]["titre"] if par_id[i]["langue"] != "fr" else None,
                "source": par_id[i]["source"],
                "url": par_id[i]["url"],
                "publie_le": par_id[i].get("publie_le"),
                "langue": par_id[i]["langue"],
                "payant": bool(par_id[i]["payant"]),
            }
            for i in ia_titres
        ]
    valider_edition(edition)
    journal.info("edition_produite", ident, sujets=len(sujets), articles=len(carte), modele=modele)
    return edition


__all__ = ["AucuneActualite", "produire_edition", "TITRES"]
