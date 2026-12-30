"""Lecteur HTML générique : liens du même site dont le texte ressemble à un titre.

Repris de `get_articles` de l'ancien `monitor.py`. Sert aux sites sans flux exploitable (presse
tunisienne). Une date n'est lue que si l'adresse de l'article la porte (/2026/12/24/) ; sinon
l'orchestrateur date l'article à sa première observation.
"""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from veille.collecte.article import Article, depuis_source, nettoyer_espaces
from veille.collecte.dates import lire_date

LONGUEUR_MIN_TITRE = 30
MAX_ARTICLES = 80
TITRES_IGNORES = ("Information économique et financière", "Bloomberg LEI")
_DATE_DANS_L_ADRESSE = re.compile(r"/(20\d\d)/(\d\d)/(\d\d)/")


_IL_Y_A = r"il y a\s+\d+\s*(?:min(?:ute)?s?|h(?:eures?)?|jours?)\b"
_RESTES = re.compile(
    rf"^(?:{_IL_Y_A}\s*[-–|:]?\s*)+|(?:\s*[-–|]?\s*(?:{_IL_Y_A}|lire la suite\W*))+$",
    re.IGNORECASE,
)


def _sans_restes(titre: str) -> str:
    """Retire les restes de page (« Il y a 1 heure », « Lire la suite ») collés au titre."""
    return _RESTES.sub("", titre).strip()


def _date_de_l_adresse(url: str) -> str | None:
    m = _DATE_DANS_L_ADRESSE.search(urlsplit(url).path)
    return lire_date("-".join(m.groups())) if m else None


def _domaine(url: str) -> str:
    return urlsplit(url).netloc.lower().removeprefix("www.")


def _liens(soupe, selecteur: str | None):
    """Tous les liens de la page, ou seulement ceux compris dans le sélecteur CSS de la source
    (champ facultatif du document de configuration, réservé à ce type)."""
    if not selecteur:
        return soupe.find_all("a", href=True)
    try:
        zones = soupe.select(selecteur)
    except Exception as exc:  # noqa: BLE001 - soupsieve lève plusieurs types de SelectorSyntaxError
        from veille.collecte.lecteurs import ErreurLecture

        raise ErreurLecture("sélecteur CSS invalide") from exc
    liens = []
    for zone in zones:
        if zone.name == "a" and zone.get("href"):
            liens.append(zone)
        liens += zone.find_all("a", href=True)
    return list(dict.fromkeys(liens))  # sans doublon, ordre de la page


def lire_html(contenu: bytes, source: dict) -> list[Article]:
    soupe = BeautifulSoup(contenu, "lxml")
    base = source["url"]
    articles: dict[str, Article] = {}
    for a in _liens(soupe, source.get("selecteur")):
        href = a["href"].strip()
        if href.startswith(("mailto:", "javascript:", "tel:", "#")):
            continue
        url = urljoin(base, href).split("#")[0]
        if _domaine(url) != _domaine(base) or url.rstrip("/") == base.rstrip("/"):
            continue
        titre = _sans_restes(nettoyer_espaces(a.get_text(" ")))
        if not titre and url.lower().endswith(".pdf"):
            titre = url.rsplit("/", 1)[-1].rsplit(".", 1)[0].replace("_", " ")
        if len(titre) < LONGUEUR_MIN_TITRE or titre in TITRES_IGNORES:
            continue
        article = depuis_source(source, titre[:200], url, publie_le=_date_de_l_adresse(url))
        articles.setdefault(url, article)
    return list(articles.values())[:MAX_ARTICLES]
