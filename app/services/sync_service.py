import logging
import threading
from datetime import datetime, timedelta
from app import config, database
from app.services import nfe_service, cte_service, nfse_service, sefaz_throttle

logger = logging.getLogger(__name__)


def _load_base():
    """Valida config e retorna (cfg, pfx_path, cnpj, tp_amb, cuf, xml_dir)."""
    cfg = config.load_config()
    pfx_path = config.get_cert_path()
    if not pfx_path:
        raise RuntimeError("Certificado não configurado. Acesse Configurações e faça o upload do .pfx.")
    if not cfg.get("cnpj"):
        raise RuntimeError("CNPJ não configurado. Acesse Configurações.")
    if not cfg.get("cert_password"):
        raise RuntimeError("Senha do certificado não configurada.")
    cnpj = cfg["cnpj"].replace(".", "").replace("/", "").replace("-", "")
    return cfg, pfx_path, cnpj, cfg.get("ambiente", "1"), cfg.get("uf_code", "43"), config.XML_DIR


def run_sync(tipo: str = "all", cancel_flag: threading.Event = None) -> dict:
    cfg, pfx_path, cnpj, tp_amb, cuf, xml_dir = _load_base()
    results = {}

    extras = {
        "nfe_direction": cfg.get("nfe_direction", "ambas"),
        "cte_role":      cfg.get("cte_role", "tomador"),
        "nfse_role":     cfg.get("nfse_role", "ambas"),
    }

    if tipo in ("nfe", "all") and cfg.get("sync_nfe", True):
        if cancel_flag and cancel_flag.is_set():
            results["nfe"] = {"status": "error", "mensagem": "Cancelado pelo usuário."}
        else:
            results["nfe"] = _sync_tipo("nfe", pfx_path, cfg["cert_password"], cnpj, xml_dir, tp_amb, cuf, cancel_flag, **extras)

    if tipo in ("cte", "all") and cfg.get("sync_cte", True):
        if cancel_flag and cancel_flag.is_set():
            results["cte"] = {"status": "error", "mensagem": "Cancelado pelo usuário."}
        else:
            results["cte"] = _sync_tipo("cte", pfx_path, cfg["cert_password"], cnpj, xml_dir, tp_amb, cuf, cancel_flag, **extras)

    if tipo in ("nfse", "all") and cfg.get("sync_nfse", True):
        if cancel_flag and cancel_flag.is_set():
            results["nfse"] = {"status": "error", "mensagem": "Cancelado pelo usuário."}
        else:
            results["nfse"] = _sync_tipo("nfse", pfx_path, cfg["cert_password"], cnpj, xml_dir, tp_amb, cuf, cancel_flag, **extras)

    return results


def run_recovery(tipos: list[str], only_authorized: bool,
                 cancel_flag: threading.Event = None) -> dict:
    """Baixa documentos históricos em pasta separada (xmls_historico/).
    Continua de onde parou — para reiniciar do zero, resete os NSUs _hist antes de chamar."""
    cfg, pfx_path, cnpj, tp_amb, cuf, _ = _load_base()
    hist_dir = config.HIST_DIR
    results = {}

    extras = {
        "nfe_direction":   cfg.get("nfe_direction", "ambas"),
        "cte_role":        cfg.get("cte_role", "tomador"),
        "nfse_role":       cfg.get("nfse_role", "ambas"),
        "only_authorized": only_authorized,
    }

    for tipo_base in tipos:
        tipo_hist = f"{tipo_base}_hist"
        if tipo_base == "nfe":
            # Uma segunda sequência de NSU (desde 0) para o mesmo CNPJ é "consulta fora
            # de sequência" pela NT 2014.002 e gera cStat 656 — inclusive no sync diário.
            results[tipo_hist] = {
                "status": "error",
                "mensagem": "Recuperação histórica de NF-e por NSU desativada: gera cStat 656 "
                            "(o SEFAZ só aceita uma sequência de NSU por CNPJ). "
                            "Use a recuperação por chave de acesso.",
            }
            continue
        if cancel_flag and cancel_flag.is_set():
            results[tipo_hist] = {"status": "error", "mensagem": "Cancelado pelo usuário."}
            continue
        results[tipo_hist] = _sync_tipo(
            tipo_hist, pfx_path, cfg["cert_password"], cnpj, hist_dir, tp_amb, cuf, cancel_flag, **extras
        )

    return results


