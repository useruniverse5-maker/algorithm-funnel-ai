import asyncio
from pathlib import Path
import signal
import time
from app.core.realtime import inbox_hub
from app.database import close_db, fetch_due_funnel_runs, init_db
from app.processor import (
    close_http_client,
    execute_funnel_step,
    init_http_client,
    process_incoming_message,
    process_meta_lead_ad_event,
    process_whatsapp_echo,
)
from app.redis_client import close_redis, dequeue_job, init_redis

_running = True
HEARTBEAT_FILE = Path("/tmp/worker_heartbeat")


def _touch_heartbeat() -> None:
    try:
        HEARTBEAT_FILE.write_text(str(int(time.time())), encoding="utf-8")
    except Exception:
        pass


def _handle_shutdown(*_args):
    global _running
    print("[WORKER]: Shutting down gracefully...")
    _running = False


async def _funnel_scheduler_loop() -> None:
    """Polls due automated sales funnel steps every 15 seconds and executes them."""
    while _running:
        try:
            due_runs = await fetch_due_funnel_runs(limit=10)
            for run in due_runs:
                await execute_funnel_step(run)
        except Exception as exc:
            print(f"[FUNNEL SCHEDULER ERROR]: {exc}")
        await asyncio.sleep(15)


async def run_worker() -> None:
    signal.signal(signal.SIGINT, _handle_shutdown)
    signal.signal(signal.SIGTERM, _handle_shutdown)

    await init_redis()
    await init_db()
    await init_http_client()
    await inbox_hub.start(subscribe=False)
    _touch_heartbeat()
    print("[WORKER]: Ready (Queue Consumer + Realtime Publisher + Omnichannel Funnel Scheduler active)...", flush=True)

    scheduler_task = asyncio.create_task(_funnel_scheduler_loop())

    try:
        while _running:
            _touch_heartbeat()
            job = await dequeue_job(timeout=3)
            if not job:
                continue
            try:
                expected_tid = job.get("expected_tenant_id")
                if job.get("event_type") == "meta_lead_ad":
                    await process_meta_lead_ad_event(
                        job["leadgen_id"],
                        job.get("channel_account_id", ""),
                        expected_tenant_id=expected_tid,
                    )
                elif job.get("event_type") == "whatsapp_echo":
                    await process_whatsapp_echo(
                        user_phone=job["user_phone"],
                        text=job["text"],
                        channel_account_id=job.get("channel_account_id"),
                        expected_tenant_id=expected_tid,
                    )
                else:
                    await process_incoming_message(
                        user_phone=job["sender_id"],
                        customer_name=job.get("sender_name", "Usuario"),
                        text=job["text"],
                        channel=job.get("channel", "whatsapp"),
                        channel_account_id=job.get("channel_account_id"),
                        media_type=job.get("media_type", ""),
                        expected_tenant_id=expected_tid,
                    )
            except Exception as exc:
                print(f"[WORKER JOB ERROR]: {exc}", flush=True)
    finally:
        scheduler_task.cancel()
        await inbox_hub.stop()
        await close_http_client()
        await close_db()
        await close_redis()


if __name__ == "__main__":
    asyncio.run(run_worker())