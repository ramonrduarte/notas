"""DANFSe v2.0 — Documento Auxiliar da NFS-e Nacional.

Layout baseado no modelo do portal nacional (ModeloReformaTributariaNacional.rtm):
grade de 4 colunas, rótulos em negrito 6pt, valores 7pt, título de cada bloco
numa faixa cinza à esquerda e linha separando os blocos.
"""
import xml.etree.ElementTree as ET
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, Frame, HRFlowable, PageTemplate, Paragraph,
                                Spacer, Table, TableStyle)

NS = "http://www.sped.fazenda.gov.br/nfse"
URL_CONSULTA = "https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave="

UF_IBGE = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO",
    "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL",
    "28": "SE", "29": "BA", "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR",
    "42": "SC", "43": "RS", "50": "MS", "51": "MT", "52": "GO", "53": "DF",
}

TP_EMIT = {"1": "Prestador", "2": "Tomador", "3": "Intermediário"}
C_STAT = {"100": "NFS-e Gerada", "101": "NFS-e de Substituição Gerada",
          "102": "NFS-e de Decisão Judicial", "103": "NFS-e Avulsa"}
FIN_NFSE = {"0": "NFS-e regular"}
AMB_GER = {"1": "Prefeitura", "2": "Sefin Nacional NFS-e"}
TP_AMB = {"1": "Produção", "2": "Homologação"}
OP_SIMP_NAC = {
    "1": "Não Optante",
    "2": "Optante - Microempreendedor Individual (MEI)",
    "3": "Optante - Microempresa ou Empresa de Pequeno Porte (ME/EPP)",
}
REG_AP_SN = {
    "1": "Regime de apuração dos tributos federais e municipal pelo SN",
    "2": "Regime de apuração dos tributos federais pelo SN e o ISSQN pela NFS-e "
         "conforme respectiva legislação municipal do tributo",
    "3": "Regime de apuração dos tributos federais e municipal pela NFS-e "
         "conforme respectivas legislações federal e municipal de cada tributo",
}
REG_ESP = {"0": "Nenhum", "1": "Ato Cooperado (Cooperativa)", "2": "Estimativa",
           "3": "Microempresa Municipal", "4": "Notário ou Registrador",
           "5": "Profissional Autônomo", "6": "Sociedade de Profissionais"}
TRIB_ISSQN = {"1": "Operação Tributável", "2": "Imunidade",
              "3": "Exportação de Serviço", "4": "Não Incidência"}
TP_RET_ISSQN = {"1": "Não Retido", "2": "Retido pelo Tomador", "3": "Retido pelo Intermediário"}
TP_SUSP = {"1": "Decisão Judicial", "2": "Processo Administrativo"}
TP_BM = {"1": "Isenção", "2": "Redução da BC (%)", "3": "Redução da BC (R$)",
         "4": "Alíquota Diferenciada"}
TP_RET_PISCOFINS = {
    "0": "PIS/COFINS/CSLL Não Retidos",
    "1": "PIS/COFINS Retidos",
    "2": "PIS/COFINS Não Retidos",
    "3": "PIS/COFINS/CSLL Retidos",
    "4": "PIS/COFINS Retidos, CSLL Não Retido",
    "5": "PIS Retido, COFINS/CSLL Não Retidos",
    "6": "COFINS Retido, PIS/CSLL Não Retidos",
    "7": "PIS Não Retido, COFINS/CSLL Retidos",
    "8": "PIS/COFINS Não Retidos, CSLL Retido",
    "9": "COFINS Não Retido, PIS/CSLL Retidos",
}

VAZIO = "-"


# ─── Municípios IBGE ──────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def _municipios() -> dict:
    tab = {}
    arq = Path(__file__).with_name("municipios_ibge.tsv")
    try:
        for linha in arq.read_text(encoding="utf-8").splitlines():
            cod, nome, uf = linha.split("\t")
            tab[cod] = (nome, uf)
    except FileNotFoundError:
        pass
    return tab


def _mun(cod: str) -> tuple[str, str]:
    """Código IBGE → (nome, UF). Sem tabela, devolve só a UF pelo prefixo."""
    cod = (cod or "").strip()
    if not cod:
        return "", ""
    return _municipios().get(cod, ("", UF_IBGE.get(cod[:2], "")))


# ─── Formatação ───────────────────────────────────────────────────────────────

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _br(f: float, casas=2) -> str:
    return f"{f:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _money(v) -> str:
    f = _num(v)
    return VAZIO if f is None else f"R$ {_br(f)}"


