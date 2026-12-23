"""API REST, point d'accès MCP et interface web."""

from __future__ import annotations

import datetime as dt
import hmac
import json
import mimetypes
import os
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, NamedTuple

import requests
from fastapi import Body, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from . import __version__, britannique, etudes, marche, mesure, projet
from . import audit as audits
from . import calage as calages
from .classeur import xlsx
from .modeles import ZONES, Actif, Finance, Hypotheses, Offre, Zone
from .moteur import ErreurDispatch
from .typage import Parametres, Resultat

STATIQUE = Path(__file__).parent / "static"
JETON = os.environ.get("VOLTALON_JETON", "")
DATE_ISO = r"^\d{4}-\d\d-\d\d$"
CSP = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'"
TYPE_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Sous Windows, le registre donne parfois un autre type aux .js, et le navigateur refuse alors les modules.
mimetypes.add_type("text/javascript", ".js")

_etats: dict[str, dict[str, Any]] = {}  # dernière synchronisation de chaque pays
_verrou_etats = threading.Lock()
_verrou_telechargement = threading.Lock()  # un seul téléchargement à la fois


@asynccontextmanager
async def cycle(_: FastAPI) -> AsyncIterator[None]:
    """Au lancement, met à jour en arrière-plan les pays déjà chargés (la France au premier démarrage)."""
    if os.environ.get("VOLTALON_HORS_LIGNE") != "1":
        for zone in sorted({serie["zone"] for serie in marche.couverture()} & set(ZONES)) or ["FR"]:
            lancer(zone)
    yield


app = FastAPI(
    lifespan=cycle,
    title="Voltalon",
    version=__version__,
    description="Repère de performance et valorisation de batteries réseau. / "
    "Benchmark and valuation of grid batteries; field names are in French.",
)


@app.middleware("http")
async def garde(requete: Request, suite: Callable[[Request], Awaitable[Response]]) -> Response:
    """Vérifie le jeton s'il y en a un, et ajoute les en-têtes de sécurité."""
    chemin = requete.url.path
    if JETON and chemin.startswith(("/api", "/mcp")):
        recu = requete.headers.get("authorization", "")
        if not hmac.compare_digest(recu.encode(), f"Bearer {JETON}".encode()):
            return JSONResponse({"detail": "Jeton absent ou invalide"}, 401)
    reponse = await suite(requete)
    reponse.headers["X-Content-Type-Options"] = "nosniff"
    if not chemin.startswith(("/docs", "/redoc")):
        reponse.headers["Content-Security-Policy"] = CSP
        reponse.headers["Cache-Control"] = "no-cache"
    return reponse


@app.exception_handler(ValueError)
@app.exception_handler(ErreurDispatch)
async def demande_impossible(_: Request, erreur: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(erreur)}, 422)


# --- demandes acceptées -----------------------------------------------------------------------------------------


class Etude(BaseModel):
    actif: Actif = Actif()
    hypotheses: Hypotheses = Hypotheses()

    def parametres(self) -> tuple[Parametres, Parametres]:
        return self.actif.model_dump(), self.hypotheses.model_dump()


class EtudeJour(Etude):
    date: str = Field(pattern=DATE_ISO)
    mode: str = Field("central", pattern="^(plafond|central|prudent)$")


class EtudePeriode(Etude):
    debut: str = Field(pattern=DATE_ISO)
    fin: str = Field(pattern=DATE_ISO)


class EtudeFinance(Etude):
    finance: Finance = Finance()


class EtudeTaille(EtudeFinance):
    durees: list[float] = Field([1, 1.5, 2, 3, 4], min_length=1, max_length=8)


class EtudeAudit(Etude):
    registre: str = Field(max_length=8_000_000)


class EtudeTolling(EtudeFinance):
    offres: list[Offre] = Field(min_length=1, max_length=12)
    horizon: int = Field(10, ge=1, le=30)


class EtudeRepere(BaseModel):
    zone: Zone = "FR"
    duree: float = Field(2, ge=0.5, le=8)
    hypotheses: Hypotheses = Hypotheses()


class EtudeBritannique(BaseModel):
    duree: float = Field(2, ge=0.5, le=3, description="Heures de stockage nominales")
    rendement: float = Field(0.85, gt=0.4, le=1)
    jours: int = Field(90, ge=14, le=180)


class MesureBritannique(BaseModel):
    batterie: str = Field(max_length=40, description="Identifiant Elexon de la batterie")
    date: dt.date


class Import(BaseModel):
    zone: Zone
    serie: str
    csv: str = Field(max_length=20_000_000)


class Classeur(BaseModel):
    feuilles: list[tuple[str, list[list[Any]]]] = Field(min_length=1, max_length=20)


# --- données de marché ------------------------------------------------------------------------------------------


