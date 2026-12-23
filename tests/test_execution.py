"""Processus de calcul et mémoire des résultats."""

import os
import subprocess
import sys
import time
from pathlib import Path

from voltalon import execution

RACINE = Path(__file__).resolve().parent.parent
PROGRAMME = """
import os, time
from voltalon import execution

def pid(_):
    return os.getpid()

if __name__ == "__main__":
    print(*set(execution.en_parallele(pid, range(40))), flush=True)
    time.sleep(60)
"""


def existe(pid):
    if sys.platform == "win32":
        liste = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True).stdout
        return str(pid).encode() in liste.split()
    return subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode == 0


def test_les_calculs_s_arretent_avec_le_programme(tmp_path):
    """Tuer le programme ne laisse aucun processus de calcul en mémoire."""
    fichier = tmp_path / "programme.py"
    fichier.write_text(PROGRAMME, "utf-8")
    environnement = os.environ | {"PYTHONPATH": str(RACINE)}
    programme = subprocess.Popen([sys.executable, str(fichier)], stdout=subprocess.PIPE, text=True, env=environnement)
    try:
        calculs = [int(pid) for pid in programme.stdout.readline().split()]
    finally:
        programme.kill()
        programme.wait()
    assert calculs
    limite = time.monotonic() + 15
    while any(map(existe, calculs)) and time.monotonic() < limite:
        time.sleep(0.2)
    assert not any(map(existe, calculs))


def test_memoire_des_resultats(client):
    """Un même calcul n'est fait qu'une fois, jusqu'à l'arrivée de nouvelles données."""
    from voltalon import marche

    appels = []

    @execution.memo
    def double(x):
        appels.append(x)
        return 2 * x

    assert [double(3), double(3), double(4)] == [6, 6, 8]
    assert appels == [3, 4]
    marche.ecrire("FR", "id", [0], [1.0], "test")
    assert double(3) == 6
    assert appels == [3, 4, 3]
