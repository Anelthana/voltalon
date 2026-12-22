"""API REST, point d'accès MCP et interface web."""
from __future__ import annotations
import hmac, json, os, threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
import requests
from fastapi import Body, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from . import __version__, britannique, etudes, marche
from .classeur import xlsx
from .modeles import ZONES, Actif, Finance, Hypotheses, Offre, Zone
from .moteur import ErreurDispatch

STATIQUE = Path(__file__).parent / "static"
JETON = os.environ.get("VOLTALON_JETON", "")


@asynccontextmanager
async def cycle(_):
    """Au lancement, met à jour en arrière-plan les pays déjà chargés (la France au premier démarrage)."""
    if os.environ.get("VOLTALON_HORS_LIGNE") != "1":
        for z in sorted({c["zone"] for c in marche.couverture()} & set(ZONES)) or ["FR"]:
            lancer(z)
    yield


app = FastAPI(lifespan=cycle, title="Voltalon", version=__version__, description="Repère de performance et valorisation de batteries réseau. / Benchmark and valuation of grid batteries; field names are in French.")
_sync, _verrou, _file = {}, threading.Lock(), threading.Lock()   # _file : un seul téléchargement à la fois


@app.middleware("http")
async def garde(req: Request, suite):
    if JETON and req.url.path.startswith(("/api", "/mcp")):
        if not hmac.compare_digest(req.headers.get("authorization", "").encode(), f"Bearer {JETON}".encode()):
            return JSONResponse({"detail": "Jeton absent ou invalide"}, 401)
    r = await suite(req)
    r.headers["X-Content-Type-Options"] = "nosniff"
    if not req.url.path.startswith(("/docs", "/redoc")):
        r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'"
        r.headers["Cache-Control"] = "no-cache"
    return r


@app.exception_handler(ValueError)
async def _valeur(_, e):
    return JSONResponse({"detail": str(e)}, 422)


@app.exception_handler(ErreurDispatch)
async def _disp(_, e):
    return JSONResponse({"detail": str(e)}, 422)


class Etude(BaseModel):
    actif: Actif = Actif()
    hypotheses: Hypotheses = Hypotheses()


class EtudeJour(Etude):
    date: str = Field(pattern=r"^\d{4}-\d\d-\d\d$")
    mode: str = Field("central", pattern="^(plafond|central|prudent)$")


class EtudePeriode(Etude):
    debut: str = Field(pattern=r"^\d{4}-\d\d-\d\d$")
    fin: str = Field(pattern=r"^\d{4}-\d\d-\d\d$")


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
    batterie: str | None = Field(None, max_length=40, description="Identifiant Elexon d'une batterie existante ; vide pour un projet")
    duree: float = Field(2, ge=0.5, le=3, description="Heures de stockage nominales, mode projet")
    rendement: float = Field(0.85, gt=0.4, le=1)
    jours: int = Field(90, ge=14, le=180)


class Import(BaseModel):
    zone: Zone
    serie: str
    csv: str = Field(max_length=20_000_000)


class Classeur(BaseModel):
    feuilles: list[tuple[str, list[list[Any]]]] = Field(min_length=1, max_length=20)


@app.get("/api/etat")
def etat():
    return dict(version=__version__, zones=ZONES, series=marche.SERIES, couverture=marche.couverture(), synchronisation=_sync,
                defauts=dict(actif=Actif().model_dump(), hypotheses=Hypotheses().model_dump(), finance=Finance().model_dump()))


def _tache(zone):
    """Chaque source est indépendante : l'échec de l'une ne bloque pas l'autre."""
    avant, erreurs = marche.version, []
    for nom, f in [("Energy-Charts", lambda: marche.synchroniser(zone))] + ([("RTE", marche.synchroniser_reserves), ("éCO2mix", marche.synchroniser_parc), ("Registre national", marche.synchroniser_registre)] if zone == "FR" else []):
        try:
            with _file:
                f()
        except requests.RequestException as e:
            erreurs.append(f"{nom} injoignable ({type(e).__name__})")
        except Exception as e:
            erreurs.append(f"{nom} : réponse inattendue ({type(e).__name__})")
    _sync[zone] = dict(etat="erreur" if erreurs else "ok", detail=" ; ".join(erreurs), nouveau=marche.version != avant)


def lancer(zone):
    with _verrou:
        if _sync.get(zone, {}).get("etat") != "en cours":
            _sync[zone] = dict(etat="en cours")
            threading.Thread(target=_tache, args=(zone,), daemon=True).start()
    return _sync[zone]


@app.post("/api/donnees/synchroniser", status_code=202)
def synchroniser(zone: Zone = Body(embed=True)):
    return lancer(zone)


@app.post("/api/donnees/importer")
def importer(q: Import):
    return dict(points=marche.importer(q.zone, q.serie, q.csv))


@app.get("/api/marche")
def resume(zone: Zone = "FR"):
    return etudes.marche_resume(zone)


@app.get("/api/actifs")
def actifs():
    c = marche.db()
    r = [dict(id=i, **json.loads(j)) for i, j in c.execute("SELECT id, json FROM actifs ORDER BY id")]
    c.close()
    return r


