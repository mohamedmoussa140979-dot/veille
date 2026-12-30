"""Format v2, édition de 13 h, « suite du matin », vidéos (IA simulée, titres inventés)."""

import json
from datetime import UTC, datetime

import pytest

from tests.conftest import FausseReponse, FauxClient
from tests.test_edition import CLASSEMENT_OK, FauxIa, art, classement
from tests.test_edition import redaction as red_complete
from tests.test_edition_cli import avec_ia, env  # noqa: F401 - `env` est une fixture
from veille.config import charger_parametres
from veille.edition import __main__ as cli
from veille.edition.envoi import envoyer_edition
from veille.edition.fenetre import calculer_fenetre, type_depuis_cron
from veille.edition.generation import AucuneActualite, produire_edition
from veille.edition.modele import valider_edition
from veille.journal import Journal

MIDI = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)


def video(i, chaine, langue="en", jour=16):
    return art(
        f"a{i}", langue=langue, source=chaine, video=True,
        url=f"https://www.youtube.com/watch?v={i}", url_traduite=None,
        publie_le=f"2026-11-{jour}T10:00:00+01:00", titre=f"Vidéo inventée {i}",
    )  # fmt: skip


def redaction(n=1, **kw):
    return {
        "essentiel": [{"texte": "Point", "sujets": ["s1"]}],
        "sujets": [{"cle": f"s{i}", "titre": f"T{i}", "texte": f"X{i}"} for i in range(1, n + 1)],
        **kw,
    }


def produire(articles, reponses, type_="matin", **kw):
    ia = FauxIa(*reponses)
    ed = produire_edition(
        ia=ia, articles=articles, type_enregistre=type_, ident=f"2026-11-17-{type_}",
        maintenant=MIDI, journal=Journal(sortie=lambda _: None), format_version=2, **kw,
    )  # fmt: skip
    return ed, ia


def matin():
    ed, _ = produire(
        [art("a1", titre="Une banque inventée relève son capital")],
        [classement(("a1", "bourse-entreprises", "capital", 2)), redaction()],
    )
    return ed


def test_v2_champs_attendus_et_v1_inchangee():
    ed = matin()
    valider_edition(ed)
    sujet = ed["chapitres"][0]["sujets"][0]
    assert ed["version"] == 2 and ed["videos"] == [] and sujet["resume_manquant"] is False
    assert ed["articles"]["a1"]["heure_connue"] is True and "etat" not in sujet


def test_videos_trois_au_plus_une_par_chaine_ia_seulement_et_jamais_un_sujet():
    videos = [video(2, "C1"), video(3, "C1", jour=15), video(4, "C2"), video(5, "C3")]
    videos += [video(6, "C4", jour=12), video(7, "C5")]
    cl = classement(
        ("a1", "technologie", "x", 2),
        *[(f"a{i}", "video", None, 2) for i in (2, 3, 4, 5, 6)],
        ("a7", "international", "intrus", 3),  # une vidéo classée en actualité est ignorée
    )
    titres = [{"id": "a2", "titre": "Titre français inventé"}]
    ed, ia = produire([art("a1"), *videos], [cl, redaction(titres_fr=titres)])
    assert [v["chaine"] for v in ed["videos"]] == ["C1", "C2", "C3"]
    assert ed["videos"][0]["titre"] == "Titre français inventé"
    assert ed["videos"][0]["titre_origine"] == "Vidéo inventée 2"
    assert list(ed["articles"]) == ["a1"] and "VIDÉOS" in ia.prompts[0]
    assert "a_traduire : a2, a4, a5" in ia.prompts[1]


def test_r7_le_soir_dit_nouveau_ou_suite_du_matin():
    articles = [
        art("a1", titre="Une banque inventée relève son capital"),
        art("a2", titre="Un tout autre sujet sans rapport aucun"),
    ]
    cl = classement(
        ("a1", "eco-tunisie", "x", 3, "presse"), ("a2", "eco-tunisie", "y", 1, "presse")
    )
    ed, _ = produire(articles, [cl, redaction(2)], "soir", precedentes=[matin()])
    assert [s["etat"] for s in ed["chapitres"][0]["sujets"]] == ["suite", "nouveau"]


