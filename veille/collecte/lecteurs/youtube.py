"""Flux public d'une chaîne YouTube : seul le titre est lu (aucun résumé, aucune image)."""

from __future__ import annotations

from veille.collecte.article import Article, depuis_source, nettoyer_espaces
from veille.collecte.lecteurs.rss import date_entree, entrees

MAX_VIDEOS = 5  # les plus récentes suffisent : une seule par chaîne est retenue


def lire_youtube(contenu: bytes, source: dict) -> list[Article]:
    articles = []
    for e in entrees(contenu, source)[:MAX_VIDEOS]:
        titre, lien = nettoyer_espaces(e.get("title")), (e.get("link") or "").strip()
        if titre and lien.startswith("https://www.youtube.com/"):
            articles.append(
                depuis_source(source, titre, lien, publie_le=date_entree(e), video=True)
            )
    return articles
