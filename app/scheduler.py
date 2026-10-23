import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

logger = logging.getLogger(__name__)
_scheduler = BackgroundScheduler(timezone="America/Sao_Paulo")


def _run_scheduled_sync():
    from app.services.sync_service import run_sync
    logger.info("Sync agendado iniciado.")
    try:
        results = run_sync("all")
        tipos_656 = [
            tipo for tipo, r in results.items()
            if r.get("status") == "error" and "656" in (r.get("mensagem") or "")
        ]
        if tipos_656:
            logger.warning(
                f"Consumo indevido (656) para {tipos_656}. "
                "Próxima tentativa no sync agendado amanhã. "
                "NÃO acione sync manual — cada tentativa prolonga o bloqueio no SEFAZ."
            )
    except Exception as e:
        logger.error(f"Erro no sync agendado: {e}", exc_info=True)


def _run_nfe_lacunas():
    from app.services.sync_service import run_nfe_lacuna_tick
    try:
        run_nfe_lacuna_tick()
    except Exception as e:
        logger.error(f"Erro na conferência de lacunas NF-e: {e}", exc_info=True)


def start_scheduler(hour: int = 7, minute: int = 0, auto_sync: bool = True):
    _scheduler.remove_all_jobs()
    _scheduler.add_job(
        _run_scheduled_sync,
        CronTrigger(hour=hour, minute=minute),
        id="daily_sync",
        replace_existing=True,
    )
    # Lacunas NF-e: 1 consulta consNSU a cada 5 min (12/h, limite SEFAZ é 20/h).
    _scheduler.add_job(
        _run_nfe_lacunas,
        IntervalTrigger(minutes=5),
        id="nfe_lacunas",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    if not _scheduler.running:
        _scheduler.start()
    if not auto_sync:
        _scheduler.pause_job("daily_sync")
    logger.info(f"Scheduler iniciado: sync diário às {hour:02d}:{minute:02d}, ativo={auto_sync}")


def update_schedule(hour: int, minute: int, auto_sync: bool = True):
    _scheduler.reschedule_job(
        "daily_sync",
        trigger=CronTrigger(hour=hour, minute=minute),
    )
    job = _scheduler.get_job("daily_sync")
    if job:
        if auto_sync:
            job.resume()
        else:
            job.pause()
    logger.info(f"Schedule atualizado: sync diário às {hour:02d}:{minute:02d}, ativo={auto_sync}")


def get_next_run_times() -> dict:
    result = {}
    try:
        job = _scheduler.get_job("daily_sync")
        if job:
            result["auto_sync_paused"] = job.next_run_time is None
            if job.next_run_time:
                result["next_scheduled"] = job.next_run_time.isoformat()
    except Exception:
        pass
    return result


def stop_scheduler():
    if _scheduler.running:
        _scheduler.shutdown(wait=False)
