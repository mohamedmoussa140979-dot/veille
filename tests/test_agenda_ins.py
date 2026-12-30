"""Calendrier de l'INS (I-2) : page réduite à la forme de ins.tn/calendar, sans réseau."""

import json
from datetime import UTC, datetime

import pytest

from tests.conftest import FausseReponse, FauxClient
from veille.collecte.agenda import CHEMIN_AGENDA, CHEMIN_ETAT, actualiser_agenda, lire_agenda_ins
from veille.collecte.lecteurs import ErreurLecture
from veille.config import RACINE
from veille.etat import EtatLocal
from veille.http import ErreurReseau
from veille.journal import Journal
from veille.sante.controle import controle_agenda

PAGE = (RACINE / "tests" / "fixtures" / "ins_calendrier.html").read_bytes()
MAINTENANT = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)


def test_dates_et_periodes_lues_triees():
    evenements, illisibles = lire_agenda_ins(PAGE)
    assert illisibles == 0
    assert evenements[0] == {
        "date": "2026-12-05",
        "titre": "Indice des prix à la consommation familiale",
        "periode": {"type": "mois", "n": 11, "annee": 2026},
    }
    assert [e["date"] for e in evenements] == sorted(e["date"] for e in evenements)
    assert {"type": "trimestre", "n": 3, "annee": 2026} in [e["periode"] for e in evenements]
    assert {"type": "annee", "annee": 2026} in [e["periode"] for e in evenements]


@pytest.mark.parametrize(
    "page",
    [
        b"<html><body><p>Nouvelle page</p></body></html>",
        PAGE.replace("Dernière Maj".encode(), b"Mise a jour"),
        PAGE.replace(b'class="node"', b'class="autre"'),
    ],
)
def test_forme_changee_jamais_de_donnee_inventee(page):
    with pytest.raises(ErreurLecture):
        lire_agenda_ins(page)


def test_case_illisible_ecartee_et_comptee():
    page = PAGE.replace(b"(T3-2026)", b"(Zzz-2026)").replace(b"15/02/2027", b"31/02/2027", 1)
    evenements, illisibles = lire_agenda_ins(page)
    assert illisibles == 2 and evenements


def test_un_essai_par_jour_et_seules_les_dates_a_venir(tmp_path):
    etat = EtatLocal(tmp_path)
    client = FauxClient([FausseReponse(contenu=PAGE)])
    assert actualiser_agenda(client, etat, Journal(), MAINTENANT)
    assert not actualiser_agenda(client, etat, Journal(), MAINTENANT)  # même jour : pas d'appel
    assert len(client.appels) == 1
    corps = json.loads(etat.lire(CHEMIN_AGENDA))
    assert corps["version"] == 1 and corps["releve_le"] == MAINTENANT.isoformat()
    assert all(e["date"] >= "2026-12-25" for e in corps["evenements"])
    assert controle_agenda(etat.lire_json(CHEMIN_ETAT)) == []


def test_refus_ou_forme_changee_garde_l_ancien_fichier_et_alerte(tmp_path):
    etat = EtatLocal(tmp_path)
    actualiser_agenda(FauxClient([FausseReponse(contenu=PAGE)]), etat, Journal(), MAINTENANT)
    avant = etat.lire(CHEMIN_AGENDA)
    lendemain = MAINTENANT.replace(day=26)
    change = FauxClient([FausseReponse(contenu=b"<html></html>")])
    assert not actualiser_agenda(change, etat, Journal(), lendemain)
    assert etat.lire(CHEMIN_AGENDA) == avant
    [anomalie] = controle_agenda(etat.lire_json(CHEMIN_ETAT))
    assert anomalie.code == "agenda_ins_illisible"


def test_page_injoignable_signalee_au_troisieme_jour_seulement(tmp_path):
    etat = EtatLocal(tmp_path)
    for jour, attendu in ((25, 0), (26, 0), (27, 1)):
        reponse = FausseReponse(statut=403) if jour != 26 else ErreurReseau("délai")
        actualiser_agenda(FauxClient([reponse]), etat, Journal(), MAINTENANT.replace(day=jour))
        assert len(controle_agenda(etat.lire_json(CHEMIN_ETAT))) == attendu
    assert etat.lire(CHEMIN_AGENDA) is None  # rien d'inventé
