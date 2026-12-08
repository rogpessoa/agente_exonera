"""Arquivamento antes da exclusão (D+30): e-mail para a conta de arquivo, Drive para o
drive compartilhado do ano, e exclusão da conta.

Permissões:
- Admin SDK (conta de serviço com função de admin): ler/reativar/suspender/excluir
  contas e iniciar transferências de dados do Drive.
- Delegação em todo o domínio: ler o Gmail da pessoa, gravar na conta de arquivo
  e mover a pasta no Drive da conta de arquivo.
"""

from __future__ import annotations

import base64
import io
import logging
import uuid

from .. import google_api as g

log = logging.getLogger(__name__)

PASTA = "application/vnd.google-apps.folder"
TENTATIVAS = 5


def _aspas(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("'", "\\'")


class ArquivoGoogle:
    def __init__(self, diretorio, transferencia, credenciais: str, conta_arquivo: str, prefixo_drive: str,
                 fabrica=None):
        self.dir = diretorio
        self.transf = transferencia
        self.credenciais = credenciais
        self.conta_arquivo = conta_arquivo.lower()
        self.prefixo_drive = prefixo_drive
        self._fabrica = fabrica or g.servico_como_usuario
        self._gmail_arquivo = None
        self._drive_arquivo = None
        self._marcadores: dict[str, str] | None = None
        self._app_drive_id = None

    # ---- contas -------------------------------------------------------
    def usuario(self, email: str) -> dict | None:
        try:
            return self.dir.users().get(userKey=email, fields="id,primaryEmail,suspended,isAdmin").execute()
        except Exception as exc:
            if getattr(getattr(exc, "resp", None), "status", None) == 404:
                return None
            raise

    def definir_suspensa(self, email: str, suspensa: bool):
        g.executar(self.dir.users().update(userKey=email, body={"suspended": suspensa}))

    def excluir(self, email: str):
        g.executar(self.dir.users().delete(userKey=email))

    # ---- Gmail --------------------------------------------------------
    def gmail_da_pessoa(self, email: str):
        return self._fabrica(self.credenciais, email, "gmail", "v1", [g.ESCOPO_GMAIL_LEITURA])

    def _gmail_do_arquivo(self):
        if self._gmail_arquivo is None:
            self._gmail_arquivo = self._fabrica(self.credenciais, self.conta_arquivo, "gmail", "v1",
                                                g.ESCOPOS_GMAIL_ARQUIVO)
        return self._gmail_arquivo

    def marcador(self, caminho: str) -> str:
        """ID do marcador 'A/B/C' na conta de arquivo, criando os níveis que faltam."""
        gm = self._gmail_do_arquivo()
        if self._marcadores is None:
            resp = gm.users().labels().list(userId="me").execute(num_retries=TENTATIVAS)
            self._marcadores = {m["name"]: m["id"] for m in resp.get("labels", [])}
        partes = caminho.split("/")
        for i in range(1, len(partes) + 1):
            nome = "/".join(partes[:i])
            if nome not in self._marcadores:
                criado = gm.users().labels().create(userId="me", body={
                    "name": nome, "labelListVisibility": "labelShow", "messageListVisibility": "show",
                }).execute(num_retries=TENTATIVAS)
                self._marcadores[nome] = criado["id"]
        return self._marcadores[caminho]

    @staticmethod
    def ids_das_mensagens(gmail_pessoa) -> list[str]:
        ids, token = [], None
        while True:
            resp = gmail_pessoa.users().messages().list(
                userId="me", maxResults=500, pageToken=token, includeSpamTrash=False,
            ).execute(num_retries=TENTATIVAS)
            ids += [m["id"] for m in resp.get("messages", [])]
            token = resp.get("nextPageToken")
            if not token:
                return ids

    def copiar_mensagem(self, gmail_pessoa, msg_id: str, marcador_id: str):
        from googleapiclient.http import MediaIoBaseUpload

        bruto = gmail_pessoa.users().messages().get(userId="me", id=msg_id, format="raw").execute(
            num_retries=TENTATIVAS)["raw"]
        dados = base64.urlsafe_b64decode(bruto + "=" * (-len(bruto) % 4))
        midia = MediaIoBaseUpload(io.BytesIO(dados), mimetype="message/rfc822", resumable=True)
        self._gmail_do_arquivo().users().messages().import_(
            userId="me", body={"labelIds": [marcador_id]}, media_body=midia,
            internalDateSource="dateHeader", neverMarkSpam=True, processForCalendar=False,
        ).execute(num_retries=TENTATIVAS)

    # ---- Drive --------------------------------------------------------
    def _app_drive(self) -> str:
        if self._app_drive_id is None:
            cliente = self.dir.users().get(userKey=self.conta_arquivo, fields="customerId").execute()["customerId"]
            apps = self.transf.applications().list(customerId=cliente).execute().get("applications", [])
            drive = [a for a in apps if "drive" in a.get("name", "").lower()]
            if not drive:
                raise RuntimeError("aplicativo Drive não encontrado na API de transferência")
            self._app_drive_id = drive[0]["id"]
        return self._app_drive_id

    def iniciar_transferencia_drive(self, origem: str) -> str:
        de = self.usuario(origem)
        para = self.usuario(self.conta_arquivo)
        if not de or not para:
            raise RuntimeError("conta de origem ou de arquivo não encontrada para transferir o Drive")
        corpo = {
            "oldOwnerUserId": de["id"], "newOwnerUserId": para["id"],
            "applicationDataTransfers": [{
                "applicationId": self._app_drive(),
                "applicationTransferParams": [{"key": "PRIVACY_LEVEL", "value": ["PRIVATE", "SHARED"]}],
            }],
        }
        return self.transf.transfers().insert(body=corpo).execute(num_retries=TENTATIVAS)["id"]

    def situacao_transferencia(self, transferencia_id: str) -> str:
        """'completed', 'inProgress', 'failed' ou 'new'."""
        return self.transf.transfers().get(dataTransferId=transferencia_id).execute()["overallTransferStatusCode"]

    def _drive_do_arquivo(self):
        if self._drive_arquivo is None:
            self._drive_arquivo = self._fabrica(self.credenciais, self.conta_arquivo, "drive", "v3", [g.ESCOPO_DRIVE])
        return self._drive_arquivo

    def drive_compartilhado(self, ano: int) -> str:
        nome = f"{self.prefixo_drive} {ano}"
        drv = self._drive_do_arquivo()
        achados = drv.drives().list(q=f"name = '{_aspas(nome)}'", pageSize=10).execute().get("drives", [])
        if achados:
            return achados[0]["id"]
        return drv.drives().create(requestId=str(uuid.uuid4()), body={"name": nome}).execute()["id"]

    def arquivos_no_drive(self, email: str) -> int:
        """Quantos arquivos a pessoa tem no próprio Drive (precisa da conta ativa)."""
        drv = self._fabrica(self.credenciais, email, "drive", "v3", [g.ESCOPO_DRIVE])
        total, token = 0, None
        while True:
            resp = drv.files().list(q="'me' in owners and trashed = false", pageSize=1000, pageToken=token,
                                    fields="nextPageToken,files(id)").execute(num_retries=TENTATIVAS)
            total += len(resp.get("files", []))
            token = resp.get("nextPageToken")
            if not token:
                return total

    def _pasta_transferida(self, origem: str) -> dict | None:
        """A transferência cria, no Meu Drive da conta de arquivo, uma pasta com o e-mail de origem."""
        drv = self._drive_do_arquivo()
        for criterio in (f"name = '{_aspas(origem)}'", f"name contains '{_aspas(origem)}'"):
            q = f"{criterio} and mimeType = '{PASTA}' and 'root' in parents and trashed = false"
            pastas = drv.files().list(q=q, fields="files(id,name,parents)", pageSize=5).execute(
                num_retries=TENTATIVAS).get("files", [])
            if pastas:
                return pastas[0]
        return None

    def guardar_pasta_transferida(self, origem: str, novo_nome: str, ano: int) -> str | None:
        """Renomeia a pasta criada pela transferência e move para o drive compartilhado do ano.

        Devolve uma descrição do resultado, ou None se a pasta ainda não apareceu (o Google
        pode levar alguns minutos para mostrá-la depois que a transferência termina).
        """
        pasta = self._pasta_transferida(origem)
        if pasta is None:
            return None
        drv = self._drive_do_arquivo()
        drv.files().update(fileId=pasta["id"], body={"name": novo_nome}, fields="id").execute()
        destino = f"{self.prefixo_drive} {ano}"
        try:
            drive_id = self.drive_compartilhado(ano)
            drv.files().update(
                fileId=pasta["id"], addParents=drive_id, removeParents=",".join(pasta.get("parents", [])),
                supportsAllDrives=True, fields="id",
            ).execute(num_retries=TENTATIVAS)
            return f"pasta \"{novo_nome}\" no drive compartilhado \"{destino}\""
        except Exception as exc:  # os arquivos já são da conta de arquivo: nada se perde
            log.warning("Drive: falha ao mover %s para %s", novo_nome, destino, exc_info=True)
            return f"pasta \"{novo_nome}\" no Meu Drive de {self.conta_arquivo} (não foi possível mover: {str(exc)[:120]})"
