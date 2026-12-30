"""Bloc « Intelligence artificielle » (MA-16) : titres des sources spécialisées (IA simulée)."""

import json

from tests.test_edition import art, classement
from tests.test_edition_v2 import produire, redaction
from veille.edition.envoi import _en_version_1
from veille.edition.modele import valider_edition


def specialise(i, langue="en"):
    return art(i, chapitre="technologie", langue=langue, source="ActuIA", source_id="actuia")


def test_les_sources_specialisees_vont_dans_ia_pas_les_generalistes():
    cl = classement(("a1", "technologie", "x", 3), ("a2", "technologie", "y", 2))
    ed, ia = produire([specialise("a1"), art("a2", source="TechCabal")], [cl, redaction()])
    valider_edition(ed)
    assert [n["url"] for n in ed["ia"]] == ["https://exemple.tn/a1"]
    assert ed["ia"][0]["source"] == "ActuIA" and list(ed["articles"]) == ["a2"]
    assert "IA (titre à traduire seulement" in ia.prompts[1]


def test_chapitre_technologie_emis_meme_sans_autre_sujet():
    cl = classement(("a1", "technologie", "x", 3), ("a2", "international", "y", 2))
    ed, _ = produire([specialise("a1"), art("a2")], [cl, redaction()])
    assert [c["cle"] for c in ed["chapitres"]] == ["international", "technologie"]
    assert ed["chapitres"][1]["sujets"] == []


def test_rien_que_de_l_ia_reste_des_sujets():
    cl = classement(("a1", "technologie", "x", 3))
    ed, _ = produire([specialise("a1")], [cl, redaction()])
    assert "ia" not in ed and list(ed["articles"]) == ["a1"]


def test_version_1_rend_les_titres_en_sujets():
    cl = classement(("a1", "technologie", "x", 3), ("a2", "international", "y", 2))
    ed, _ = produire([specialise("a1"), art("a2")], [cl, redaction()])
    ancien = json.loads(_en_version_1(json.dumps(ed)))
    valider_edition(ancien)
    assert "ia" not in ancien
    assert ancien["chapitres"][1]["sujets"][0]["articles"] == ["ia1"]
