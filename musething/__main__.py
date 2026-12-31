"""Command line entry point: ``python3 -m musething serve [--sim]``."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from . import APP_NAME, __version__
from .daemon import MuseThingDaemon
from .server import HttpServer

log = logging.getLogger("musething")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="musething", description=f"{APP_NAME} daemon")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="run the daemon and faceplate server")
    serve.add_argument("--sim", action="store_true", help="run with simulated Muse, mic, and controls")
    serve.add_argument("--host", default=os.environ.get("MUSETHING_HOST", "127.0.0.1"),
                       help="HTTP bind address (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=int(os.environ.get("MUSETHING_PORT", "8787")),
                       help="HTTP port (default 8787)")
    serve.add_argument("--state-dir", default=None, help="directory for settings.json")
    serve.add_argument("--no-probes", action="store_true",
                       help="do not probe the network from the dashboard")
    serve.add_argument("--log-level", default=os.environ.get("MUSETHING_LOG_LEVEL", "INFO"))
    return parser


def normalize_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["serve"]
    if argv[0] in ("serve", "--version", "-h", "--help"):
        return argv
    if argv[0].startswith("-"):
        return ["serve", *argv]
    return argv


def resolve_state_dir(args) -> Path:
    if args.state_dir:
        path = Path(args.state_dir)
    elif os.environ.get("MUSETHING_STATE_DIR"):
        path = Path(os.environ["MUSETHING_STATE_DIR"])
    elif args.sim:
        path = Path(".run/state")
    else:
        path = Path("/var/lib/musething")
    path = path.expanduser()
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        raise SystemExit(f"cannot create state directory {path}: {exc}") from exc
    return path


async def run_serve(args) -> int:
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("websockets").setLevel(logging.WARNING)
    state_dir = resolve_state_dir(args)
    daemon = MuseThingDaemon(
        sim=bool(args.sim),
        state_dir=state_dir,
        enable_probes=not args.no_probes,
    )
    server = HttpServer(daemon, host=args.host, port=args.port)
    await daemon.start()
    await server.start()
    shown_host = args.host if args.host not in ("0.0.0.0", "::") else "127.0.0.1"
    log.info(
        "%s %s listening on http://%s:%d (%s mode, state %s)",
        APP_NAME, __version__, shown_host, server.port,
        "simulation" if args.sim else "device", state_dir,
    )
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    try:
        await stop.wait()
    finally:
        await server.close()
        await daemon.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(normalize_argv(list(sys.argv[1:] if argv is None else argv)))
    if args.command == "serve" or getattr(args, "sim", False) or hasattr(args, "host"):
        if not hasattr(args, "sim"):
            parser.print_help()
            return 2
        return asyncio.run(run_serve(args))
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
