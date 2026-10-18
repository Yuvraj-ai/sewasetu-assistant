# -*- coding: utf-8 -*-
"""
Main entry point for Sewa Setu MCP Services.
Concurrently hosts:
- Port 8001: Citizen MCP Server (SSE & Messages) + Evaluation Dashboard (/eval-dashboard, /api/evals/*)
- Port 8002: Block Officer MCP Server (SSE & Messages)
"""

import sys
import os
import signal
import asyncio
import logging
from pathlib import Path

# Add mcp root to sys.path if not present
current_dir = Path(__file__).resolve().parent
if str(current_dir) not in sys.path:
    sys.path.insert(0, str(current_dir))

import uvicorn

try:
    from citizen.server import app as citizen_app
    from officer.server import app as officer_app
except (ImportError, ModuleNotFoundError):
    from mcp.citizen.server import app as citizen_app
    from mcp.officer.server import app as officer_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("mcp.main")


async def run_servers(
    host: str = "0.0.0.0",
    citizen_port: int = 8001,
    officer_port: int = 8002,
    log_level: str = "info",
):
    """Start and run both Citizen and Officer MCP servers concurrently."""
    config_citizen = uvicorn.Config(
        citizen_app,
        host=host,
        port=citizen_port,
        log_level=log_level,
        access_log=False,
    )
    config_officer = uvicorn.Config(
        officer_app,
        host=host,
        port=officer_port,
        log_level=log_level,
        access_log=False,
    )

    server_citizen = uvicorn.Server(config_citizen)
    server_officer = uvicorn.Server(config_officer)

    logger.info("=" * 60)
    logger.info("Starting Sewa Setu MCP Multi-Server Engine")
    logger.info("• Port %d: Citizen MCP Server + Evaluation Dashboard (/eval-dashboard)", citizen_port)
    logger.info("• Port %d: Block Officer MCP Server", officer_port)
    logger.info("=" * 60)

    loop = asyncio.get_running_loop()

    def handle_signal():
        logger.info("Shutdown signal received. Gracefully terminating servers...")
        server_citizen.should_exit = True
        server_officer.should_exit = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, handle_signal)
        except (NotImplementedError, RuntimeError):
            pass

    try:
        await asyncio.gather(
            server_citizen.serve(),
            server_officer.serve(),
        )
    except asyncio.CancelledError:
        logger.info("Server tasks cancelled.")
    finally:
        logger.info("All MCP servers terminated successfully.")


def main():
    host = os.environ.get("HOST", "0.0.0.0")
    citizen_port = int(os.environ.get("CITIZEN_PORT", "8001"))
    officer_port = int(os.environ.get("OFFICER_PORT", "8002"))
    log_level = os.environ.get("LOG_LEVEL", "info").lower()

    try:
        asyncio.run(
            run_servers(
                host=host,
                citizen_port=citizen_port,
                officer_port=officer_port,
                log_level=log_level,
            )
        )
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutdown requested by user or system.")


if __name__ == "__main__":
    main()