def test_13h_seulement_le_neuf():
    meme_fait = art("a2", titre="Une banque inventée relève son capital")
    neuf = art("a3", titre="Un tout autre sujet sans rapport aucun")
    cl = classement(
        ("a2", "eco-tunisie", "x", 3, "presse"), ("a3", "eco-tunisie", "y", 2, "presse")
    )
    ed, _ = produire(
        [art("a1"), meme_fait, neuf], [cl, redaction(1)], "midi", precedentes=[matin()]
    )
    valider_edition(ed)
    assert ed["id"] == "2026-11-17-midi" and list(ed["articles"]) == ["a3"]


def test_13h_rien_de_neuf_pas_d_edition():
    with pytest.raises(AucuneActualite):
        produire([art("a1")], [], "midi", precedentes=[matin()])


def test_13h_fenetre_depuis_le_matin_et_le_soir_couvre_toute_la_journee():
    hist = [
        {"id": "2026-11-17-matin", "fin": "2026-11-17T07:30:00+01:00"},
        {"id": "2026-11-17-midi", "fin": "2026-11-17T13:00:00+01:00"},
    ]
    soir = datetime(2026, 11, 17, 17, 30, tzinfo=UTC)
    assert calculer_fenetre("midi", MIDI, hist[:1])[0].hour == 7
    assert calculer_fenetre("soir", soir, hist)[0].hour == 7
    assert type_depuis_cron("0 12 * * 1-5") == "midi"


@pytest.mark.parametrize(
    "edition, essais, resultat", [("matin", 2, "envoye"), ("midi", 1, "echec")]
)
def test_serveur_pas_a_jour_renvoi_en_version_1_sauf_13h(monkeypatch, edition, essais, resultat):
    monkeypatch.setenv("MIZENITI_INGEST_TOKEN", "jeton-de-test")
    ed = matin()
    ed["edition"] = edition
    client = FauxClient([FausseReponse(400), FausseReponse(200)])
    journal = Journal(sortie=lambda _: None)
    corps = json.dumps(ed)
    assert envoyer_edition(client, charger_parametres(), corps, ed["id"], journal) == resultat
    assert len(client.appels) == essais
    if essais == 2:
        ancien = json.loads(client.appels[1]["data"])
        assert ancien["version"] == 1 and "videos" not in ancien
        valider_edition(ancien)


def test_13h_de_bout_en_bout_sans_telegram_par_defaut(env):  # noqa: F811
    etat, envoyes, mp = env
    avec_ia(mp, CLASSEMENT_OK, red_complete())
    assert cli.main(["--type", "matin", "--heures", "24"]) == 0
    avant = len(envoyes)
    mp.setattr("veille.temps.maintenant", lambda: MIDI)
    assert cli.main(["--type", "midi"]) == 0  # rien de neuf : ni fichier ni message
    assert etat.lire("editions/2026-11-17-midi.json") is None and len(envoyes) == avant
    neuf = art("a9", titre="Un tout autre sujet sans rapport aucun")
    ligne = json.dumps(neuf | {"vu_le": "2026-11-17T11:00:00+01:00"})
    etat.ajouter_lignes("articles/2026-11-17.jsonl", [ligne])
    avec_ia(mp, classement(("a9", "eco-tunisie", "neuf", 2, "presse")), redaction())
    assert cli.main(["--type", "midi"]) == 0
    edition = json.loads(etat.lire("editions/2026-11-17-midi.json"))
    assert edition["version"] == 2 and list(edition["articles"]) == ["a9"]
    assert len(envoyes) == avant


def test_r4_heure_inconnue_pour_un_ancien_article_a_minuit():
    ancien = art("a1", publie_le="2026-11-16T00:00:00+01:00")
    cl = classement(("a1", "bourse-entreprises", "x", 2))
    ed, _ = produire([ancien], [cl, redaction()])
    assert ed["articles"]["a1"]["heure_connue"] is False
