"""Leitura do Diário Oficial do Município (dom.pmvc.ba.gov.br).

A página inicial lista as edições recentes. Cada edição é um
<div class="box-diario" id="diario-AAAAMMDD"> com o título "Edição 4.366 | Ano 19"
e, agrupados por caderno (Decreto, Portaria, Dispensa...), os atos publicados,
cada um com link /diarios/previsualizar/<codigo>/<pagina>. O PDF completo da
edição fica em /diarios/baixar/<codigo>.

Em vez de mandar o PDF inteiro para a IA, lemos só as páginas dos decretos e
portarias (mais a página seguinte, porque um ato pode continuar nela).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date

import requests
import urllib3
from bs4 import BeautifulSoup

try:
    import pymupdf
except ImportError:  # versões antigas do PyMuPDF
    import fitz as pymupdf

from .texto import sem_acentos

log = logging.getLogger(__name__)

RE_LINK_ATO = re.compile(r"/diarios/previsualizar/([^/?#]+)/(\d+)")
RE_LINK_EDICAO = re.compile(r"/diarios/(?:previsualizar|baixar)/([^/?#]+)/?$")
RE_ATO_PESSOAL = re.compile(r"^\s*(DECRETO|PORTARIA)\b")


@dataclass
class Ato:
    caderno: str
    titulo: str
    pagina: int
    url: str

    @property
    def eh_de_pessoal(self) -> bool:
        """Decretos e portarias, onde saem exonerações, nomeações e rescisões."""
        caderno = sem_acentos(self.caderno).upper()
        titulo = sem_acentos(self.titulo).upper()
        return caderno.startswith(("DECRETO", "PORTARIA")) or bool(RE_ATO_PESSOAL.match(titulo))


@dataclass
class Edicao:
    codigo: str
    numero: str
    data: date | None
    atos: list[Ato] = field(default_factory=list)

    def url_pdf(self, base: str) -> str:
        return f"{base}/diarios/baixar/{self.codigo}"

    def url_visualizar(self, base: str) -> str:
        return f"{base}/diarios/previsualizar/{self.codigo}"

    @property
    def atos_de_pessoal(self) -> list[Ato]:
        return [a for a in self.atos if a.eh_de_pessoal]


def listar_edicoes(html: str) -> list[Edicao]:
    """Lê a página inicial e devolve as edições listadas, na ordem da página."""
    soup = BeautifulSoup(html, "html.parser")
    edicoes = []
    for box in soup.find_all("div", class_="box-diario"):
        data_edicao = None
        m = re.match(r"diario-(\d{4})(\d{2})(\d{2})", box.get("id", ""))
        if m:
            data_edicao = date(int(m[1]), int(m[2]), int(m[3]))

        h1 = box.find("h1")
        numero = ""
        if h1:
            m_num = re.search(r"Edi\S*\s+([\d.]+(?:\s*-\s*\w+)?)", h1.get_text(" ", strip=True))
            numero = m_num.group(1) if m_num else h1.get_text(" ", strip=True)

        atos, codigo = [], ""
        for link_caderno in box.find_all("a", class_="caderno-link"):
            caderno = link_caderno.get_text(" ", strip=True)
            lista = box.find(id=link_caderno.get("data-toggle", ""))
            if not lista:
                continue
            for a in lista.find_all("a", href=True):
                m_ato = RE_LINK_ATO.search(a["href"])
                if not m_ato:
                    continue
                codigo = codigo or m_ato.group(1)
                titulo = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                atos.append(Ato(caderno, titulo, int(m_ato.group(2)), a["href"]))

        if not codigo:  # edição sem atos listados: tenta o link da edição inteira
            for a in box.find_all("a", href=True):
                m_ed = RE_LINK_EDICAO.search(a["href"])
                if m_ed:
                    codigo = m_ed.group(1)
                    break
        if not codigo:
            log.warning("Edição %s sem código identificável; ignorada.", numero or box.get("id"))
            continue
        edicoes.append(Edicao(codigo=codigo, numero=numero, data=data_edicao, atos=atos))
    return edicoes


class ClienteDOM:
    def __init__(self, base_url: str, verificar_ssl: bool = False, timeout: int = 60):
        self.base_url = base_url.rstrip("/")
        self.sessao = requests.Session()
        self.sessao.verify = verificar_ssl
        self.timeout = timeout
        if not verificar_ssl:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def pagina_inicial(self) -> str:
        r = self.sessao.get(self.base_url, timeout=self.timeout)
        r.raise_for_status()
        return r.text

    def baixar_pdf(self, edicao: Edicao) -> bytes:
        r = self.sessao.get(edicao.url_pdf(self.base_url), timeout=self.timeout * 3)
        r.raise_for_status()
        if not r.content.startswith(b"%PDF"):
            raise ValueError(f"Edição {edicao.numero}: o download não retornou um PDF")
        return r.content


def paginas_para_ler(edicao: Edicao, total_paginas: int) -> list[int]:
    """Páginas (1-based) dos atos de pessoal + a seguinte de cada uma.

    Se a edição não lista atos por caderno (estrutura do site mudou),
    devolve todas as páginas para não perder nada.
    """
    if not edicao.atos:
        return list(range(1, total_paginas + 1))
    paginas = set()
    for ato in edicao.atos_de_pessoal:
        for p in (ato.pagina, ato.pagina + 1):
            if 1 <= p <= total_paginas:
                paginas.add(p)
    return sorted(paginas)


def extrair_texto(pdf: bytes, paginas: list[int]) -> dict[int, str]:
    """Texto de cada página pedida, indexado pelo número da página (1-based)."""
    textos = {}
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        for p in paginas:
            if 1 <= p <= doc.page_count:
                textos[p] = doc[p - 1].get_text()
    return textos


def total_de_paginas(pdf: bytes) -> int:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return doc.page_count
