import base64
import gzip
import logging
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime

import requests

from app.services.certificate import cert_files
from app.services import sefaz_throttle

logger = logging.getLogger(__name__)

NFE_DIST_URL_PROD = "https://www1.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx"
NFE_DIST_URL_HOM = "https://hom.nfe.fazenda.gov.br/NFeDistribuicaoDFe/NFeDistribuicaoDFe.asmx"

NS_NFE = "http://www.portalfiscal.inf.br/nfe"
NS_WSDL = "http://www.portalfiscal.inf.br/nfe/wsdl/NFeDistribuicaoDFe"
NS_SOAP = "http://www.w3.org/2003/05/soap-envelope"


class ConsumoIndevido(RuntimeError):
    """cStat 656 no distNSU. ult_sefaz = último NSU que o SEFAZ já entregou ao CNPJ."""

    def __init__(self, x_motivo: str, ult_local: str, ult_sefaz: str):
        self.ult_local = int(ult_local or 0)
        self.ult_sefaz = int(ult_sefaz) if (ult_sefaz or "").isdigit() else 0
        super().__init__(
            f"NF-e DistDFe: Consumo Indevido (cStat 656) - {x_motivo}. "
            "O SEFAZ bloqueia o CNPJ por 1 hora; cada nova tentativa reinicia a contagem."
        )


