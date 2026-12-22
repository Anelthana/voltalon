#!/bin/sh
# Mac and Linux / Mac et Linux : sh lancer.sh
cd "$(dirname "$0")" || exit 1
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
if ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
  echo "Python 3.11 or newer is required / Python 3.11 ou plus récent est nécessaire : https://www.python.org/downloads/"; exit 1
fi
if ! "$PY" -c 'import fastapi, uvicorn, numpy, pandas, scipy, requests, tzdata' 2>/dev/null; then
  echo "First launch: installing, a few minutes… / Première utilisation : installation, quelques minutes…"
  [ -x .venv/bin/python ] || python3 -m venv .venv || exit 1
  PY=.venv/bin/python
  "$PY" -m pip install --quiet --disable-pip-version-check -r requirements.txt || { echo "Installation failed. / L'installation a échoué."; exit 1; }
fi
exec "$PY" -m voltalon "$@"
