"""TeraFinances (pas de flux) : la page « tous les articles » donne date, heure, rubrique et lien.

Ne sont pas repris les contenus qui ne sont pas de l'information : portefeuilles types, analyses
techniques, recommandations, formations et communiqués de société.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from veille.collecte.article import Article, depuis_source, nettoyer_espaces
from veille.collecte.dates import lire_date

RUBRIQUES_ECARTEES = ("portefeuille", "technique", "consensus", "communiqu", "formation")
_TITRES_ECARTES = re.compile(
    r"analyse technique|portefeuille type|recommand|\bformations? (?:boursières?|en bourse)\b",
    re.IGNORECASE,
)


def lire_terafinances(contenu: bytes, source: dict) -> list[Article]:
    soupe = BeautifulSoup(contenu, "lxml")
    articles = []
    for element in soupe.select("li.tf-archive-item"):
        lien = element.select_one("a.tf-archive-link")
        titre = element.select_one(".tf-archive-title")
        if not lien or not titre or not lien.get("href"):
            continue
        rubrique = titre.select_one(".tf-archive-category-inline")
        nom_rubrique = nettoyer_espaces(rubrique.extract().get_text(" ")) if rubrique else ""
        texte = nettoyer_espaces(titre.get_text(" "))
        if any(r in nom_rubrique.lower() for r in RUBRIQUES_ECARTEES):
            continue
        if not texte or _TITRES_ECARTES.search(texte):
            continue
        date = element.select_one("time")
        articles.append(
            depuis_source(
                source,
                texte[:200],
                urljoin(source["url"], lien["href"]),
                publie_le=lire_date(date.get("datetime")) if date else None,
            )
        )
    return articles
