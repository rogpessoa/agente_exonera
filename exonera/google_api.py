"""Acesso às APIs do Google com a conta de serviço.

- Sheets/Drive (planilhas): a conta de serviço só enxerga o que foi
  compartilhado com o e-mail dela (ou o que o usuário de `impersonar` enxerga).
- Admin SDK (contas do Workspace): a conta de serviço recebe uma função de
  admin no console ("Admin de gerenciamento de usuários") e age em nome
  próprio, sem impersonar ninguém. Essa função não alcança contas de admins.
"""

from __future__ import annotations

import logging

ESCOPOS_PLANILHAS = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]
ESCOPOS_DIRETORIO = ["https://www.googleapis.com/auth/admin.directory.user"]
ESCOPOS_TRANSFERENCIA = ["https://www.googleapis.com/auth/admin.datatransfer"]
# Delegação em todo o domínio (autorizar estes escopos no Admin console para o ID do cliente da conta de serviço):
ESCOPO_GMAIL_LEITURA = "https://www.googleapis.com/auth/gmail.readonly"
ESCOPOS_GMAIL_ARQUIVO = ["https://www.googleapis.com/auth/gmail.insert", "https://www.googleapis.com/auth/gmail.labels"]
ESCOPO_DRIVE = "https://www.googleapis.com/auth/drive"
ESCOPOS_DELEGACAO = [ESCOPO_GMAIL_LEITURA, *ESCOPOS_GMAIL_ARQUIVO, ESCOPO_DRIVE]
MIME_PLANILHA_GOOGLE = "application/vnd.google-apps.spreadsheet"


def _credenciais(arquivo_credenciais: str, escopos: list[str], impersonar: str = ""):
    from google.oauth2 import service_account

    cred = service_account.Credentials.from_service_account_file(arquivo_credenciais, scopes=escopos)
    return cred.with_subject(impersonar) if impersonar else cred


def _servico(nome: str, versao: str, cred):
    from googleapiclient.discovery import build

    return build(nome, versao, credentials=cred, cache_discovery=False)


def servico_sheets(arquivo_credenciais: str, impersonar: str = ""):
    return _servico("sheets", "v4", _credenciais(arquivo_credenciais, ESCOPOS_PLANILHAS, impersonar))


def servico_drive(arquivo_credenciais: str, impersonar: str = ""):
    return _servico("drive", "v3", _credenciais(arquivo_credenciais, ESCOPOS_PLANILHAS, impersonar))


def servico_diretorio(arquivo_credenciais: str):
    return _servico("admin", "directory_v1", _credenciais(arquivo_credenciais, ESCOPOS_DIRETORIO))


def servico_transferencia(arquivo_credenciais: str):
    return _servico("admin", "datatransfer_v1", _credenciais(arquivo_credenciais, ESCOPOS_TRANSFERENCIA))


def servico_como_usuario(arquivo_credenciais: str, usuario: str, nome: str, versao: str, escopos: list[str]):
    """Serviço agindo como `usuario` (delegação em todo o domínio)."""
    return _servico(nome, versao, _credenciais(arquivo_credenciais, escopos, usuario))


def tipo_do_arquivo(drive, arquivo_id: str) -> str:
    meta = drive.files().get(fileId=arquivo_id, fields="mimeType", supportsAllDrives=True).execute()
    return meta["mimeType"]


def baixar_arquivo(drive, arquivo_id: str) -> bytes:
    """Baixa um arquivo comum do Drive (ex.: .xlsx enviado ao Drive)."""
    import io

    from googleapiclient.http import MediaIoBaseDownload

    buffer = io.BytesIO()
    pedido = drive.files().get_media(fileId=arquivo_id, supportsAllDrives=True)
    download = MediaIoBaseDownload(buffer, pedido)
    concluido = False
    while not concluido:
        _, concluido = download.next_chunk()
    return buffer.getvalue()


ESPERAS_CONFLITO = (3, 6, 12, 24, 40)   # segundos entre as tentativas


def executar(requisicao, esperas=ESPERAS_CONFLITO):
    """Executa uma chamada do Admin SDK repetindo quando o Google pede ("Conflicting requests").

    O 409 aparece quando a conta acabou de ser criada ou alterada e o Google ainda está
    propagando a mudança; a biblioteca só repete sozinha erros 5xx e 429.
    """
    import time

    from googleapiclient.errors import HttpError

    for espera in (*esperas, None):
        try:
            return requisicao.execute()
        except HttpError as exc:
            status = getattr(exc.resp, "status", None)
            if espera is None or status not in (409, 412, 429, 500, 502, 503, 504):
                raise
            logging.getLogger(__name__).warning("Google respondeu %s; tentando de novo em %ss", status, espera)
            time.sleep(espera)