def _pct(v) -> str:
    f = _num(v)
    return VAZIO if f is None else f"{_br(f)}%"


def _doc(v: str) -> str:
    c = "".join(ch for ch in (v or "") if ch.isdigit())
    if len(c) == 14:
        return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    if len(c) == 11:
        return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"
    return v or ""


def _cep(v: str) -> str:
    c = "".join(ch for ch in (v or "") if ch.isdigit())
    return f"{c[:5]}-{c[5:]}" if len(c) == 8 else (v or "")


def _fone(v: str) -> str:
    c = "".join(ch for ch in (v or "") if ch.isdigit()).lstrip("0")
    if len(c) == 11:
        return f"({c[:2]}) {c[2:7]}-{c[7:]}"
    if len(c) == 10:
        return f"({c[:2]}) {c[2:6]}-{c[6:]}"
    return v or ""


def _data(s: str) -> str:
    p = (s or "")[:10].split("-")
    return f"{p[2]}/{p[1]}/{p[0]}" if len(p) == 3 else (s or "")


def _data_hora(s: str) -> str:
    if not s:
        return ""
    return f"{_data(s)} {s[11:19]}".strip()


def _ctrib(v: str) -> str:
    c = (v or "").strip()
    return f"{c[:2]}.{c[2:4]}.{c[4:6]}" if len(c) == 6 and c.isdigit() else c


def _nbs(v: str) -> str:
    c = (v or "").strip()
    return f"{c[0]}.{c[1:5]}.{c[5:7]}.{c[7:9]}" if len(c) == 9 and c.isdigit() else c


def _juntar(*partes, sep=" / ") -> str:
    return sep.join(p for p in partes if p)


# ─── Leitura do XML ───────────────────────────────────────────────────────────

class _No:
    """Acesso a um elemento do XML por caminhos relativos sem repetir o namespace."""

    def __init__(self, el):
        self.el = el

    def _path(self, caminho):
        return "/".join(f"{{{NS}}}{p}" for p in caminho.split("/"))

    def t(self, caminho: str) -> str:
        if self.el is None:
            return ""
        return (self.el.findtext(self._path(caminho)) or "").strip()

    def no(self, caminho: str) -> "_No":
        return _No(None if self.el is None else self.el.find(self._path(caminho)))

    def __bool__(self):
        return self.el is not None


def _pessoa(p: _No) -> dict:
    """Prestador/tomador/intermediário/destinatário → campos do DANFSe."""
    end = p.no("end")
    if not end:
        end = p.no("enderNac")
    nac = end.no("endNac")
    ext = end.no("endExt")
    if nac:
        cmun, cep = nac.t("cMun"), nac.t("CEP")
    else:
        cmun, cep = end.t("cMun"), end.t("CEP")
    nome_mun, uf = _mun(cmun)
    uf = end.t("UF") or uf
    if ext:
        municipio = _juntar(ext.t("xCidade"), ext.t("xEstProvReg"), ext.t("cPais"))
        cep = ext.t("cEndPost")
    else:
        municipio = _juntar(nome_mun, uf)
    logr = ", ".join(x for x in (end.t("xLgr"), end.t("nro"), end.t("xCpl")) if x)
    endereco = _juntar(logr, end.t("xBairro"), sep=" - ")
    doc = p.t("CNPJ") or p.t("CPF")
    return {
        "doc": _doc(doc) if doc else p.t("NIF") or p.t("cNaoNIF") and "NIF não informado",
        "im": p.t("IM"),
        "fone": _fone(p.t("fone")),
        "nome": p.t("xNome"),
        "municipio": municipio,
        "ibge_cep": _juntar(cmun, _cep(cep)),
        "endereco": endereco,
        "email": p.t("email"),
    }


# ─── PDF ──────────────────────────────────────────────────────────────────────

CINZA = colors.HexColor("#F0F0F0")
LINHA = colors.black
MOLDURA = 3.5 * mm          # borda da página, como no PDF do portal
PAGE_MARGIN = 5 * mm        # conteúdo um pouco para dentro da moldura
CANHOTO_H = 13 * mm         # espaço reservado no rodapé para o canhoto
W = A4[0] - 2 * PAGE_MARGIN
# 4 colunas iguais, como no PDF do portal
COLS = [W / 4] * 4

