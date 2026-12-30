"""R8 : santé du soir (états simulés, aucun réseau)."""

from datetime import timedelta

from tests.test_sante import MARDI_21H, codes, env, src, stats_dernier  # noqa: F401
from veille.sante import __main__ as cli
from veille.sante import controle


def il_y_a(jours):
    return (MARDI_21H - timedelta(days=jours)).isoformat()


def test_r8_quatorze_jours_et_delai_propre_aux_sources_lentes():
    for jours, attendu in ((13, []), (14, ["source_muette:x"])):
        a = controle.controle_sources([src("x")], {"x": stats_dernier(il_y_a(jours))}, MARDI_21H)
        assert codes(a) == attendu
    stats = {"x": stats_dernier(il_y_a(20))}
    assert controle.controle_sources([src("x", "ins")], stats, MARDI_21H, {"ins": 30}) == []


def test_r8_edition_en_retard_et_controle_apres_minuit():
    fichiers = {"editions/2026-11-17-matin.json", "editions/2026-11-17-soir.json"}
    historique = [
        {"id": "2026-11-17-matin", "produite_le": "2026-11-17T07:45:00+01:00"},
        {"id": "2026-11-17-soir", "produite_le": "2026-11-17T20:10:00+01:00"},
    ]
    a = controle.controle_editions(fichiers, MARDI_21H, historique)
    assert codes(a) == ["edition_en_retard:2026-11-17-soir"] and "20:10" in a[0].texte
    assert controle.controle_editions(fichiers, MARDI_21H + timedelta(hours=5)) == []


def test_r8_sujets_sans_resume():
    ev = {"code": "edition_resume_manquant", "t": "x", "ctx": {"nb": 2}}
    assert "2 sujet(s)" in controle.controle_resumes([ev])[0].texte


def test_r8_signale_une_fois_puis_a_la_resolution(env):  # noqa: F811
    etat, envoyes, _ = env

    def poser(iso):
        etat.modifier_json(
            "state/sources.json",
            lambda d: {**d, "business-news": stats_dernier(iso)},
            defaut={},
        )

    poser(il_y_a(20))
    assert cli.main([]) == 0 and len(envoyes) == 1 and "aucun nouvel article" in envoyes[0][1]
    assert cli.main([]) == 0 and len(envoyes) == 1  # déjà signalée
    poser(il_y_a(0))
    assert cli.main([]) == 0 and len(envoyes) == 2 and "Résolu" in envoyes[1][1]
    assert cli.main([]) == 0 and len(envoyes) == 2
