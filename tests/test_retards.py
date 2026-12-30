"""Retards de GitHub : secours sans doublon, édition datée de son échéance, messages une seule fois."""

from datetime import UTC, datetime

import pytest

from tests.test_edition import ARTICLES, CLASSEMENT_OK, redaction
from tests.test_edition_cli import avec_ia, env  # noqa: F401 - `env` est une fixture
from tests.test_marches_cli import env as env_marches  # noqa: F401
from tests.test_sante import DIMANCHE_21H, run_dimanche, stats_dernier
from tests.test_sante import env as env_sante  # noqa: F401
from veille.config import charger_sources
from veille.edition import __main__ as cli
from veille.edition.fenetre import CRONS_SECOURS, fichier_et_id, type_depuis_cron
from veille.ia import ErreurIa, Ia
from veille.marches import __main__ as marches
from veille.sante import __main__ as sante


def test_secours_apres_une_edition_faite_rien_produit_rien_envoye(env):  # noqa: F811
    etat, envoyes, mp = env
    avec_ia(mp, CLASSEMENT_OK, redaction())
    assert cli.main(["--type", "matin"]) == 0 and len(envoyes) == 1
    premiere = etat.lire("editions/2026-11-17-matin.json")
    ia = avec_ia(mp)  # tout appel à l'IA échouerait
    mp.setenv("EDITION_SCHEDULE", "17 7 * * 1-5")
    assert cli.main(["--type", "auto"]) == 0
    assert cli.main(["--type", "matin"]) == 0  # double lancement automatique
    assert len(envoyes) == 1 and not ia.prompts
    assert etat.lire("editions/2026-11-17-matin.json") == premiere


def test_republication_demandee_refait_et_renvoie(env):  # noqa: F811
    _, envoyes, mp = env
    for attendu, options in ((1, []), (2, ["--refaire"])):
        avec_ia(mp, CLASSEMENT_OK, redaction())
        assert cli.main(["--type", "matin", *options]) == 0
        assert len(envoyes) == attendu


@pytest.mark.parametrize("type_, messages", [("soir", 1), ("midi", 0)])
def test_rien_a_publier_au_plus_un_message(env, type_, messages):  # noqa: F811
    _, envoyes, mp = env
    avec_ia(mp)
    mp.setattr(cli, "charger_articles", lambda *a, **k: [])
    assert cli.main(["--type", type_]) == 0
    assert cli.main(["--type", type_]) == 0
    assert len(envoyes) == messages


def test_weekend_le_secours_ne_refait_pas(env):  # noqa: F811
    _, envoyes, mp = env
    mp.setattr("veille.temps.maintenant", lambda: datetime(2026, 11, 15, 8, 30, tzinfo=UTC))
    avec_ia(mp)
    mp.setattr(cli, "charger_articles", lambda *a, **k: [])
    assert cli.main(["--type", "weekend"]) == 0
    mp.setenv("EDITION_SCHEDULE", "17 9 * * 0,6")
    assert cli.main(["--type", "auto"]) == 0 and len(envoyes) == 1


def test_echec_le_secours_reessaie_sans_redire_la_panne(env):  # noqa: F811
    etat, envoyes, mp = env

    class IaHS:
        def generer_json(self, *a, **k):
            raise ErreurIa("indisponible")

    mp.setattr(Ia, "depuis_environnement", classmethod(lambda cls, *a, **k: IaHS()))
    assert cli.main(["--type", "matin"]) == 1
    assert cli.main(["--type", "matin"]) == 1
    assert [t for t, _ in envoyes] == ["sante"]
    avec_ia(mp, CLASSEMENT_OK, redaction())
    assert cli.main(["--type", "matin"]) == 0 and [t for t, _ in envoyes] == ["sante", "matin"]


def utc(jour, h, m=0):
    return datetime(2026, 11, jour, h, m, tzinfo=UTC)


@pytest.mark.parametrize(
    "type_, instant, secours, attendu",
    [
        ("soir", utc(17, 23, 30), False, "2026-11-17-soir"),  # 00:30 le 18
        ("soir", utc(18, 8), True, "2026-11-17-soir"),  # secours parti le lendemain à 09:00
        ("midi", utc(18, 7), True, "2026-11-17-midi"),
        ("matin", utc(18, 5), True, "2026-11-17-matin"),  # 06:00, avant l'échéance du jour
        ("matin", utc(17, 7, 17), True, "2026-11-17-matin"),
        ("soir", utc(21, 9), False, "2026-11-20-soir"),  # vendredi soir parti samedi à 10:00
        ("weekend", utc(16, 9), False, "2026-11-15-matin"),  # dimanche parti lundi
        ("weekend", utc(21, 9, 17), True, "2026-11-21-matin"),
    ],
)
def test_l_edition_est_datee_de_son_echeance(type_, instant, secours, attendu):
    assert fichier_et_id(type_, instant, secours=secours)[0] == attendu


def test_double_passage_de_13h_une_seule_edition(env):  # noqa: F811
    etat, _, mp = env
    mp.setattr("veille.temps.maintenant", lambda: utc(17, 12))
    mp.setattr(cli, "charger_articles", lambda *a, **k: ARTICLES)
    avec_ia(mp, CLASSEMENT_OK, redaction())
    assert cli.main(["--type", "midi"]) == 0
    premiere = etat.lire("editions/2026-11-17-midi.json")
    assert premiere
    ia = avec_ia(mp)
    mp.setenv("EDITION_SCHEDULE", "47 12 * * 1-5")
    assert cli.main(["--type", "midi"]) == 0
    assert not ia.prompts and etat.lire("editions/2026-11-17-midi.json") == premiere


def test_les_horaires_de_secours_sont_reconnus():
    assert [type_depuis_cron(c) for c in CRONS_SECOURS] == ["matin", "midi", "soir", "weekend"]


def test_point_international_une_fois_et_date_de_l_echeance_apres_minuit(env_marches):  # noqa: F811
    etat, envoyes, _, heure = env_marches
    heure(utc(13, 23, 30))  # vendredi 22:45 parti samedi à 00:30
    assert marches.main(["--point", "international"]) == 0
    assert marches.main(["--point", "international"]) == 0
    assert len(envoyes) == 1
    assert etat.lire_json("state/marches.json")["international_envoye"] == "2026-11-13"


def test_message_de_la_semaine_une_seule_fois(env_sante):  # noqa: F811
    etat, envoyes, mp = env_sante
    mp.setattr("veille.temps.maintenant", lambda: DIMANCHE_21H)
    mp.setattr(sante, "date_bourse", lambda *a, **k: "2026-11-13")
    taches = ("collecte", "edition", "marches", "awb")
    mp.setattr(sante, "runs_github", lambda *a, **k: [run_dimanche(n) for n in taches])
    etat.modifier_json(
        "state/sources.json",
        lambda d: {s["id"]: stats_dernier(DIMANCHE_21H.isoformat()) for s in charger_sources()},
        defaut={},
    )
    etat.ajouter_lignes("editions/2026-11-15-matin.json", ["{}"])
    assert sante.main([]) == 0 and sante.main([]) == 0
    assert [t for t, _ in envoyes] == ["sante_ok"]