@app.post("/api/actifs")
def enregistrer(actif: Actif = Body(embed=True), id: int | None = Body(None)):
    c = marche.db()
    with c:
        j = json.dumps(dict(actif=actif.model_dump()), ensure_ascii=False)
        if id is None:
            id = c.execute("INSERT INTO actifs(json) VALUES(?)", (j,)).lastrowid
        elif not c.execute("UPDATE actifs SET json=? WHERE id=?", (j, id)).rowcount:
            raise ValueError("Actif introuvable")
    c.close()
    return dict(id=id)


@app.delete("/api/actifs/{id}")
def supprimer(id: int):
    c = marche.db()
    with c:
        n = c.execute("DELETE FROM actifs WHERE id=?", (id,)).rowcount
    c.close()
    return dict(supprimes=n)


_d = lambda q: (q.actif.model_dump(), q.hypotheses.model_dump())


@app.post("/api/dispatch")
def dispatch(q: EtudeJour):
    return etudes.dispatch(*_d(q), q.date, q.mode)


@app.post("/api/rejeu")
def rejeu(q: EtudePeriode):
    return etudes.rejeu(*_d(q), q.debut, q.fin)


@app.post("/api/repere")
def repere(q: EtudeRepere):
    return etudes.repere(q.zone, q.duree, 10.0, q.hypotheses.model_dump())


@app.get("/api/britannique/batteries")
def batteries_britanniques():
    return [{k: b[k] for k in ("id", "nom", "mw", "utile_h")} for b in britannique.reglages()["batteries"]]


@app.post("/api/britannique")
def etude_britannique(q: EtudeBritannique):
    return britannique.etude(q.batterie, q.duree, q.rendement, q.jours)


@app.post("/api/parc")
def parc(q: Hypotheses = Hypotheses()):
    return etudes.parc_reel(q.model_dump())


@app.post("/api/calage")
def calage(q: Hypotheses = Hypotheses()):
    return etudes.calage(q.model_dump())


@app.post("/api/valorisation")
def valorisation(q: EtudeFinance):
    return etudes.valorisation(*_d(q), q.finance.model_dump())


@app.post("/api/dimensionnement")
def dimensionnement(q: EtudeTaille):
    if min(q.durees) < 0.25 or max(q.durees) > 12:
        raise ValueError("Durées acceptées : 0,25 à 12 heures")
    return etudes.dimensionner(*_d(q), q.finance.model_dump(), q.durees)


@app.post("/api/audit")
def audit(q: EtudeAudit):
    return etudes.audit(*_d(q), q.registre)


@app.post("/api/audit/exemple")
def exemple(q: Etude):
    return dict(registre=etudes.registre_exemple(*_d(q)))


@app.post("/api/tolling")
def tolling(q: EtudeTolling):
    return etudes.comparer_offres(*_d(q), q.finance.model_dump(), [o.model_dump() for o in q.offres], q.horizon)


@app.post("/api/classeur")
def classeur(q: Classeur):
    return Response(xlsx(q.feuilles), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# --- MCP (JSON-RPC sur HTTP) -------------------------------------------------
OUTILS = {
    "indice_repere": ("Indice mensuel de revenu (€/MW/an) d'une batterie type, avec P10 et P90. / Monthly revenue index of a typical battery.", EtudeRepere, repere),
    "simuler_periode": ("Rejoue une période pour un actif : plafond, central et prudent par marché. / Replays a period for an asset, by market.", EtudePeriode,
                        lambda q: {k: v for k, v in rejeu(q).items() if k != "quotidien"}),
    "valoriser_actif": ("TRI, VAN, retour et flux annuels d'un projet de batterie. / IRR, NPV, payback and yearly cash flows of a battery project.", EtudeFinance, valorisation),
    "comparer_offres_tolling": ("Ramène des offres de tolling au même horizon, en €/MW/an. / Compares tolling offers over the same horizon.", EtudeTolling, tolling)}


@app.post("/mcp")
def mcp(m: dict = Body()):
    i, meth, p = m.get("id"), m.get("method"), m.get("params") or {}
    if i is None:
        return Response(status_code=202)
    ok = lambda r: dict(jsonrpc="2.0", id=i, result=r)
    err = lambda c, t: dict(jsonrpc="2.0", id=i, error=dict(code=c, message=t))
    if meth == "initialize":
        return ok(dict(protocolVersion="2025-03-26", capabilities=dict(tools={}), serverInfo=dict(name="voltalon", version=__version__)))
    if meth == "ping":
        return ok({})
    if meth == "tools/list":
        return ok(dict(tools=[dict(name=n, description=d, inputSchema=s.model_json_schema()) for n, (d, s, _) in OUTILS.items()]))
    if meth == "tools/call":
        if p.get("name") not in OUTILS:
            return err(-32602, "Outil inconnu")
        _, schema, fn = OUTILS[p["name"]]
        try:
            t, e = json.dumps(fn(schema(**(p.get("arguments") or {}))), ensure_ascii=False), False
        except (ValidationError, ValueError, ErreurDispatch) as x:
            t, e = str(x), True
        return ok(dict(content=[dict(type="text", text=t)], isError=e))
    return err(-32601, "Méthode inconnue")


@app.get("/", include_in_schema=False)
def accueil():
    return FileResponse(STATIQUE / "index.html")


app.mount("/static", StaticFiles(directory=STATIQUE), name="static")