_NFE_COOLDOWN_HOURS = 6
# O bloqueio 656 do SEFAZ dura 1h (reiniciado a cada nova tentativa). Uma margem
# progressiva de 3h → 6h → 12h basta e nunca impede o sync agendado do dia seguinte.
_NFE_656_BASE_BACKOFF_HOURS = 3
_NFE_656_MAX_BACKOFF_HOURS = 12


def get_nfe_block_info(tipo: str = "nfe") -> dict:
    """Retorna informações sobre bloqueio 656 ativo com backoff progressivo.

    Retorna dict com chaves: is_blocked, backoff_hours, consecutive, blocked_until (ISO ou None).
    Backoff cresce exponencialmente: 3h → 6h → 12h (teto).
    """
    last_err_msg, last_err_time = database.get_last_error_sync(tipo)
    if not last_err_time or "656" not in (last_err_msg or ""):
        return {"is_blocked": False, "backoff_hours": 0, "consecutive": 0, "blocked_until": None}

    consecutive = database.count_consecutive_656_errors(tipo)
    backoff_hours = min(_NFE_656_BASE_BACKOFF_HOURS * (2 ** (consecutive - 1)), _NFE_656_MAX_BACKOFF_HOURS)

    last_err_dt = datetime.fromisoformat(last_err_time)
    blocked_until_dt = last_err_dt + timedelta(hours=backoff_hours)

    is_blocked = datetime.now() < blocked_until_dt
    return {
        "is_blocked": is_blocked,
        "backoff_hours": backoff_hours,
        "consecutive": consecutive,
        "blocked_until": blocked_until_dt.isoformat() if is_blocked else None,
    }