S_ROT = ParagraphStyle("rot", fontName="Helvetica-Bold", fontSize=6.2, leading=7.4)
S_VAL = ParagraphStyle("val", fontName="Helvetica", fontSize=7.5, leading=9)
S_TIT = ParagraphStyle("tit", fontName="Helvetica-Bold", fontSize=7, leading=9)
S_ID = ParagraphStyle("id", fontName="Helvetica-Bold", fontSize=7, leading=8.6)
S_TXT = ParagraphStyle("txt", parent=S_VAL, alignment=4)  # justificado
S_DEST = ParagraphStyle("dest", fontName="Helvetica-Bold", fontSize=9.5, leading=11.5)
S_AVISO = ParagraphStyle("aviso", fontName="Helvetica", fontSize=7.5, leading=9,
                         alignment=1)


def _p(txt, estilo=S_VAL):
    txt = escape(txt or "").replace("\r\n", "\n").replace("\n", "<br/>")
    return Paragraph(txt, estilo)


def _campo(rotulo, valor, estilo=S_VAL, estilo_rot=S_ROT):
    """Célula com rótulo em cima e valor embaixo."""
    v = valor if (valor not in (None, "")) else VAZIO
    return [_p(rotulo, estilo_rot), _p(v, estilo)]


def _id(rotulo, valor, estilo=S_VAL):
    """Campo do bloco de identificação (rótulo maior, como no portal)."""
    return _campo(rotulo, valor, estilo, S_ID)


def _bloco(linhas, spans=(), titulo_linhas=1, destaque=(), linha_abaixo=True):
    """Tabela de 4 colunas. A célula (0,0) recebe o fundo cinza do título."""
    t = Table(linhas, colWidths=COLS)
    st = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 1.5 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0.8 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 0.5 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1 * mm),
    ]
    if titulo_linhas:
        st.append(("BACKGROUND", (0, 0), (0, titulo_linhas - 1), CINZA))
        if titulo_linhas > 1:
            st.append(("SPAN", (0, 0), (0, titulo_linhas - 1)))
    for c in destaque:
        st.append(("BACKGROUND", c, c, CINZA))
    for a, b in spans:
        st.append(("SPAN", a, b))
    if linha_abaixo:
        st.append(("LINEBELOW", (0, -1), (-1, -1), 0.6, LINHA))
    t.setStyle(TableStyle(st))
    return t


def _texto_livre(rotulo, texto, estilo_rot, linha=True):
    """Rótulo + texto corrido fora de tabela, para poder quebrar de página."""
    pad = 1.5 * mm
    rot = ParagraphStyle("lr", parent=estilo_rot, leftIndent=pad, spaceBefore=0.5 * mm)
    txt = ParagraphStyle("lt", parent=S_TXT, leftIndent=pad, rightIndent=0.8 * mm,
                         spaceAfter=1 * mm)
    out = [_p(rotulo, rot), _p(texto or VAZIO, txt)]
    if linha:
        out.append(HRFlowable(width="100%", thickness=0.6, color=LINHA,
                              spaceBefore=0, spaceAfter=0))
    return out


def _qr(conteudo: str, tamanho=22 * mm):
    w = QrCodeWidget(conteudo, barLevel="M")
    x0, y0, x1, y1 = w.getBounds()
    d = Drawing(tamanho, tamanho,
                transform=[tamanho / (x1 - x0), 0, 0, tamanho / (y1 - y0), 0, 0])
    d.add(w)
    return d


def _bloco_pessoa(titulo, pes, com_im=True, extra=None):
    linhas = [
        [_p(titulo, S_TIT), _campo("CNPJ / CPF / NIF", pes["doc"]),
         _campo("Indicador Municipal (Inscrição)", pes["im"]) if com_im else "",
         _campo("Telefone", pes["fone"])],
        [_campo("Nome / Nome Empresarial", pes["nome"]), "",
         _campo("Município / Sigla UF", pes["municipio"]),
         _campo("Código IBGE / CEP", pes["ibge_cep"])],
        [_campo("Endereço", pes["endereco"]), "", _campo("E-mail", pes["email"]), ""],
    ]
    spans = [((0, 1), (1, 1)), ((0, 2), (1, 2)), ((2, 2), (3, 2))]
    if extra:
        linhas.append(extra)
        spans += [((0, 3), (1, 3)), ((2, 3), (3, 3))]
    return _bloco(linhas, spans=spans)


