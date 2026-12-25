"""Essai de lecture de sources : une requête par adresse, rien n'est écrit ni envoyé.

Usage : python outils/essai_lecture.py
N'affiche que des mesures (statut, format, nombre d'entrées, date la plus récente).
Aucun secret, aucune IA, aucun message. Un refus est affiché tel quel, jamais contourné.
"""

from __future__ import annotations

import calendar
import re
import time
from datetime import UTC, datetime

import feedparser
import requests
from bs4 import BeautifulSoup

AGENT = "essai-lecture-sources/1.0"
YT = "https://www.youtube.com/feeds/videos.xml?channel_id="
NEWS = "https://news.google.com/rss/search?q="

SOURCES = [
    ("bct-actualites", "html", "https://www.bct.gov.tn/bct/siteprod/index.jsp"),
    ("bct-circulaires", "html", "https://www.bct.gov.tn/bct/siteprod/page.jsp?id=226"),
    ("cmf-accueil", "html", "https://www.cmf.tn/"),
    ("cmf-avis", "html", "https://www.cmf.tn/?q=avis-et-d-cisions-du-cmf"),
    ("cmf-communiques", "html", "https://www.cmf.tn/?q=informations-des-soci-t-s"),
    ("economiste-maghrebin", "flux", "https://www.leconomistemaghrebin.com/feed/"),
    ("finextra", "flux", "https://www.finextra.com/rss/headlines.aspx"),
    ("google-news", "flux", NEWS + "Tunisia+Fitch&hl=en&gl=US&ceid=US:en"),
    ("terafinances", "html", "https://terafinances.com/tous-les-articles.php"),
    ("challenges-tn", "flux", "https://challenges.tn/feed/"),
    ("bce", "flux", "https://www.ecb.europa.eu/rss/press.html"),
    ("rfi-economie", "flux", "https://www.rfi.fr/fr/%C3%A9conomie/rss"),
    ("euronews-business", "flux", "https://www.euronews.com/rss?level=vertical&name=business"),
    ("actuia", "flux", "https://www.actuia.com/feed/"),
    ("the-decoder", "flux", "https://the-decoder.com/feed/"),
    ("openai", "flux", "https://openai.com/news/rss.xml"),
    ("google-ia", "flux", "https://blog.google/technology/ai/rss/"),
    ("yt-monde-numerique", "flux", YT + "UCCIkoLQtAmmfV-Hy1bgd58Q"),
    ("yt-shubham-sharma", "flux", YT + "UCLKx4-_XO5sR0AO0j8ye7zQ"),
    ("yt-ludo-salenne", "flux", YT + "UCnnYqSNKKygemgmxC9PyLTw"),
    ("yt-google-deepmind", "flux", YT + "UCP7jMXSY2xbc3KCAE0MHQ-A"),
    ("yt-two-minute-papers", "flux", YT + "UCbfYPyITQ-7l4upoX8nvctg"),
]

DATE = re.compile(r"(?<!\d)(\d{1,2})[/-](\d{1,2})[/-](20\d\d)(?!\d)")


def mesurer_flux(contenu: bytes) -> str:
    flux = feedparser.parse(contenu)
    dates = [
        calendar.timegm(d)
        for e in flux.entries
        if (d := e.get("published_parsed") or e.get("updated_parsed"))
    ]
    if not flux.entries:
        return "aucune entrée lisible"
    maintenant = time.time()
    futures = sum(1 for d in dates if d > maintenant + 3600)
    passees = [d for d in dates if d <= maintenant + 3600]
    recente = datetime.fromtimestamp(max(passees), UTC).isoformat() if passees else "?"
    return (
        f"{flux.version or 'flux'}, {len(flux.entries)} entrées, "
        f"plus récente {recente}, dates futures {futures}"
    )


def mesurer_html(contenu: bytes, encodage: str | None) -> str:
    soupe = BeautifulSoup(contenu, "lxml")
    texte = soupe.get_text(" ")
    aujourdhui = datetime.now(UTC).date().isoformat()
    dates = [f"{a}-{int(m):02d}-{int(j):02d}" for j, m, a in DATE.findall(texte)]
    recente = max((d for d in dates if d <= aujourdhui), default="?")
    return (
        f"page, encodage {soupe.original_encoding} (annoncé {encodage}), "
        f"{len(soupe.find_all('a', href=True))} liens, date la plus récente {recente}, "
        f"caractères cassés {len(re.findall('Ã.|â€', texte))}"
    )


def main() -> int:
    for nom, genre, url in SOURCES:
        try:
            r = requests.get(url, headers={"User-Agent": AGENT}, timeout=30)
        except requests.RequestException as exc:
            print(f"{nom} | ÉCHEC {type(exc).__name__}")
            time.sleep(2)
            continue
        type_ = r.headers.get("Content-Type", "?")
        suite = ""
        if r.status_code == 200:
            suite = (
                mesurer_flux(r.content) if genre == "flux" else mesurer_html(r.content, r.encoding)
            )
        print(f"{nom} | HTTP {r.status_code} | {type_} | {len(r.content)} o | {suite}")
        time.sleep(2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
