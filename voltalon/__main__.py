import argparse, threading, webbrowser
import uvicorn


def principal():
    p = argparse.ArgumentParser(prog="voltalon")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--sans-navigateur", action="store_true")
    a = p.parse_args()
    if not a.sans_navigateur:
        threading.Timer(1.5, webbrowser.open, [f"http://127.0.0.1:{a.port}"]).start()
    uvicorn.run("voltalon.app:app", host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    principal()