@app.get("/api/etat")
def etat() -> Resultat:
    return {
        "version": __version__,
        "zones": ZONES,
        "series": marche.SERIES,
        "couverture": marche.couverture(),
        "synchronisation": _etats,
        "defauts": {
            "actif": Actif().model_dump(),
            "hypotheses": Hypotheses().model_dump(),
            "finance": Finance().model_dump(),
        },
    }


def _telecharger(zone: str) -> None:
    """Chaque source est indépendante : l'échec de l'une ne bloque pas l'autre."""
    avant, erreurs = marche.version, []
    sources: list[tuple[str, Callable[[], int]]] = [("Energy-Charts", lambda: marche.synchroniser(zone))]
    if zone == "FR":
        sources += [
            ("RTE", marche.synchroniser_reserves),
            ("éCO2mix", marche.synchroniser_parc),
            ("Registre national", marche.synchroniser_registre),
        ]
    for source, synchroniser_source in sources:
        try:
            with _verrou_telechargement:
                synchroniser_source()
        except requests.RequestException as erreur:
            erreurs.append(f"{source} injoignable ({type(erreur).__name__})")
        except Exception as erreur:
            erreurs.append(f"{source} : réponse inattendue ({type(erreur).__name__})")
    _etats[zone] = {
        "etat": "erreur" if erreurs else "ok",
        "detail": " ; ".join(erreurs),
        "nouveau": marche.version != avant,
    }


def lancer(zone: str) -> dict[str, Any]:
    """Télécharge les prix d'un pays en arrière-plan, sauf si c'est déjà en cours."""
    with _verrou_etats:
        if _etats.get(zone, {}).get("etat") != "en cours":
            _etats[zone] = {"etat": "en cours"}
            threading.Thread(target=_telecharger, args=(zone,), daemon=True).start()
    return _etats[zone]


@app.post("/api/donnees/synchroniser", status_code=202)
def synchroniser(zone: Annotated[Zone, Body(embed=True)]) -> Resultat:
    return lancer(zone)


@app.post("/api/donnees/importer")
def importer(demande: Import) -> Resultat:
    return {"points": marche.importer(demande.zone, demande.serie, demande.csv)}


@app.get("/api/marche")
def resume(zone: Zone = "FR") -> Resultat:
    return etudes.marche_resume(zone)


# --- actifs enregistrés -----------------------------------------------------------------------------------------


@app.get("/api/actifs")
def actifs() -> list[Resultat]:
    with marche.connexion() as base:
        lignes = base.execute("SELECT id, json FROM actifs ORDER BY id").fetchall()
    return [{"id": identifiant, **json.loads(contenu)} for identifiant, contenu in lignes]


@app.post("/api/actifs")
def enregistrer(actif: Annotated[Actif, Body(embed=True)], id: Annotated[int | None, Body()] = None) -> Resultat:
    contenu = json.dumps({"actif": actif.model_dump()}, ensure_ascii=False)
    with marche.connexion() as base:
        if id is None:
            id = base.execute("INSERT INTO actifs(json) VALUES(?)", (contenu,)).lastrowid
        elif not base.execute("UPDATE actifs SET json=? WHERE id=?", (contenu, id)).rowcount:
            raise ValueError("Actif introuvable")
    return {"id": id}


@app.delete("/api/actifs/{id}")
def supprimer(id: int) -> Resultat:
    with marche.connexion() as base:
        return {"supprimes": base.execute("DELETE FROM actifs WHERE id=?", (id,)).rowcount}


# --- études -----------------------------------------------------------------------------------------------------


@app.post("/api/dispatch")
def dispatch(demande: EtudeJour) -> Resultat:
    return etudes.dispatch(*demande.parametres(), demande.date, demande.mode)


@app.post("/api/rejeu")
def rejeu(demande: EtudePeriode) -> Resultat:
    return etudes.rejeu(*demande.parametres(), demande.debut, demande.fin)


@app.post("/api/repere")
def repere(demande: EtudeRepere) -> Resultat:
    return etudes.repere(demande.zone, demande.duree, 10.0, demande.hypotheses.model_dump())


@app.post("/api/parc")
def parc(hypotheses: Hypotheses = Hypotheses()) -> Resultat:
    return calages.parc_reel(hypotheses.model_dump())


@app.post("/api/calage")
def calage(hypotheses: Hypotheses = Hypotheses()) -> Resultat:
    return calages.calage(hypotheses.model_dump())


@app.post("/api/valorisation")
def valorisation(demande: EtudeFinance) -> Resultat:
    return projet.valorisation(*demande.parametres(), demande.finance.model_dump())


@app.post("/api/dimensionnement")
def dimensionnement(demande: EtudeTaille) -> Resultat:
    if min(demande.durees) < 0.25 or max(demande.durees) > 12:
        raise ValueError("Durées acceptées : 0,25 à 12 heures")
    return projet.dimensionner(*demande.parametres(), demande.finance.model_dump(), demande.durees)


@app.post("/api/tolling")
def tolling(demande: EtudeTolling) -> Resultat:
    offres = [offre.model_dump() for offre in demande.offres]
    return projet.comparer_offres(*demande.parametres(), demande.finance.model_dump(), offres, demande.horizon)