def _build_soap(cnpj: str, ult_nsu: str, tp_amb: str, cuf: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">
  <soap12:Body>
    <nfeDistDFeInteresse xmlns="{NS_WSDL}">
      <nfeDadosMsg>
        <distDFeInt versao="1.01" xmlns="{NS_NFE}">
          <tpAmb>{tp_amb}</tpAmb>
          <cUFAutor>{cuf}</cUFAutor>
          <CNPJ>{cnpj}</CNPJ>
          <distNSU>
            <ultNSU>{ult_nsu.zfill(15)}</ultNSU>
          </distNSU>
        </distDFeInt>
      </nfeDadosMsg>
    </nfeDistDFeInteresse>
  </soap12:Body>
</soap12:Envelope>"""


def _parse_response(xml_text: str) -> tuple[str, str, str, str, list]:
    """Returns (cStat, xMotivo, ultNSU, maxNSU, docs).
    docs = list of (nsu, schema, xml_bytes)."""
    root = ET.fromstring(xml_text)
    ret = root.find(f".//{{{NS_NFE}}}retDistDFeInt")
    if ret is None:
        raise ValueError(f"retDistDFeInt not found. Response:\n{xml_text[:500]}")

    c_stat = ret.findtext(f"{{{NS_NFE}}}cStat", "")
    x_motivo = ret.findtext(f"{{{NS_NFE}}}xMotivo", "")
    ult_nsu = ret.findtext(f"{{{NS_NFE}}}ultNSU", "000000000000000")
    max_nsu = ret.findtext(f"{{{NS_NFE}}}maxNSU", "000000000000000")

    docs = []
    lote = ret.find(f"{{{NS_NFE}}}loteDistDFeInt")
    if lote is not None:
        for doc_zip in lote.findall(f"{{{NS_NFE}}}docZip"):
            nsu = doc_zip.get("NSU", "")
            schema = doc_zip.get("schema", "")
            compressed = base64.b64decode(doc_zip.text or "")
            xml_bytes = gzip.decompress(compressed)
            docs.append((nsu, schema, xml_bytes))

    return c_stat, x_motivo, ult_nsu, max_nsu, docs


def _extract_nfe_cnpjs(xml_bytes: bytes) -> tuple[str, str]:
    """Retorna (emit_cnpj, dest_cnpj) para filtragem por direção."""
    try:
        root = ET.fromstring(xml_bytes)
        ns = NS_NFE
        emit_cnpj = root.findtext(f".//{{{ns}}}emit/{{{ns}}}CNPJ") or ""
        dest_cnpj = (root.findtext(f".//{{{ns}}}dest/{{{ns}}}CNPJ") or
                     root.findtext(f".//{{{ns}}}dest/{{{ns}}}CPF") or "")
        return emit_cnpj, dest_cnpj
    except Exception:
        return "", ""


def _extract_nfe_meta(xml_bytes: bytes) -> dict:
    """Extract key metadata from procNFe or resNFe XML."""
    try:
        root = ET.fromstring(xml_bytes)
        ns = NS_NFE

        # procNFe has NFe/infNFe
        ide = root.find(f".//{{{ns}}}ide")
        emit = root.find(f".//{{{ns}}}emit")
        dest = root.find(f".//{{{ns}}}dest")
        total = root.find(f".//{{{ns}}}vNF")
        inf_nfe = root.find(f".//{{{ns}}}infNFe")

        chave = ""
        if inf_nfe is not None:
            chave = inf_nfe.get("Id", "").replace("NFe", "")

        data_emissao = ""
        if ide is not None:
            data_emissao = ide.findtext(f"{{{ns}}}dhEmi") or ide.findtext(f"{{{ns}}}dEmi") or ""

        emitente = ""
        if emit is not None:
            emitente = emit.findtext(f"{{{ns}}}xNome") or emit.findtext(f"{{{ns}}}CNPJ") or ""

        destinatario = ""
        if dest is not None:
            destinatario = dest.findtext(f"{{{ns}}}xNome") or dest.findtext(f"{{{ns}}}CNPJ") or ""

        valor = total.text if total is not None else ""

        numero = ""
        if ide is not None:
            numero = ide.findtext(f"{{{ns}}}nNF") or ""

        return {"chave": chave, "emitente": emitente, "destinatario": destinatario,
                "valor": valor, "data_emissao": data_emissao[:10], "numero": numero}
    except Exception:
        return {"chave": "", "emitente": "", "destinatario": "", "valor": "", "data_emissao": "", "numero": ""}


def _save_docs(docs: list, cnpj: str, xml_dir: Path, direction: str = "ambas",
               only_authorized: bool = False) -> list:
    """Grava os XMLs em xml_dir/nfe/AAAA/MM e retorna os metadados dos que foram salvos."""
    saved = []
    for nsu, schema, xml_bytes in docs:
        # Filtro: somente autorizadas (procNFe)
        if only_authorized and not schema.startswith("procNFe"):
            continue

        # Filtro de direção (emitidas/recebidas) — só aplica em procNFe
        if direction != "ambas" and schema.startswith("procNFe"):
            emit_cnpj, dest_cnpj = _extract_nfe_cnpjs(xml_bytes)
            if direction == "emitidas" and emit_cnpj != cnpj:
                continue
            if direction == "recebidas" and dest_cnpj != cnpj:
                continue

        meta = _extract_nfe_meta(xml_bytes)
        chave = meta["chave"] or nsu

        # Determine subfolder by date
        date_str = meta["data_emissao"][:7].replace("-", "") if meta["data_emissao"] else datetime.now().strftime("%Y%m")
        year, month = date_str[:4], date_str[4:6]
        dest_dir = xml_dir / "nfe" / year / month
        dest_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{chave or nsu}.xml"
        file_path = dest_dir / filename
        file_path.write_bytes(xml_bytes)

        saved.append({
            "nsu": nsu,
            "chave": meta["chave"],
            "schema": schema,
            "file_path": str(file_path.relative_to(xml_dir.parent)),
            "emitente": meta["emitente"],
            "destinatario": meta["destinatario"],
            "valor": meta["valor"],
            "data_emissao": meta["data_emissao"],
            "numero": meta["numero"],
        })
    return saved


def _build_soap_cons_nsu(cnpj: str, nsu: str, tp_amb: str, cuf: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<soap12:Envelope xmlns:soap12="http://www.w3.org/2003/05/soap-envelope">
  <soap12:Body>
    <nfeDistDFeInteresse xmlns="{NS_WSDL}">
      <nfeDadosMsg>
        <distDFeInt versao="1.01" xmlns="{NS_NFE}">
          <tpAmb>{tp_amb}</tpAmb>
          <cUFAutor>{cuf}</cUFAutor>
          <CNPJ>{cnpj}</CNPJ>
          <consNSU>
            <NSU>{nsu.zfill(15)}</NSU>
          </consNSU>
        </distDFeInt>
      </nfeDadosMsg>
    </nfeDistDFeInteresse>
  </soap12:Body>
</soap12:Envelope>"""


def consultar_nsu(pfx_path: Path, password: str, cnpj: str, nsu: str,
                  xml_dir: Path, tp_amb: str = "1", cuf: str = "43",
                  direction: str = "ambas") -> tuple[str, str, str, list]:
    """Consulta avulsa de um único NSU (consNSU).

    Diferente do distNSU, não exige seguir a sequência de ultNSU — por isso convive
    com outro sistema (ex.: contador) que use a fila do mesmo CNPJ. Limite do SEFAZ:
    20 consultas avulsas (consNSU + consChNFe) por hora por CNPJ.
    Returns (cStat, xMotivo, maxNSU, saved_meta).
    """
    url = NFE_DIST_URL_PROD if tp_amb == "1" else NFE_DIST_URL_HOM
    with cert_files(pfx_path, password) as (cert_f, key_f):
        sefaz_throttle.throttle("nfe_avulsa")
        resp = requests.post(
            url,
            data=_build_soap_cons_nsu(cnpj, nsu, tp_amb, cuf).encode("utf-8"),
            headers={
                "Content-Type": f'application/soap+xml; charset=utf-8; action="{NS_WSDL}/nfeDistDFeInteresse"',
            },
            cert=(cert_f, key_f),
            verify=True,
            timeout=60,
        )
        resp.raise_for_status()

    c_stat, x_motivo, _, max_nsu, docs = _parse_response(resp.text)
    logger.info(f"NF-e consNSU {nsu}: cStat={c_stat} ({x_motivo}), {len(docs)} docs, maxNSU={max_nsu}")
    saved = _save_docs(docs, cnpj, xml_dir, direction) if c_stat == "138" else []
    return c_stat, x_motivo, max_nsu, saved


def sync_nfe(pfx_path: Path, password: str, cnpj: str, ult_nsu: str,
             xml_dir: Path, tp_amb: str = "1", cuf: str = "43",
             cancel_flag=None, direction: str = "ambas",
             only_authorized: bool = False, on_batch=None) -> tuple[str, int, list]:
    """
    Download all NF-e since ult_nsu.
    Returns (new_ult_nsu, total_docs, saved_docs_metadata).
    saved_docs_metadata = list of dicts with document info.

    on_batch(new_ult_nsu, batch_meta) é chamado após cada resposta do SEFAZ para
    persistir o progresso imediatamente. Pela NT 2014.002 toda consulta deve usar
    o ultNSU da resposta anterior; se o progresso se perder (erro no meio do loop),
    a próxima execução reenviaria um NSU antigo e o SEFAZ responde cStat 656.
    """
    url = NFE_DIST_URL_PROD if tp_amb == "1" else NFE_DIST_URL_HOM
    current_nsu = ult_nsu
    total_saved = 0
    saved_meta = []

    with cert_files(pfx_path, password) as (cert_f, key_f):
        session = requests.Session()
        session.cert = (cert_f, key_f)
        session.verify = True

        while True:
            if cancel_flag and cancel_flag.is_set():
                raise RuntimeError("Sync NF-e cancelado pelo usuário.")
            soap_body = _build_soap(cnpj, current_nsu, tp_amb, cuf)
            logger.info(f"NF-e DistDFe: consultando a partir de NSU {current_nsu}")

            sefaz_throttle.throttle("nfe")
            try:
                resp = session.post(
                    url,
                    data=soap_body.encode("utf-8"),
                    headers={
                        "Content-Type": f'application/soap+xml; charset=utf-8; action="{NS_WSDL}/nfeDistDFeInteresse"',
                    },
                    timeout=60,
                )
                resp.raise_for_status()
            except requests.RequestException as e:
                logger.error(f"NF-e DistDFe request error: {e}")
                raise

            c_stat, x_motivo, ult_nsu_resp, max_nsu, docs = _parse_response(resp.text)
            logger.info(f"NF-e DistDFe: cStat={c_stat} ({x_motivo}), {len(docs)} docs, maxNSU={max_nsu}")

            if c_stat == "656":
                # O retorno 656 informa o último NSU já entregue ao CNPJ (possivelmente a
                # outro sistema, ex.: contador). Quem chama decide como tratar o salto.
                raise ConsumoIndevido(x_motivo, current_nsu, ult_nsu_resp)

            if c_stat not in ("137", "138"):
                raise RuntimeError(f"NF-e DistDFe erro: {c_stat} - {x_motivo}")

            batch_meta = _save_docs(docs, cnpj, xml_dir, direction, only_authorized)
            total_saved += len(batch_meta)

            saved_meta.extend(batch_meta)
            current_nsu = ult_nsu_resp
            if on_batch:
                on_batch(current_nsu, batch_meta)

            # 137 = nenhum doc localizado (fim); 138 = doc localizado (continuar)
            if c_stat == "137" or ult_nsu_resp == max_nsu:
                break

            # throttle no início do próximo loop controla o intervalo

    return current_nsu, total_saved, saved_meta
