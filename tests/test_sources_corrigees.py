"""Corrections de lecture des sources (pages réduites, titres inventés, aucun réseau)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from tests.conftest import FausseReponse
from tests.test_lecteurs import source
from tests.test_orchestrateur import ClientParUrl, lancer
from veille.collecte.accents import reparer, reparer_lignes_bct
from veille.collecte.dates import heure_donnee
from veille.collecte.filtre import Filtre
from veille.collecte.lecteurs import lire
from veille.collecte.orchestrateur import collecter
from veille.config import RACINE, charger_regles_filtre, charger_sources
from veille.etat import EtatLocal
from veille.ia import ErreurIa, Gemini
from veille.journal import Journal

FIX = Path(__file__).parent / "fixtures"
CIRC_URL = "https://www.bct.gov.tn/bct/siteprod/page.jsp?id=226"


def page(nom):
    return (FIX / nom).read_bytes()


def test_s1_circulaires_en_paragraphes_lues_et_pied_de_page_ecarte():
    s = source("bct-circulaires", "bct", CIRC_URL)
    articles = {
        a.url.rsplit("/", 1)[-1]: a for a in lire(s, page("bct_circulaires_paragraphes.html"))
    }
    assert set(articles) == {"Cir_2016_10_fr.pdf", "Cir_2026_12_ar.pdf", "Cir_2026_11_fr.pdf"}
    assert articles["Cir_2026_12_ar.pdf"].publie_le == "2026-11-11T00:00:00+01:00"


def test_s1_changement_de_lecture_sans_vague_d_alertes(tmp_path):
    etat, envoyes = EtatLocal(tmp_path), []
    etat.modifier_json(
        "state/sources.json",
        lambda d: {"bct-circulaires": {"premier_passage": "2026-11-01T00:00:00+01:00"}},
        defaut={},
    )
    s = source("bct-circulaires", "bct", CIRC_URL, alerte=True, filtre=False)
    client = ClientParUrl(
        {CIRC_URL: FausseReponse(200, contenu=page("bct_circulaires_paragraphes.html"))}
    )
    maintenant = datetime(2026, 11, 14, 9, 0, tzinfo=UTC)
    rapport, _ = lancer(client, etat, maintenant, sources=(s,), envoyes=envoyes)
    assert envoyes == [] and rapport.nouveaux == 0
    assert etat.lire_json("state/sources.json")["bct-circulaires"]["revision"] == 2


def test_s2_s3_la_page_precise_du_cmf_passe_avant_l_accueil(tmp_path):
    accueil_url, avis_url = "https://www.cmf.tn/", "https://www.cmf.tn/?q=avis-essai"
    ligne = (
        '<div class="view-content"><div class="views-row"><h2><a href="/?q=decision-1">'
        "Avis d'essai sur une opération inventée</a></h2>"
        '<span class="date-display-single" content="2026-11-14T08:00:00+01:00"></span></div></div>'
    )
    page_cmf = FausseReponse(200, contenu=f"<html><body>{ligne}</body></html>".encode())
    etat, envoyes = EtatLocal(tmp_path), []
    etat.modifier_json(
        "state/sources.json",
        lambda d: {i: {"premier_passage": "2026-11-01T00:00:00+01:00"} for i in ("a", "b")},
        defaut={},
    )
    sources = (
        source("a", "cmf", accueil_url, filtre=False),
        source("b", "cmf", avis_url, alerte=True, filtre=False),
    )
    client = ClientParUrl({accueil_url: page_cmf, avis_url: page_cmf})
    maintenant = datetime(2026, 11, 14, 9, 0, tzinfo=UTC)
    rapport, _ = lancer(client, etat, maintenant, sources=sources, envoyes=envoyes)
    assert rapport.nouveaux == 1 and len(envoyes) == 1 and "<b>B</b>" in envoyes[0][1]


def test_s5_page_d_accueil_date_lue_dans_l_adresse():
    html = (
        '<a href="/2026/12/24/premier-titre-invente/">Premier titre inventé pour ce test de lecture</a>'
        '<a href="/rubrique/essai/">Deuxième titre inventé, sans date dans son adresse</a>'
    )
    s = source("e", "html-generique", "https://www.exemple.tn/")
    a, b = lire(s, html.encode())
    assert a.publie_le == "2026-12-24T00:00:00+01:00" and b.publie_le is None


def test_s8_page_bct_lue_en_utf_8_malgre_l_annonce_iso_8859_1():
    html = (
        '<html><head><meta charset="iso-8859-1"></head><body><div class="slider-content">'
        '<div class="date">14-11-2026</div><div class="description">Réserves d’été à vérifier</div>'
        '<a href="actualites.jsp?id=1">Lire</a></div></body></html>'
    )
    s = source("bct", "bct", "https://www.bct.gov.tn/bct/siteprod/index.jsp")
    assert lire(s, html.encode("utf-8"))[0].titre == "Réserves d’été à vérifier"


def test_s8_titres_deja_enregistres_repares_et_texte_sain_intact():
    abime = "Réserves d’été".encode().decode("cp1252")
    assert reparer(abime) == "Réserves d’été"
    for sain in ("Réserves d’été", "Âge et Â", "Titre simple", "بلاغ"):
        assert reparer(sain) == sain
    ligne = json.dumps({"source_id": "bct-actualites", "titre": abime}, ensure_ascii=False)
    autre = json.dumps({"source_id": "tap", "titre": abime}, ensure_ascii=False)
    premiere, seconde = reparer_lignes_bct(f"{ligne}\n{autre}\n").splitlines()
    assert json.loads(premiere)["titre"] == "Réserves d’été" and seconde == autre


def test_s9_date_future_refusee_date_de_collecte_gardee(tmp_path):
    flux = (
        '<rss version="2.0"><channel><item><title>Annonce inventée d\'un salon à venir</title>'
        "<link>https://exemple.tn/salon</link><pubDate>Mon, 01 Mar 2027 09:00:00 GMT</pubDate>"
        "</item></channel></rss>"
    )
    url = "https://exemple.tn/feed"
    etat = EtatLocal(tmp_path)
    etat.modifier_json(
        "state/sources.json",
        lambda d: {"f": {"premier_passage": "2026-11-01T00:00:00+01:00"}},
        defaut={},
    )
    client = ClientParUrl({url: FausseReponse(200, contenu=flux.encode())})
    maintenant = datetime(2026, 11, 14, 9, 0, tzinfo=UTC)
    lancer(client, etat, maintenant, sources=(source("f", "rss", url, filtre=False),), envoyes=[])
    article = json.loads(etat.lire("articles/2026-11-14.jsonl").splitlines()[0])
    assert article["publie_le"].startswith("2026-11-14")


class _ClientScenario:
    """Réponses successives par adresse (la dernière est répétée)."""

    def __init__(self, **scenarios):
        self.scenarios = scenarios

    def get(self, url, **kw):
        liste = self.scenarios["page" if "/articles/" in url else "flux"]
        return liste.pop(0) if len(liste) > 1 else liste[0]


FLUX_GN = (
    '<rss version="2.0"><channel><item><title>Titre inventé relayé par la recherche</title>'
    "<link>https://news.google.com/rss/articles/abc</link>"
    "<pubDate>Sat, 14 Nov 2026 07:00:00 GMT</pubDate></item></channel></rss>"
).encode()
GN = "https://news.google.com/rss/search?q=essai"
MATIN = datetime(2026, 11, 14, 9, 0, tzinfo=UTC)


def _passage(tmp_path, client):
    pauses, etat = [], EtatLocal(tmp_path)
    etat.modifier_json(
        "state/sources.json",
        lambda d: {"g": {"premier_passage": "2026-11-01T00:00:00+01:00"}},
        defaut={},
    )
    rapport = collecter(
        sources=[source("g", "google-news", GN, filtre=False)],
        client=client,
        journal=Journal(sortie=lambda _: None),
        etat=etat,
        filtre=Filtre(charger_regles_filtre()),
        maintenant=MATIN,
        attendre=pauses.append,
    )
    return rapport, pauses, etat.lire_json("state/sources.json")["g"]


def test_s10_flux_refuse_un_nouvel_essai_espace_puis_en_panne(tmp_path):
    rapport, pauses, st = _passage(tmp_path, _ClientScenario(flux=[FausseReponse(429)]))
    assert pauses == [60] and st["en_panne_depuis"] and rapport.sources_en_erreur["g"] == "HTTP 429"


def test_s10_flux_refuse_puis_repondant_n_est_pas_en_panne(tmp_path):
    client = _ClientScenario(
        flux=[FausseReponse(503), FausseReponse(200, contenu=FLUX_GN)],
        page=[FausseReponse(404)],
    )
    rapport, pauses, st = _passage(tmp_path, client)
    assert pauses == [60] and "en_panne_depuis" not in st and rapport.sources_ok == 1


def test_s11_liens_refuses_un_essai_espace_puis_arret(tmp_path):
    client = _ClientScenario(
        flux=[FausseReponse(200, contenu=FLUX_GN)], page=[FausseReponse(429, texte="")]
    )
    rapport, pauses, st = _passage(tmp_path, client)
    assert pauses == [60] and st["en_panne_depuis"] and rapport.resolutions_echec == 1


def test_s12_gemini_surcharge_temps_borne_puis_secours():
    temps_ecoule, appels = [0.0], []

    class Surcharge:
        def get(self, url, **kw):
            return FausseReponse(500)

        def post(self, url, **kw):
            appels.append(kw["timeout"])
            temps_ecoule[0] += 100
            return FausseReponse(503, texte="overloaded")

    pauses = []
    g = Gemini(
        "cle",
        Surcharge(),
        Journal(sortie=lambda _: None),
        sleep=pauses.append,
        budget_s=240,
        horloge=lambda: temps_ecoule[0],
    )
    g._modeles = ["m1-flash", "m2-flash"]
    with pytest.raises(ErreurIa):
        g.generer("essai")
    assert appels == [180, 140, 40] and pauses == [10]


def test_r4_heure_connue_seulement_si_le_site_la_donne():
    assert heure_donnee("2026-12-24T16:01:00+01:00")
    assert not heure_donnee("2026-12-24T00:00:00+01:00")  # date seule sur la page
    assert not heure_donnee("2026-12-24T01:00:00+01:00")  # date seule dans un flux (minuit UTC)
    assert not heure_donnee(None)


def test_terafinances_date_heure_et_contenus_ecartes():
    s = source("t", "terafinances", "https://terafinances.com/tous-les-articles.php")
    (a,) = lire(s, page("terafinances.html"))
    assert a.titre == "Une société inventée annonce un marché"
    assert a.url == "https://terafinances.com/titre-invente-1"
    assert a.publie_le == "2026-12-24T16:01:47+01:00"


def test_youtube_titres_seulement_marques_video():
    s = source("yt", "youtube", "https://www.youtube.com/feeds/videos.xml?channel_id=x")
    videos = lire(s, page("youtube.xml"))
    assert len(videos) == 2 and all(v.video and not v.resume for v in videos)
    assert videos[1].url == "https://www.youtube.com/shorts/bbbbbbbbbbb"


def test_apres_l_essai_depuis_github_seules_les_chaines_youtube_restent_en_pause():
    sources = charger_sources(RACINE / "config" / "sources.yaml")
    en_pause = [s for s in sources if not s["actif"]]
    assert len(en_pause) == 5 and all(s["type"] == "youtube" for s in en_pause)  # HTTP 503
