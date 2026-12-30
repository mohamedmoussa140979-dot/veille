"""Règles R1 à R7 des éditions (IA simulée, titres inventés, aucun réseau)."""

from datetime import UTC, datetime

from tests.test_edition import FauxIa, art, classement, produire
from tests.test_lecteurs import source
from veille.collecte.lecteurs import lire
from veille.edition import prompts
from veille.edition.fenetre import fichier_et_id
from veille.edition.reperes import chiffres_contredits


def _un_chapitre(n):
    articles = [art(f"a{i}") for i in range(1, 10)]
    lignes = [(f"a{i}", "eco-tunisie", f"sujet{i}", 2, "presse") for i in range(1, n + 1)]
    lignes += [("a9", "international", "autre", 1)]
    red = {
        "essentiel": [{"texte": "Point", "sujets": ["s1"]}],
        "sujets": [{"cle": f"s{i}", "titre": f"T{i}", "texte": f"X{i}"} for i in range(1, 11)],
    }
    ed, _ = produire(articles=articles, ia=FauxIa(classement(*lignes), red))
    return {c["cle"]: len(c["sujets"]) for c in ed["chapitres"]}


def test_r2_zero_deux_ou_sept_candidats_sans_remplissage():
    assert "eco-tunisie" not in _un_chapitre(0)
    assert _un_chapitre(2)["eco-tunisie"] == 2
    assert _un_chapitre(7)["eco-tunisie"] == 5


def test_r2_la_consigne_interdit_le_remplissage():
    assert "de 0 à 5" in prompts.CONSIGNE_CLASSEMENT and "plafond" in prompts.CONSIGNE_CLASSEMENT
    assert "3 à 5" not in prompts.CONSIGNE_REDACTION


def _une_redaction(texte_s1, deuxieme=None):
    cl = classement(("a1", "eco-tunisie", "taux", 3, "presse"))
    point = {"texte": "Point", "sujets": ["s1"]}
    reponses = [
        cl,
        {"essentiel": [point], "sujets": [{"cle": "s1", "titre": "T", "texte": texte_s1}]},
    ]
    if deuxieme is not None:
        reponses.append(
            {"essentiel": [point], "sujets": [{"cle": "s1", "titre": "T", "texte": deuxieme}]}
        )
    ia = FauxIa(*reponses)
    ed, _ = produire(articles=[art("a1")], ia=ia)
    return ed["chapitres"][0]["sujets"][0]["texte"], len(ia.prompts)


def test_r3_resume_manquant_un_seul_nouvel_essai():
    assert _une_redaction("", "Un vrai résumé.") == ("Un vrai résumé.", 3)


def test_r3_titre_recopie_puis_toujours_rien_titre_seul_signale():
    assert _une_redaction("Titre a1", "titre a1 !") == ("Résumé non disponible.", 3)


def test_r3_resume_present_aucun_appel_en_plus():
    assert _une_redaction("Un résumé.") == ("Un résumé.", 2)


def test_r3_restes_de_page_retires_des_titres():
    html = (
        '<a href="/a/1">Il y a 1 heure - Premier titre inventé pour ce test de lecture</a>'
        '<a href="/a/2">Deuxième titre inventé pour ce test de lecture Lire la suite →</a>'
    )
    s = source("e", "html-generique", "https://www.exemple.tn/")
    assert [a.titre for a in lire(s, html.encode())] == [
        "Premier titre inventé pour ce test de lecture",
        "Deuxième titre inventé pour ce test de lecture",
    ]


def test_r5_inactif_sans_tolerance_et_detection_avec_tolerance():
    chiffres = [{"cle": "tmm", "valeur": 7.0}, {"cle": "tunindex", "valeur": 10250.0}]
    texte = "Le TMM atteint 8,50 % et le TUNINDEX gagne 0,5 %, à 10 250 points."
    assert chiffres_contredits(texte, chiffres, None) == []
    assert chiffres_contredits(texte, chiffres, 1.0) == ["tmm"]
    assert chiffres_contredits("Le TMM reste à 7,00 %.", chiffres, 1.0) == []


def test_r6_effet_menage_garde_hors_economie_tunisienne():
    cl = classement(("a1", "bourse-entreprises", "x", 2), ("a2", "international", "y", 2))
    red = {
        "essentiel": [{"texte": "Point", "sujets": ["s1"]}],
        "sujets": [
            {"cle": "s1", "titre": "T1", "texte": "X1", "impact_menage": "Effet inventé."},
            {"cle": "s2", "titre": "T2", "texte": "X2", "impact_menage": None},
        ],
    }
    ed, _ = produire(articles=[art("a1"), art("a2")], ia=FauxIa(cl, red))
    s1, s2 = (c["sujets"][0] for c in ed["chapitres"])
    assert s1["impact_menage"] == "Effet inventé." and "impact_menage" not in s2
    assert "quel que soit son chapitre" in prompts.CONSIGNE_REDACTION


def test_edition_du_soir_retardee_apres_minuit_garde_la_date_prevue():
    nuit = datetime(2026, 11, 18, 0, 30, tzinfo=UTC)  # 01:30 à Tunis
    assert fichier_et_id("soir", nuit)[0] == "2026-11-17-soir"
    assert (
        fichier_et_id("matin", datetime(2026, 11, 18, 6, 30, tzinfo=UTC))[0] == "2026-11-18-matin"
    )