@app.post("/api/audit")
def audit(demande: EtudeAudit) -> Resultat:
    return audits.audit(*demande.parametres(), demande.registre)


@app.post("/api/audit/exemple")
def exemple(demande: Etude) -> Resultat:
    return {"registre": audits.registre_exemple(*demande.parametres())}


@app.post("/api/classeur")
def classeur(demande: Classeur) -> Response:
    return Response(xlsx(demande.feuilles), media_type=TYPE_XLSX)


# --- Grande-Bretagne --------------------------------------------------------------------------------------------


@app.get("/api/britannique/batteries")
def batteries_britanniques() -> Resultat:
    """Batteries mesurables, avec leur revenu mesuré par mois complet et par poste, en £/MW/an. Marché de capacité à
    part, null s'il est inconnu."""
    reglages = britannique.reglages()
    batteries = []
    for fiche in mesure.parc().values():
        historique = reglages["historique"].get(fiche["id"], {})
        capacite = {mois: mesure.capacite_du_mois(fiche["id"], mois, fiche["mw"]) for mois in historique}
        identite = {cle: fiche[cle] for cle in ("id", "nom", "exploitant", "mw")}
        batteries.append(identite | {"historique": historique, "capacite": capacite})
    return {"postes": reglages["postes"], "batteries": batteries}


@app.post("/api/britannique/mesure")
def mesure_britannique(demande: MesureBritannique) -> Resultat:
    return mesure.mesurer(demande.date, demande.batterie)


@app.post("/api/britannique")
def etude_britannique(demande: EtudeBritannique) -> Resultat:
    return britannique.etude(demande.duree, demande.rendement, demande.jours)


# --- MCP (JSON-RPC sur HTTP) ------------------------------------------------------------------------------------


class Outil(NamedTuple):
    description: str
    schema: type[BaseModel]
    fonction: Callable[[Any], Resultat]


def _periode_sans_detail(demande: EtudePeriode) -> Resultat:
    return {cle: valeur for cle, valeur in rejeu(demande).items() if cle != "quotidien"}


OUTILS = {
    "indice_repere": Outil(
        "Indice mensuel de revenu (€/MW/an) d'une batterie type, avec P10 et P90. / "
        "Monthly revenue index of a typical battery.",
        EtudeRepere,
        repere,
    ),
    "simuler_periode": Outil(
        "Rejoue une période pour un actif : plafond, central et prudent par marché. / "
        "Replays a period for an asset, by market.",
        EtudePeriode,
        _periode_sans_detail,
    ),
    "valoriser_actif": Outil(
        "TRI, VAN, retour et flux annuels d'un projet de batterie. / "
        "IRR, NPV, payback and yearly cash flows of a battery project.",
        EtudeFinance,
        valorisation,
    ),
    "comparer_offres_tolling": Outil(
        "Ramène des offres de tolling au même horizon, en €/MW/an. / Compares tolling offers over the same horizon.",
        EtudeTolling,
        tolling,
    ),
}


def _appeler_outil(outil: Outil, arguments: dict[str, Any]) -> Resultat:
    try:
        texte = json.dumps(outil.fonction(outil.schema(**arguments)), ensure_ascii=False)
        en_erreur = False
    except (ValidationError, ValueError, ErreurDispatch) as erreur:
        texte, en_erreur = str(erreur), True
    return {"content": [{"type": "text", "text": texte}], "isError": en_erreur}


@app.post("/mcp", response_model=None)
def mcp(message: Annotated[dict[str, Any], Body()]) -> Resultat | Response:
    identifiant, methode, parametres = message.get("id"), message.get("method"), message.get("params") or {}
    if identifiant is None:
        return Response(status_code=202)

    def erreur(code: int, texte: str) -> Resultat:
        return {"jsonrpc": "2.0", "id": identifiant, "error": {"code": code, "message": texte}}

    resultat: Resultat
    if methode == "initialize":
        resultat = {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "voltalon", "version": __version__},
        }
    elif methode == "ping":
        resultat = {}
    elif methode == "tools/list":
        resultat = {
            "tools": [
                {"name": nom, "description": outil.description, "inputSchema": outil.schema.model_json_schema()}
                for nom, outil in OUTILS.items()
            ]
        }
    elif methode == "tools/call":
        outil = OUTILS.get(str(parametres.get("name")))
        if outil is None:
            return erreur(-32602, "Outil inconnu")
        resultat = _appeler_outil(outil, parametres.get("arguments") or {})
    else:
        return erreur(-32601, "Méthode inconnue")
    return {"jsonrpc": "2.0", "id": identifiant, "result": resultat}


# --- interface --------------------------------------------------------------------------------------------------


@app.get("/", include_in_schema=False)
def accueil() -> FileResponse:
    return FileResponse(STATIQUE / "index.html")


app.mount("/static", StaticFiles(directory=STATIQUE), name="static")
