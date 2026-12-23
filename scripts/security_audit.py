#!/usr/bin/env python3
"""
Algorithm Growth OS — Auditoría Permanente de Seguridad (CLI / Cron).
Ejecutar dentro del contenedor api o desde cron del servidor:
  docker compose -f /opt/algorithm/docker-compose.prod.yml exec -T api python scripts/security_audit.py
"""
import asyncio
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import database as db
from app.core.security_audit_engine import run_security_audit


def _check_pip_outdated_or_audit() -> dict:
    """Checks installed packages safely without failing if pip-audit is unavailable."""
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "check"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        return {"pip_check_ok": proc.returncode == 0, "summary": (proc.stdout or proc.stderr or "ok").strip()[:300]}
    except Exception as exc:
        return {"pip_check_ok": False, "summary": str(exc)[:200]}


async def _main() -> int:
    await db.init_db()
    try:
        report = await run_security_audit(triggered_by="cron", save_to_db=True)
        report["pip_integrity"] = _check_pip_outdated_or_audit()
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
        return 2 if report["critical_count"] > 0 else 0
    finally:
        await db.close_db()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
