"""Base de données neuve et prix synthétiques, communs aux tests."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from voltalon import marche


class Reponse:
    """Réponse HTTP minimale, pour remplacer requests.get."""

    def __init__(self, contenu: Any) -> None:
        self.contenu = contenu

    def raise_for_status(self) -> None:
        pass

    def json(self) -> Any:
        return self.contenu


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Base neuve à chaque test : l'ordre des tests ne compte pas. Les prix couvrent le changement d'heure d'octobre."""
    monkeypatch.setattr(marche, "BASE", tmp_path)
    marche._cache.clear()
    debut, fin = (int(dt.datetime(2026, *jour, tzinfo=marche.TZ).timestamp()) for jour in ((9, 1), (11, 10)))
    instants = np.arange(debut, fin, 900)
    heures = (instants - debut) / 3600
    bruit = np.random.default_rng(1).normal(0, 9, len(instants))
    marche.ecrire("FR", "da", instants, 70 + 45 * np.sin((heures - 14) * np.pi / 6) + bruit, "test")
    from voltalon.app import app

    return TestClient(app)


@pytest.fixture
def reponse_http(monkeypatch: pytest.MonkeyPatch) -> Callable[[Any], None]:
    """Fait répondre toutes les requêtes par un même contenu."""

    def poser(contenu: Any) -> None:
        monkeypatch.setattr(marche.requests, "get", lambda *a, **k: Reponse(contenu))

    return poser