def _bloco_ausente(titulo, texto):
    return _bloco([[_p(titulo, S_TIT), _p(texto, S_AVISO), "", ""]],
                  spans=[((1, 0), (3, 0))])


def generate_nfse_pdf(xml_bytes: bytes) -> bytes:
    raiz = ET.fromstring(xml_bytes)
    inf_el = raiz.find(f"{{{NS}}}infNFSe") if raiz.tag == f"{{{NS}}}NFSe" else raiz.find(f".//{{{NS}}}infNFSe")
    if inf_el is None:
        raise ValueError("XML não é uma NFS-e Nacional (infNFSe não encontrado).")
    inf = _No(inf_el)
    dps = inf.no("DPS/infDPS")
    val_nf = inf.no("valores")
    val_dps = dps.no("valores")
    trib = val_dps.no("trib")
    ibs = inf.no("IBSCBS")
    ibs_dps = dps.no("IBSCBS")

    chave = (inf_el.get("Id") or "")[3:]
    emit = inf.no("emit")
    prest = dps.no("prest")
    p_emit = _pessoa(emit)
    # IM/fone/e-mail podem vir só no prest da DPS
    for k, tag in (("im", "IM"), ("fone", "fone"), ("email", "email")):
        if not p_emit[k] and prest.t(tag):
            p_emit[k] = _fone(prest.t(tag)) if k == "fone" else prest.t(tag)
    p_toma = _pessoa(dps.no("toma"))

    # ── Cabeçalho ──
    mun_emi, uf_emi = _mun(inf.t("cLocEmi") or dps.t("cLocEmi"))
    municipio_emi = _juntar(mun_emi or inf.t("xLocEmi"), emit.no("enderNac").t("UF") or uf_emi)

    # ── Serviço ──
    serv = dps.no("serv")
    c_serv = serv.no("cServ")
    loc = serv.no("locPrest")
    if loc.t("cLocPrestacao"):
        n, u = _mun(loc.t("cLocPrestacao"))
        local_prest = _juntar(n or inf.t("xLocPrestacao"), u, "Brasil")
    else:
        local_prest = _juntar(inf.t("xLocPrestacao"), loc.t("cPaisPrestacao"))

    # ── Tributação municipal ──
    trib_mun = trib.no("tribMun")
    n_inc, u_inc = _mun(inf.t("cLocIncid"))
    mun_incid = _juntar(n_inc or inf.t("xLocIncid"), u_inc,
                        trib_mun.t("cPaisResult") or ("Brasil" if u_inc else ""))
    susp = trib_mun.no("exigSusp")
    bm = trib_mun.no("BM")
    beneficio = _juntar(bm.t("nBM"), TP_BM.get(val_nf.t("tpBM"), ""), sep=" - ")
    v_desc_inc = val_dps.t("vDescCondIncond/vDescIncond")
    v_desc_cond = val_dps.t("vDescCondIncond/vDescCond")
    v_ded = val_nf.t("vCalcDR") or val_dps.t("vDedRed/vDR")
    ret_iss = trib_mun.t("tpRetISSQN")
    v_iss = val_nf.t("vISSQN")

    # ── Tributação federal ──
    fed = trib.no("tribFed")
    pc = fed.no("piscofins")
    tp_ret_pc = pc.t("tpRetPisCofins")
    v_pis, v_cofins = _num(pc.t("vPis")), _num(pc.t("vCofins"))
    v_csll = _num(fed.t("vRetCSLL"))
    if tp_ret_pc == "1":
        contrib_ret = (v_csll or 0) + (v_pis or 0) + (v_cofins or 0)
        pis_proprio, cofins_proprio = 0.0, 0.0
    else:
        contrib_ret = v_csll
        pis_proprio, cofins_proprio = v_pis, v_cofins

    # ── Totais ──
    v_serv = val_dps.t("vServPrest/vServ")
    v_tot_ret = _num(val_nf.t("vTotalRet"))
    if v_tot_ret is None:
        v_tot_ret = sum(x or 0 for x in (
            _num(v_iss) if ret_iss in ("2", "3") else 0,
            _num(fed.t("vRetIRRF")), _num(fed.t("vRetCP")), contrib_ret))

    elems = []

    # ══ Faixa de título ══
    logo = Table([[
        Paragraph("<font color='#1E8C4E'>NFS</font><font color='#1B6FB5'>e</font>",
                  ParagraphStyle("logo", fontName="Helvetica-Bold", fontSize=21, leading=22)),
        Paragraph("Nota Fiscal de<br/>Serviço eletrônica",
                  ParagraphStyle("logo2", fontName="Helvetica", fontSize=7, leading=8,
                                 textColor=colors.HexColor("#6B6B6B"))),
    ]], colWidths=[22 * mm, COLS[0] - 25 * mm])
    logo.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    titulo = Paragraph("<b>DANFSe v2.0</b><br/><b>Documento Auxiliar da NFS-e</b>",
                       ParagraphStyle("t", fontName="Helvetica", fontSize=10, leading=12.5,
                                      alignment=1))
    info_amb = Paragraph(
        f"Município: <b>{escape(municipio_emi or VAZIO)}</b><br/>"
        f"<font size='6.5'>Ambiente Gerador: {escape(AMB_GER.get(inf.t('ambGer'), VAZIO))}<br/>"
        f"Tipo de Ambiente: {escape(TP_AMB.get(dps.t('tpAmb'), VAZIO))}</font>",
        ParagraphStyle("amb", fontName="Helvetica", fontSize=8.5, leading=9.5))
    cab = Table([[logo, titulo, info_amb]], colWidths=[COLS[0], COLS[1] + COLS[2] - 10 * mm,
                                                        COLS[3] + 10 * mm])
    cab.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), CINZA),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 1.8 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5 * mm),
        ("LINEBELOW", (0, 0), (-1, -1), 0.6, LINHA),
    ]))
    elems.append(cab)

    if dps.t("tpAmb") == "2":
        elems.append(_bloco_ausente("", "NFS-e EMITIDA EM AMBIENTE DE HOMOLOGAÇÃO - SEM VALOR JURÍDICO"))

    # ══ Chave / números / QR ══
    qr_cel = [_qr(URL_CONSULTA + chave) if chave else "",
              _p("A autenticidade desta NFS-e pode ser verificada pela leitura deste "
                 "código QR ou pela consulta da chave de acesso no portal nacional da NFS-e",
                 ParagraphStyle("qrt", fontName="Helvetica", fontSize=6, leading=7))]
    ident = Table([
        [_id("CHAVE DE ACESSO DA NFS-e", chave, ParagraphStyle(
            "ch", fontName="Helvetica", fontSize=8.5, leading=10)), "", "", qr_cel],
        [_id("NÚMERO DA NFS-e", inf.t("nNFSe"), S_DEST),
         _id("COMPETÊNCIA DA NFS-e", _data(dps.t("dCompet"))),
         _id("DATA E HORA DA EMISSÃO DA NFS-e", _data_hora(inf.t("dhProc"))), ""],
        [_id("NÚMERO DA DPS", dps.t("nDPS")),
         _id("SÉRIE DA DPS", dps.t("serie")),
         _id("DATA E HORA DA EMISSÃO DA DPS", _data_hora(dps.t("dhEmi"))), ""],
    ], colWidths=COLS)
    ident.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (3, 0), (3, -1), "CENTER"),
        ("SPAN", (0, 0), (2, 0)),
        ("SPAN", (3, 0), (3, 2)),
        ("LEFTPADDING", (0, 0), (-1, -1), 1.8 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 1 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 1 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 0.8 * mm),
    ]))
    elems.append(ident)

    elems.append(_bloco([
        [[_p("EMITENTE DA NFS-e", S_TIT), _p(TP_EMIT.get(dps.t("tpEmit"), VAZIO))],
         _campo("SITUAÇÃO DA NFS-e", C_STAT.get(inf.t("cStat"), "NFS-e Gerada")),
         _campo("FINALIDADE", FIN_NFSE.get(ibs_dps.t("finNFSe") or dps.t("finNFSe") or "0",
                                           VAZIO)),
         ""],
    ], linha_abaixo=True))

    # ══ Prestador ══
    reg = prest.no("regTrib")
    elems.append(_bloco_pessoa("PRESTADOR / FORNECEDOR", p_emit, extra=[
        _campo("Simples Nacional na Data de Competência", OP_SIMP_NAC.get(reg.t("opSimpNac"))),
        "",
        _campo("Regime de Apuração Tributária pelo SN", REG_AP_SN.get(reg.t("regApTribSN"))),
        ""]))

    # ══ Tomador ══
    if dps.no("toma"):
        elems.append(_bloco_pessoa("TOMADOR / ADQUIRENTE", p_toma))
    else:
        elems.append(_bloco_ausente("TOMADOR / ADQUIRENTE",
                                    "TOMADOR NÃO IDENTIFICADO NA NFS-e"))

    # ══ Destinatário ══
    dest = ibs_dps.no("dest")
    if dest:
        elems.append(_bloco_pessoa("DESTINATÁRIO DA OPERAÇÃO", _pessoa(dest), com_im=False))
    else:
        elems.append(_bloco_ausente("DESTINATÁRIO DA OPERAÇÃO",
                                    "O DESTINATÁRIO É O PRÓPRIO TOMADOR/ADQUIRENTE"))

    # ══ Intermediário ══
    interm = dps.no("interm")
    if interm:
        elems.append(_bloco_pessoa("INTERMEDIÁRIO DA OPERAÇÃO", _pessoa(interm)))
    else:
        elems.append(_bloco_ausente("INTERMEDIÁRIO DA OPERAÇÃO",
                                    "INTERMEDIÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e"))

    # ══ Serviço prestado ══
    elems.append(_bloco([
        [_p("SERVIÇO PRESTADO", S_TIT),
         _campo("Código de Tributação Nacional / Municipal",
                _juntar(_ctrib(c_serv.t("cTribNac")), c_serv.t("cTribMun"))),
         _campo("Código da NBS", _nbs(c_serv.t("cNBS"))),
         _campo("Local da Prestação / Sigla UF / País", local_prest)],
        [_campo("Descrição da Tributação Nacional", inf.t("xTribNac")), "",
         _campo("Descrição da NBS", inf.t("xNBS")), ""],
    ], spans=[((0, 1), (1, 1)), ((2, 1), (3, 1))], linha_abaixo=False))
    elems += _texto_livre("Descrição do Serviço", c_serv.t("xDescServ"), S_ROT)

    # ══ Tributação municipal ══
    elems.append(_bloco([
        [_p("TRIBUTAÇÃO MUNICIPAL (ISSQN)", S_TIT),
         _campo("Tipo de Tributação do ISSQN", TRIB_ISSQN.get(trib_mun.t("tribISSQN"))),
         _campo("Município / Sigla UF / País de Incidência do ISSQN", mun_incid), ""],
        [_campo("Regime Especial de Tributação do ISSQN", REG_ESP.get(reg.t("regEspTrib"))),
         _campo("Tipo de Imunidade do ISSQN", trib_mun.t("tpImunidade")),
         _campo("Suspensão da Exigibilidade do ISSQN", TP_SUSP.get(susp.t("tpSusp"))),
         _campo("Número Processo Suspensão", susp.t("nProcesso"))],
        [_campo("Benefício Municipal", beneficio),
         _campo("Cálculo do BM", _money(val_nf.t("vCalcBM"))),
         _campo("Total Deduções/Reduções", _money(v_ded)),
         _campo("Desconto Incondicionado", _money(v_desc_inc))],
        [_campo("BC ISSQN", _money(val_nf.t("vBC"))),
         _campo("Alíquota Aplicada", _pct(val_nf.t("pAliqAplic") or trib_mun.t("pAliq"))),
         _campo("Retenção do ISSQN", TP_RET_ISSQN.get(ret_iss)),
         _campo("ISSQN Apurado", _money(v_iss))],
    ], spans=[((2, 0), (3, 0))]))

    # ══ Tributação federal ══
    elems.append(_bloco([
        [_p("TRIBUTAÇÃO FEDERAL (EXCETO CBS)", S_TIT),
         _campo("IRRF", _money(fed.t("vRetIRRF"))),
         _campo("Contribuição Previdenciária - Retida", _money(fed.t("vRetCP"))),
         _campo("Contribuições Sociais - Retidas", _money(contrib_ret))],
        [_campo("PIS - Débito Apuração Própria", _money(pis_proprio)),
         _campo("COFINS - Débito Apuração Própria", _money(cofins_proprio)),
         _campo("Descrição Contrib. Sociais - Retidas", TP_RET_PISCOFINS.get(tp_ret_pc)), ""],
    ], spans=[((2, 1), (3, 1))]))

    # ══ IBS / CBS ══
    v_ibs = _num(ibs.t("totCIBS/gIBS/vIBSTot"))
    v_cbs = _num(ibs.t("totCIBS/gCBS/vCBS"))
    tot_ibscbs = (v_ibs or 0) + (v_cbs or 0) if ibs else None
    if ibs:
        iv = ibs.no("valores")
        g = ibs_dps.no("valores/trib/gIBSCBS")
        exclusoes = sum(x or 0 for x in (
            _num(v_desc_inc), _num(v_iss), v_pis, v_cofins, _num(iv.t("vCalcReeRepRes"))))
        reducoes = [iv.t("uf/pRedAliqUF"), iv.t("mun/pRedAliqMun"), iv.t("fed/pRedAliqCBS")]
        red_txt = (" / ".join(_pct(r or 0) for r in reducoes)
                   if any((_num(r) or 0) > 0 for r in reducoes) else "")
        n_ii, u_ii = _mun(ibs.t("cLocalidadeIncid"))
        x_ii = ibs.t("xLocalidadeIncid") or n_ii
        if u_ii and not x_ii.endswith(u_ii):
            x_ii = f"{x_ii} / {u_ii}"
        elems.append(_bloco([
            [_p("TRIBUTAÇÃO IBS / CBS", S_TIT),
             _campo("CST / cClassTrib", _juntar(g.t("CST"), g.t("cClassTrib"))),
             _campo("Indicador de Operação / Código IBGE Incidência / Município Incidência",
                    _juntar(ibs_dps.t("cIndOp"), ibs.t("cLocalidadeIncid"), x_ii)), ""],
            [_campo("Exclusões e Reduções da Base de Cálculo", _money(exclusoes)),
             _campo("Base de Cálculo Após Exclusões e Reduções", _money(iv.t("vBC"))),
             _campo("Red. Alíquota IBS UF / IBS Mun / CBS", red_txt),
             _campo("Alíquota - IBS UF / IBS Mun",
                    _juntar(_pct(iv.t("uf/pIBSUF")), _pct(iv.t("mun/pIBSMun"))))],
            [_campo("Alíq. Efetiva Municipal - IBS", _pct(iv.t("mun/pAliqEfetMun"))),
             _campo("Valor Apurado Municipal - IBS",
                    _money(ibs.t("totCIBS/gIBS/gIBSMunTot/vIBSMun"))),
             _campo("Alíq. Efetiva Estadual - IBS", _pct(iv.t("uf/pAliqEfetUF"))),
             _campo("Valor Apurado Estadual - IBS",
                    _money(ibs.t("totCIBS/gIBS/gIBSUFTot/vIBSUF")))],
            [_campo("Valor Total Apurado - IBS", _money(v_ibs)),
             _campo("Alíquota - CBS", _pct(iv.t("fed/pCBS"))),
             _campo("Alíquota Efetiva - CBS", _pct(iv.t("fed/pAliqEfetCBS"))),
             _campo("Valor Total Apurado - CBS", _money(v_cbs))],
        ], spans=[((2, 0), (3, 0))]))

    # ══ Valor total ══
    elems.append(_bloco([
        [_p("VALOR TOTAL DA NFS-e", S_TIT),
         _campo("Valor da Operação / Serviço", _money(v_serv)),
         _campo("Desconto Incondicionado", _money(v_desc_inc)),
         _campo("Desconto Condicionado", _money(v_desc_cond))],
        [_campo("Total das Retenções (ISSQN / Federais)", _money(v_tot_ret)),
         _campo("Valor Líquido da NFS-e", _money(val_nf.t("vLiq")), S_DEST),
         _campo("Total do IBS/CBS", _money(tot_ibscbs) if tot_ibscbs else VAZIO),
         _campo("VALOR LÍQUIDO DA NFS-e + IBS/CBS",
                _money(ibs.t("totCIBS/vTotNF")) if ibs else VAZIO, S_DEST)],
    ], destaque=[(3, 1)]))

    # ══ Informações complementares ══
    info = []
    sub = dps.no("subst")
    if sub:
        info.append(f"NFS-e substitui a de chave {sub.t('chSubstda')}"
                    + (f" - Motivo: {sub.t('xMotivo')}" if sub.t("xMotivo") else ""))
    for txt in (dps.t("serv/infoCompl/xInfComp"), inf.t("xOutInf")):
        if txt:
            info.append(txt)
    if c_serv.t("cIntContrib"):
        info.append(f"Código interno do contribuinte: {c_serv.t('cIntContrib')}")
    pedidos = [e.text.strip() for e in serv.el.iter(f"{{{NS}}}xItemPed")
               if e.text] if serv else []
    if dps.t("serv/infoCompl/xPed") or pedidos:
        info.append(_juntar(f"Pedido: {dps.t('serv/infoCompl/xPed')}"
                            if dps.t("serv/infoCompl/xPed") else "",
                            f"Itens: {', '.join(pedidos)}" if pedidos else "", sep=" - "))
    if serv.no("obra"):
        info.append("Obra: " + _juntar(serv.t("obra/cObra"), serv.t("obra/inscImobFisc")))
    tt = trib.no("totTrib")
    if tt.t("vTotTrib/vTotTribFed") or tt.t("vTotTrib/vTotTribMun"):
        info.append("Totais Aproximados dos Tributos cfe. Lei nº 12.741/2012: "
                    f"Federais: {_money(tt.t('vTotTrib/vTotTribFed'))}; "
                    f"Estaduais: {_money(tt.t('vTotTrib/vTotTribEst'))}; "
                    f"Municipais: {_money(tt.t('vTotTrib/vTotTribMun'))}")
    elif tt.t("pTotTrib/pTotTribFed"):
        info.append("Totais Aproximados dos Tributos cfe. Lei nº 12.741/2012: "
                    f"Federais: {_pct(tt.t('pTotTrib/pTotTribFed'))}; "
                    f"Estaduais: {_pct(tt.t('pTotTrib/pTotTribEst'))}; "
                    f"Municipais: {_pct(tt.t('pTotTrib/pTotTribMun'))}")
    elif tt.t("pTotTribSN"):
        info.append("Totais Aproximados dos Tributos cfe. Lei nº 12.741/2012 "
                    f"(Simples Nacional): {_pct(tt.t('pTotTribSN'))}")

    elems += _texto_livre("INFORMAÇÕES COMPLEMENTARES", "\n".join(info), S_TIT,
                          linha=False)

    # ══ Canhoto ══ (preso no rodapé da 1ª página, como no portal)
    canhoto = Table([[
        _campo("DATA CIENTIFICAÇÃO:", " "),
        _campo("IDENTIFICAÇÃO E ASSINATURA", " "),
        _campo("Nº NFS-e / CHAVE NFS-e", _juntar(inf.t("nNFSe"), chave)), "",
    ]], colWidths=COLS, rowHeights=[CANHOTO_H - 2 * mm])
    canhoto.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("SPAN", (2, 0), (3, 0)),
        ("BOX", (0, 0), (0, 0), 0.6, LINHA),
        ("BOX", (1, 0), (1, 0), 0.6, LINHA),
        ("BOX", (2, 0), (3, 0), 0.6, LINHA),
        ("LEFTPADDING", (0, 0), (-1, -1), 1.5 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 0.8 * mm),
    ]))

    def _moldura(c, doc):
        c.saveState()
        c.setLineWidth(0.8)
        c.rect(MOLDURA, MOLDURA, A4[0] - 2 * MOLDURA, A4[1] - 2 * MOLDURA)
        c.restoreState()

    def _moldura_canhoto(c, doc):
        _moldura(c, doc)
        if doc.page == 1:
            canhoto.wrapOn(c, W, CANHOTO_H)
            canhoto.drawOn(c, PAGE_MARGIN, PAGE_MARGIN)

    def _montar(com_canhoto):
        buf = BytesIO()
        doc = BaseDocTemplate(buf, pagesize=A4, title=f"DANFSe {inf.t('nNFSe')}",
                              author=p_emit["nome"] or "")

        def _frame(rodape):
            # sem padding interno: as tabelas ocupam exatamente a largura W
            return Frame(PAGE_MARGIN, PAGE_MARGIN + rodape, W,
                         A4[1] - 2 * PAGE_MARGIN - rodape, leftPadding=0, rightPadding=0,
                         topPadding=0, bottomPadding=0)

        primeira = PageTemplate("primeira", [_frame(CANHOTO_H if com_canhoto else 0)],
                                onPage=_moldura_canhoto if com_canhoto else _moldura,
                                autoNextPageTemplate="demais")
        demais = PageTemplate("demais", [_frame(0)], onPage=_moldura)
        doc.addPageTemplates([primeira, demais])
        doc.build(list(elems))
        return buf.getvalue(), doc.page

    # Como no modelo do portal: o canhoto só sai se couber sem abrir outra página.
    pdf, paginas = _montar(True)
    if paginas > 1:
        pdf_sem, paginas_sem = _montar(False)
        if paginas_sem < paginas:
            pdf = pdf_sem
    return pdf
