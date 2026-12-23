"""``python -m sinyal`` uygulamayı açar."""
import argparse
import logging
import os

import uvicorn

from .config import Config


def main():
    p = argparse.ArgumentParser(prog="sinyal")
    p.add_argument("--demo", action="store_true", help="sahte veriyle aç")
    p.add_argument("--port", type=int, default=int(os.getenv("SINYAL_PORT", "8000")))
    p.add_argument("--host", default=os.getenv("SINYAL_HOST", "127.0.0.1"))
    args = p.parse_args()
    if args.demo:
        os.environ["SINYAL_SOURCE"] = "mock"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    from .api import create_app
    print(f"\n  Sinyal açılıyor: http://localhost:{args.port}\n")
    uvicorn.run(create_app(Config()), host=args.host, port=args.port, log_level="warning")


main()
