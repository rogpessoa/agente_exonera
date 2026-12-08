"""Desligamentos de estagiários a partir da planilha do núcleo de estágio.

Fonte oficial (confirmada pelo núcleo): aba DESLIGADOS, coluna DESLIGAMENTO.
- O núcleo lança a linha antes da data; o desligamento só vale quando a data chega.
- As linhas não estão em ordem; a identidade é matrícula + data de desligamento.
- Estar também na aba de ativos é normal (eles não removem de lá) e não muda nada.
- Desligamentos anteriores à data de corte são histórico e não geram evento.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .texto import normalizar_matricula, normalizar_nome, sem_acentos

log = logging.getLogger(__name__)

EPOCA_PLANILHA = date(1899, 12, 30)  # dia 0 das datas seriais do Sheets/Excel


@dataclass
class DesligamentoEstagio:
    matricula: str
    nome: str
    secretaria: str
    setor: str
    curso: str
    data_desligamento: date
    linha: int

    @property
    def chave(self) -> str:
        return f"EST|{self.matricula}|{self.data_desligamento.isoformat()}"

    @property
    def nome_norm(self) -> str:
        return normalizar_nome(self.nome)


def _cabecalho(celula) -> str:
    return " ".join(sem_acentos(str(celula or "")).upper().split())


def _para_data(valor) -> date | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    if isinstance(valor, (int, float)):
        if 1 < valor < 80_000:  # serial do Sheets/Excel (até ~2119)
            return EPOCA_PLANILHA + timedelta(days=int(valor))
        return None
    texto = str(valor).strip()
    for formato in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto[:10], formato).date()
        except ValueError:
            pass
    return None


def _indice(cabecalho: list[str], *opcoes: str, comeca: bool = False) -> int | None:
    for opcao in opcoes:
        for i, nome in enumerate(cabecalho):
            if nome == opcao or (comeca and nome.startswith(opcao)):
                return i
    return None


def interpretar_linhas(linhas: list[list]) -> list[DesligamentoEstagio]:
    """Converte as linhas brutas da aba DESLIGADOS em desligamentos."""
    inicio = None
    for i, linha in enumerate(linhas[:10]):
        cab = [_cabecalho(c) for c in linha]
        if "DESLIGAMENTO" in cab and any(c.startswith("MATRICULA") for c in cab):
            inicio = i
            break
    if inicio is None:
        raise ValueError("Cabeçalho com DESLIGAMENTO e MATRÍCULA não encontrado na aba de desligados")

    cab = [_cabecalho(c) for c in linhas[inicio]]
    i_deslig = cab.index("DESLIGAMENTO")
    i_matric = _indice(cab, "MATRICULA", comeca=True)
    i_nome = _indice(cab, "NOME DO ESTAGIARIO(A)", "NOME", comeca=True)
    i_secret = _indice(cab, "COTA DA SECRETARIA:", "COTA DA SECRETARIA", "SECRETARIA", comeca=True)
    i_setor = _indice(cab, "SECRETARIA - SETOR", comeca=True)
    i_curso = _indice(cab, "CURSO")

    def campo(linha, i):
        if i is None or i >= len(linha) or linha[i] is None:
            return ""
        return str(linha[i]).strip()

    resultado = []
    for n, linha in enumerate(linhas[inicio + 1:], start=inicio + 2):
        if not linha or not any(c not in (None, "") for c in linha):
            continue
        data_d = _para_data(linha[i_deslig]) if i_deslig < len(linha) else None
        matricula = normalizar_matricula(linha[i_matric]) if i_matric is not None and i_matric < len(linha) else ""
        if not data_d or not matricula:
            log.warning("Linha %d da aba de desligados sem data ou matrícula válida; ignorada.", n)
            continue
        resultado.append(DesligamentoEstagio(
            matricula=matricula,
            nome=campo(linha, i_nome),
            secretaria=campo(linha, i_secret),
            setor=campo(linha, i_setor),
            curso=campo(linha, i_curso),
            data_desligamento=data_d,
            linha=n,
        ))
    return resultado


def filtrar_a_partir_do_corte(desligamentos: list[DesligamentoEstagio], data_corte: date) -> list[DesligamentoEstagio]:
    """Remove o histórico (desligamentos anteriores à data de corte)."""
    return [d for d in desligamentos if d.data_desligamento >= data_corte]


def ler_planilha_google(servico, planilha_id: str, aba: str) -> list[list]:
    resp = servico.spreadsheets().values().get(
        spreadsheetId=planilha_id,
        range=f"'{aba}'",
        valueRenderOption="UNFORMATTED_VALUE",
        dateTimeRenderOption="SERIAL_NUMBER",
    ).execute()
    return resp.get("values", [])


def ler_planilha_do_drive(credenciais: str, impersonar: str, arquivo_id: str, aba: str) -> list[list]:
    """Lê a aba de uma planilha do Drive, seja planilha Google ou .xlsx guardado no Drive.

    A planilha do núcleo de estágio é um .xlsx no Drive: a API do Sheets não lê
    esse formato, então nesse caso o arquivo é baixado e lido localmente.
    """
    from . import google_api

    drive = google_api.servico_drive(credenciais, impersonar)
    if google_api.tipo_do_arquivo(drive, arquivo_id) == google_api.MIME_PLANILHA_GOOGLE:
        return ler_planilha_google(google_api.servico_sheets(credenciais, impersonar), arquivo_id, aba)
    return ler_xlsx(google_api.baixar_arquivo(drive, arquivo_id), aba)


def ler_xlsx(origem, aba: str) -> list[list]:
    """`origem` é o caminho de um .xlsx ou o conteúdo dele em bytes."""
    import io
    import warnings

    import openpyxl

    if isinstance(origem, (bytes, bytearray)):
        origem = io.BytesIO(origem)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # células com datas inválidas geram avisos
        wb = openpyxl.load_workbook(origem, read_only=True, data_only=True)
        try:
            return [list(r) for r in wb[aba].iter_rows(values_only=True)]
        finally:
            wb.close()
