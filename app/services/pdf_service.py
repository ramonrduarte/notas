import logging
import xml.etree.ElementTree as ET
from io import BytesIO

logger = logging.getLogger(__name__)

NS_NFSE = "http://www.sped.fazenda.gov.br/nfse"


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _fmt_cnpj(v: str) -> str:
    c = "".join(ch for ch in (v or "") if ch.isdigit())
    if len(c) == 14:
        return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    if len(c) == 11:
        return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"
    return v or "—"


def _fmt_currency(v: str) -> str:
    try:
        f = float(v)
        return f"R$ {f:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return v or "—"


def _fmt_date(s: str) -> str:
    if not s:
        return "—"
    p = s[:10].split("-")
    return f"{p[2]}/{p[1]}/{p[0]}" if len(p) == 3 else s[:10]


def _fmt_datetime(s: str) -> str:
    if not s:
        return "—"
    date_part = _fmt_date(s[:10])
    time_part = s[11:19] if len(s) > 10 else ""
    return f"{date_part} {time_part}".strip()


def _fmt_aliq(v: str) -> str:
    try:
        return f"{float(v):.2f}%".replace(".", ",")
    except Exception:
        return v or "—"


# ─── NF-e DANFE ───────────────────────────────────────────────────────────────

def generate_danfe(xml_bytes: bytes) -> bytes:
    from brazilfiscalreport.danfe import Danfe
    xml_str = xml_bytes.decode("utf-8", errors="replace")
    danfe = Danfe(xml=xml_str)
    buf = BytesIO()
    danfe.output(dest="F", name=buf)
    return buf.getvalue()


# ─── CT-e DACTE ───────────────────────────────────────────────────────────────

def generate_dacte(xml_bytes: bytes) -> bytes:
    from brazilfiscalreport.dacte import Dacte
    xml_str = xml_bytes.decode("utf-8", errors="replace")
    dacte = Dacte(xml=xml_str)
    buf = BytesIO()
    dacte.output(dest="F", name=buf)
    return buf.getvalue()


# ─── NFS-e Nacional — DANFSe ──────────────────────────────────────────────────

def generate_nfse_pdf(xml_bytes: bytes) -> bytes:
    """Gera o DANFSe v2.0 (layout do portal nacional) a partir do XML da NFS-e."""
    from app.services.danfse import generate_nfse_pdf as _gerar
    return _gerar(xml_bytes)