def _sync_tipo(tipo: str, pfx_path, password, cnpj, xml_dir, tp_amb, cuf,
               cancel_flag: threading.Event = None, only_authorized: bool = False,
               nfe_direction: str = "ambas", cte_role: str = "tomador",
               nfse_role: str = "ambas") -> dict:
    base = tipo.replace("_hist", "")

    ult_nsu = database.get_ult_nsu(tipo)
    log_id = database.start_sync_log(tipo, ult_nsu)

    # NF-e DistDFe: proteções contra cStat 656
    if base == "nfe" and not tipo.endswith("_hist"):
        # 1. Cooldown após último sucesso
        last_ok = database.get_last_success_time(tipo)
        if last_ok:
            elapsed = datetime.now() - datetime.fromisoformat(last_ok)
            if elapsed < timedelta(hours=_NFE_COOLDOWN_HOURS):
                h = int(elapsed.total_seconds() // 3600)
                m = int((elapsed.total_seconds() % 3600) // 60)
                msg = (
                    f"NF-e sincronizada há {h}h{m:02d}min. "
                    f"Aguarde ao menos {_NFE_COOLDOWN_HOURS}h entre sincronizações para evitar cStat 656."
                )
                logger.warning(msg)
                database.finish_sync_log(log_id, "skipped", ult_nsu, 0, msg)
                return {"status": "skipped", "mensagem": msg}

        # 2. Backoff progressivo após bloqueio 656 (3h → 6h → 12h)
        block_info = get_nfe_block_info(tipo)
        if block_info["is_blocked"]:
            elapsed_block = datetime.now() - datetime.fromisoformat(database.get_last_error_sync(tipo)[1])
            h = int(elapsed_block.total_seconds() // 3600)
            m = int((elapsed_block.total_seconds() % 3600) // 60)
            remaining_secs = block_info["backoff_hours"] * 3600 - elapsed_block.total_seconds()
            remaining_h = int(remaining_secs // 3600) + 1
            msg = (
                f"NF-e bloqueada pelo SEFAZ (cStat 656) há {h}h{m:02d}min "
                f"(bloqueio consecutivo #{block_info['consecutive']}, aguardando {block_info['backoff_hours']}h). "
                f"Próxima tentativa em {remaining_h}h para não prolongar o bloqueio."
            )
            logger.warning(msg)
            database.finish_sync_log(log_id, "skipped", ult_nsu, 0, msg)
            return {"status": "skipped", "mensagem": msg}
    logger.info(f"Iniciando sync {tipo.upper()} a partir de NSU {ult_nsu}")

    if base == "nfe":
        return _sync_nfe(tipo, log_id, ult_nsu, pfx_path, password, cnpj, xml_dir,
                         tp_amb, cuf, cancel_flag, nfe_direction, only_authorized)

    try:
        if base == "cte":
            new_nsu, total, meta_list = cte_service.sync_cte(
                pfx_path, password, cnpj, ult_nsu, xml_dir, tp_amb, cuf, cancel_flag,
                cte_role=cte_role, only_authorized=only_authorized,
            )
        else:  # nfse / nfse_hist
            new_nsu, total, meta_list = nfse_service.sync_nfse(
                pfx_path, password, cnpj, ult_nsu, xml_dir, tp_amb, cancel_flag,
                nfse_role=nfse_role,
            )

        for m in meta_list:
            database.save_document(
                tipo=tipo, nsu=m["nsu"], chave=m["chave"], schema=m["schema"],
                file_path=m["file_path"], emitente=m["emitente"],
                destinatario=m["destinatario"], tomador=m.get("tomador", ""),
                valor=m["valor"], data_emissao=m["data_emissao"],
                numero=m.get("numero", ""),
            )

        database.set_ult_nsu(tipo, new_nsu)
        database.finish_sync_log(log_id, "success", new_nsu, total)
        logger.info(f"Sync {tipo.upper()} concluído: {total} documentos, NSU final {new_nsu}")
        return {"status": "success", "documentos": total, "nsu_final": new_nsu}

    except Exception as e:
        logger.error(f"Erro no sync {tipo.upper()}: {e}", exc_info=True)
        database.finish_sync_log(log_id, "error", ult_nsu, 0, str(e))
        return {"status": "error", "mensagem": str(e)}


def _save_meta(tipo: str, m: dict):
    database.save_document(
        tipo=tipo, nsu=m["nsu"], chave=m["chave"], schema=m["schema"],
        file_path=m["file_path"], emitente=m["emitente"],
        destinatario=m["destinatario"], tomador=m.get("tomador", ""),
        valor=m["valor"], data_emissao=m["data_emissao"],
        numero=m.get("numero", ""),
    )


def _sync_nfe(tipo, log_id, ult_nsu, pfx_path, password, cnpj, xml_dir,
              tp_amb, cuf, cancel_flag, nfe_direction, only_authorized) -> dict:
    """Sync NF-e persistindo NSU e documentos a cada lote.

    Se o progresso só fosse gravado no fim, qualquer erro no meio do loop faria a
    próxima execução reenviar um ultNSU antigo — consulta fora de sequência, que o
    SEFAZ pune com cStat 656 (e o ciclo se repetia indefinidamente).
    """
    if not sefaz_throttle.nfe_lock.acquire(blocking=False):
        msg = "Já existe uma consulta NF-e em andamento (sync ou recuperação)."
        database.finish_sync_log(log_id, "skipped", ult_nsu, 0, msg)
        return {"status": "skipped", "mensagem": msg}

    state = {"nsu": ult_nsu}

    def on_batch(new_nsu: str, batch_meta: list):
        for m in batch_meta:
            _save_meta(tipo, m)
        database.set_ult_nsu(tipo, new_nsu)
        state["nsu"] = new_nsu

    try:
        new_nsu, total, _ = nfe_service.sync_nfe(
            pfx_path, password, cnpj, ult_nsu, xml_dir, tp_amb, cuf, cancel_flag,
            direction=nfe_direction, only_authorized=only_authorized, on_batch=on_batch,
        )
        database.finish_sync_log(log_id, "success", new_nsu, total)
        logger.info(f"Sync {tipo.upper()} concluído: {total} documentos, NSU final {new_nsu}")
        return {"status": "success", "documentos": total, "nsu_final": new_nsu}
    except nfe_service.ConsumoIndevido as e:
        msg = str(e)
        local = int(state["nsu"] or 0)
        if e.ult_sefaz > local and not tipo.endswith("_hist"):
            # Outro sistema (ex.: contador) já recebeu os NSUs local+1..ult_sefaz.
            # Segue a fila a partir do NSU informado e confere o intervalo por consNSU.
            database.add_lacuna(local + 1, e.ult_sefaz)
            database.set_ult_nsu(tipo, str(e.ult_sefaz).zfill(15))
            state["nsu"] = str(e.ult_sefaz).zfill(15)
            qtd = e.ult_sefaz - local
            msg += (f" NSUs {local + 1}–{e.ult_sefaz} ({qtd}) foram entregues a outro sistema; "
                    f"serão conferidos por consulta avulsa ao longo do dia (~{-(-qtd // 12)}h).")
        logger.warning(msg)
        database.finish_sync_log(log_id, "error", state["nsu"], 0, msg)
        return {"status": "error", "mensagem": msg}
    except Exception as e:
        logger.error(f"Erro no sync {tipo.upper()}: {e}", exc_info=True)
        database.finish_sync_log(log_id, "error", state["nsu"], 0, str(e))
        return {"status": "error", "mensagem": str(e)}
    finally:
        sefaz_throttle.nfe_lock.release()


# ── Conferência de lacunas NF-e ───────────────────────────────────────────────
# Quando outro sistema (ex.: contador) usa a fila distNSU do mesmo CNPJ, o 656 do
# sync diário informa até qual NSU a fila já foi entregue. O intervalo que ficou
# com o outro sistema vira uma "lacuna", conferida aqui NSU a NSU via consNSU
# (sem regra de sequência; limite SEFAZ de 20/hora — usamos 12/hora), pulando os
# NSUs que já existem no banco.

_LACUNA_LOG = "nfe_lacuna"         # tipo no sync_log (não interfere no cooldown/backoff da fila)
_LACUNA_SEED = "nfe_lacuna_seed"   # nsu_state: marca a criação da lacuna inicial
_LACUNA_PAUSA_656_HORAS = 2
_LACUNA_PAUSA_ERRO_HORAS = 1
_LACUNA_JANELA_SYNC_MIN = 15       # não consulta nos 15 min antes do sync diário

_lacuna_status: dict = {"ultima_consulta": None, "ultimo_resultado": None, "pausado_ate": None}


def _semear_lacuna_inicial():
    """Uma única vez: cria a lacuna entre o maior NSU baixado e o NSU atual da fila
    (cobre o salto já adotado antes de existir a conferência de lacunas)."""
    if int(database.get_ult_nsu(_LACUNA_SEED) or 0):
        return
    max_doc = database.get_max_document_nsu("nfe")
    ult_fila = int(database.get_ult_nsu("nfe") or 0)
    if max_doc and ult_fila > max_doc:
        database.add_lacuna(max_doc + 1, ult_fila)
        logger.info(f"Lacuna NF-e inicial criada: NSU {max_doc + 1}–{ult_fila}")
    database.set_ult_nsu(_LACUNA_SEED, "1")


def get_lacunas_status() -> dict:
    lacunas = database.list_lacunas()
    faltam = sum(max(0, l["fim"] - l["proximo"] + 1) for l in lacunas)
    return {"lacunas": lacunas, "faltam": faltam, **_lacuna_status}


def _perto_do_sync_diario(cfg: dict, now: datetime) -> bool:
    alvo = now.replace(hour=int(cfg.get("schedule_hour", 7)),
                       minute=int(cfg.get("schedule_minute", 0)), second=0, microsecond=0)
    return timedelta(0) <= alvo - now <= timedelta(minutes=_LACUNA_JANELA_SYNC_MIN)


def run_nfe_lacuna_tick() -> dict:
    """Executa no máximo UMA consulta consNSU. Chamado pelo scheduler a cada 5 min."""
    cfg = config.load_config()
    if not cfg.get("sync_nfe", True) or not cfg.get("auto_sync", True):
        return {"status": "off"}

    _semear_lacuna_inicial()

    now = datetime.now()
    pausa = _lacuna_status["pausado_ate"]
    if pausa and now < datetime.fromisoformat(pausa):
        return {"status": "paused"}
    if _perto_do_sync_diario(cfg, now):
        return {"status": "waiting_daily_sync"}

    lacunas = database.list_lacunas()
    if not lacunas:
        return {"status": "idle"}
    lac = lacunas[0]

    # Pula, sem consultar o SEFAZ, os NSUs que já estão no sistema
    proximo = lac["proximo"]
    while proximo <= lac["fim"] and database.nsu_exists("nfe", proximo):
        proximo += 1
    if proximo > lac["fim"]:
        return _concluir_lacuna(lac)
    database.update_lacuna(lac["id"], proximo, lac["recuperados"])

    try:
        _, pfx_path, cnpj, tp_amb, cuf, xml_dir = _load_base()
    except RuntimeError as e:
        return {"status": "off", "mensagem": str(e)}

    if not sefaz_throttle.nfe_lock.acquire(blocking=False):
        return {"status": "busy"}
    try:
        _lacuna_status["ultima_consulta"] = now.isoformat()
        c_stat, x_motivo, _, metas = nfe_service.consultar_nsu(
            pfx_path, cfg["cert_password"], cnpj, str(proximo), xml_dir, tp_amb, cuf,
            direction=cfg.get("nfe_direction", "ambas"),
        )
    except Exception as e:
        logger.error(f"Lacuna NF-e: erro ao consultar NSU {proximo}: {e}")
        _lacuna_status["ultimo_resultado"] = f"Erro de comunicação no NSU {proximo}: {e}"
        _lacuna_status["pausado_ate"] = (now + timedelta(hours=_LACUNA_PAUSA_ERRO_HORAS)).isoformat()
        return {"status": "error", "mensagem": str(e)}
    finally:
        sefaz_throttle.nfe_lock.release()

    if c_stat == "656":
        msg = f"Conferência de lacuna NF-e: Consumo Indevido (cStat 656) no NSU {proximo} - {x_motivo}"
        _lacuna_status["ultimo_resultado"] = msg
        _lacuna_status["pausado_ate"] = (now + timedelta(hours=_LACUNA_PAUSA_656_HORAS)).isoformat()
        log_id = database.start_sync_log(_LACUNA_LOG, str(proximo).zfill(15))
        database.finish_sync_log(log_id, "error", str(proximo).zfill(15), 0, msg)
        logger.warning(msg)
        return {"status": "error", "mensagem": msg}

    if c_stat not in ("137", "138"):
        _lacuna_status["ultimo_resultado"] = f"NSU {proximo}: cStat {c_stat} - {x_motivo}"
        _lacuna_status["pausado_ate"] = (now + timedelta(hours=_LACUNA_PAUSA_ERRO_HORAS)).isoformat()
        logger.warning(f"Lacuna NF-e: {_lacuna_status['ultimo_resultado']}")
        return {"status": "error", "mensagem": _lacuna_status["ultimo_resultado"]}

    # 138 = documento encontrado; 137 = NSU sem documento disponível -> segue
    for m in metas:
        _save_meta("nfe", m)
    recuperados = lac["recuperados"] + len(metas)
    _lacuna_status["ultimo_resultado"] = f"NSU {proximo}: cStat {c_stat} - {x_motivo} ({len(metas)} doc salvo(s))"
    _lacuna_status["pausado_ate"] = None
    lac.update(proximo=proximo + 1, recuperados=recuperados)
    database.update_lacuna(lac["id"], lac["proximo"], recuperados)
    if lac["proximo"] > lac["fim"]:
        _concluir_lacuna(lac)
    return {"status": "success", "cStat": c_stat, "documentos": len(metas), "proximo_nsu": proximo + 1}


def _concluir_lacuna(lac: dict) -> dict:
    database.delete_lacuna(lac["id"])
    msg = (f"Lacuna NF-e NSU {lac['inicio']}–{lac['fim']} conferida: "
           f"{lac['recuperados']} documento(s) recuperado(s) por consulta avulsa.")
    log_id = database.start_sync_log(_LACUNA_LOG, str(lac["inicio"]).zfill(15))
    database.finish_sync_log(log_id, "success", str(lac["fim"]).zfill(15), lac["recuperados"], msg)
    logger.info(msg)
    return {"status": "done", "mensagem": msg}
