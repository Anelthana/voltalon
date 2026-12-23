"""Lancement : python -m voltalon"""

import argparse
import threading
import webbrowser

import uvicorn


def principal() -> None:
    arguments = argparse.ArgumentParser(prog="voltalon")
    arguments.add_argument("--port", type=int, default=8765)
    arguments.add_argument("--sans-navigateur", action="store_true")
    choix = arguments.parse_args()
    if not choix.sans_navigateur:
        threading.Timer(1.5, webbrowser.open, [f"http://127.0.0.1:{choix.port}"]).start()
    uvicorn.run("voltalon.app:app", host="127.0.0.1", port=choix.port, log_level="warning")


if __name__ == "__main__":
    principal()
