"""Portable loopback sandbox launcher used by PowerShell and browser tests."""

import argparse
import asyncio
from contextlib import suppress
import os
from pathlib import Path
import sys

import uvicorn

BACKEND = Path(__file__).resolve().parents[1] / "backend"
STOP_GRACE_SECONDS = 10


async def serve(server: uvicorn.Server, stop_file: Path | None):
    if stop_file is None:
        await server.serve()
        if not server.started:
            raise SystemExit(1)
        return

    async def watch_stop_request():
        while not stop_file.is_file():
            await asyncio.sleep(0.2)
        server.should_exit = True

    watcher = asyncio.create_task(watch_stop_request())
    try:
        await server.serve()
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
        if not server.started and not stop_file.exists():
            raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stop-file", type=Path)
    parser.add_argument("--stopped-file", type=Path)
    args = parser.parse_args()
    if (args.stop_file is None) != (args.stopped_file is None):
        parser.error("Pass both lifecycle file paths.")

    cert = os.getenv("AWAAZ_SANDBOX_TLS_CERT")
    key = os.getenv("AWAAZ_SANDBOX_TLS_KEY")
    if bool(cert) != bool(key) or (args.stop_file is not None and not cert):
        parser.error("Set both AWAAZ_SANDBOX_TLS_CERT and AWAAZ_SANDBOX_TLS_KEY for local HTTPS.")

    os.environ.update(
        DEMO_MODE="true", WHATSAPP_MODE="simulator", VOICE_CALL_MODE="simulator",
        ENABLE_EVOLUTION_LIVE="false", ENABLE_SARVAM_REAL="false", ENABLE_OCR_REAL="false",
    )
    os.chdir(BACKEND)
    sys.path.insert(0, str(BACKEND))
    server = uvicorn.Server(uvicorn.Config(
        "app.sandbox_main:app", host="127.0.0.1", port=8443 if cert else 8011,
        ssl_certfile=cert, ssl_keyfile=key, proxy_headers=False, access_log=False,
        timeout_graceful_shutdown=STOP_GRACE_SECONDS,
    ))

    try:
        asyncio.run(serve(server, args.stop_file))
    finally:
        if args.stopped_file is not None:
            args.stopped_file.touch()


if __name__ == "__main__":
    main()
