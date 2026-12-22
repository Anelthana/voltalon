"""Prévision du prix day-ahead : régression ridge par heure, réentraînée chaque semaine sur 56 jours glissants.

Pour le jour J, seules les données jusqu'à J-1 servent, déjà publiées à la clôture des offres.
"""
from __future__ import annotations
import datetime as dt
import numpy as np

FENETRE, RIDGE = 56, 3.0


def _96(x):
    return x if len(x) == 96 else x[np.minimum((np.arange(96) * len(x) / 96).astype(int), len(x) - 1)]


def _traits(P, dates, i):
    """[96, 10] : prix retardés, résumé de la veille, calendrier."""
    v = P[i - 1]
    un = np.ones(96)
    j = dates[i].weekday()
    return np.c_[v, P[i - 2], P[i - 7], v.mean() * un, v.max() * un, v.min() * un, v[-4:].mean() * un,
                 (j >= 5) * un, (j == 0) * un, un]


def marcher(jours):
    """Prévision hors échantillon de chaque jour dont l'historique est continu, et du lendemain du dernier."""
    if len(jours) < 24:
        return {}
    ds = sorted(jours)
    ds.append(ds[-1] + dt.timedelta(days=1))
    P = np.array([_96(jours[d]["da"]) if d in jours else np.full(96, np.nan) for d in ds])
    ok = [i >= 7 and (ds[i] - ds[i - 7]).days == 7 for i in range(len(ds))]
    X = np.array([_traits(P, ds, i) if ok[i] else np.zeros((96, 10)) for i in range(len(ds))])
    out, W, dernier = {}, None, -99
    for i in range(len(ds)):
        if not ok[i]:
            continue
        if i - dernier >= 7 or W is None:
            tr = [k for k in range(max(7, i - FENETRE), i) if ok[k]]
            if len(tr) < 14:
                continue
            A = X[tr].reshape(len(tr), 24, 4, 10).transpose(1, 0, 2, 3).reshape(24, -1, 10)
            y = P[tr].reshape(len(tr), 24, 4).transpose(1, 0, 2).reshape(24, -1)
            mu, sd = A.mean(1, keepdims=True), A.std(1, keepdims=True) + 1e-6
            mu[..., -1], sd[..., -1] = 0, 1
            Z = (A - mu) / sd
            reg = RIDGE * np.eye(10); reg[-1, -1] = 1e-9
            W = (np.linalg.solve(Z.transpose(0, 2, 1) @ Z + reg, Z.transpose(0, 2, 1) @ y[..., None]), mu, sd)
            dernier = i
        w, mu, sd = W
        out[ds[i]] = ((X[i].reshape(24, 4, 10) - mu) / sd @ w).reshape(96)
    return out


def qualite(jours, prev, n=90):
    """Erreurs sur les n derniers jours, face à la persistance (veille) et à la semaine passée."""
    ds = [d for d in sorted(prev) if d in jours and d - dt.timedelta(days=1) in jours
          and d - dt.timedelta(days=7) in jours][-n:]
    if not ds:
        return None
    R = np.array([_96(jours[d]["da"]) for d in ds])
    ecart = lambda k: np.array([_96(jours[d - dt.timedelta(days=k)]["da"]) for d in ds])
    F = np.array([prev[d] for d in ds])
    def m(Q):
        e = Q - R
        rang = np.mean([np.corrcoef(a.argsort().argsort(), b.argsort().argsort())[0, 1] for a, b in zip(Q, R)])
        return dict(mae=float(abs(e).mean()), rmse=float((e ** 2).mean() ** .5), rang=float(rang))
    return dict(jours=len(ds), debut=str(ds[0]), fin=str(ds[-1]), modele=m(F), veille=m(ecart(1)), semaine=m(ecart(7)),
                quotidien=[dict(date=str(d), mae=float(abs(f - r).mean())) for d, f, r in zip(ds, F, R)])
