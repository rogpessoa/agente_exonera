"""Contas do Google Workspace (Admin SDK Directory)."""

from __future__ import annotations

import logging
import secrets

from ..correspondencia import Conta, detectar_sufixos
from ..google_api import executar
from ..texto import normalizar_nome

log = logging.getLogger(__name__)

CAMPOS = ("nextPageToken,users(id,primaryEmail,name/fullName,suspended,isAdmin,isDelegatedAdmin,externalIds,"
          "orgUnitPath,customerId)")


def _matricula(usuario: dict) -> str:
    """Matrícula guardada no campo 'ID do funcionário' (externalIds tipo organization)."""
    for ext in usuario.get("externalIds") or []:
        if ext.get("type") == "organization" and ext.get("value"):
            return str(ext["value"])
    return ""


class GoogleContas:
    def __init__(self, diretorio, dominio: str, protegidas: set[str] | None = None):
        # A conta de serviço age com função de admin própria (sem impersonar): nesse caso o
        # Google não aceita customer="my_customer" e o domínio precisa ser informado.
        self.dominio = dominio
        self.dir = diretorio
        self.protegidas = {e.strip().lower() for e in (protegidas or set()) if e.strip()}
        self._contas: list[Conta] | None = None

    def contas(self) -> list[Conta]:
        """Todas as contas do domínio, carregadas uma vez por execução."""
        if self._contas is None:
            contas, token = [], None
            while True:
                resp = self.dir.users().list(
                    domain=self.dominio, maxResults=500, projection="full",
                    pageToken=token, fields=CAMPOS,
                ).execute()
                for u in resp.get("users", []):
                    contas.append(Conta(
                        id=u["primaryEmail"].lower(),
                        nomes=[(u.get("name") or {}).get("fullName", "")],
                        email=u["primaryEmail"].lower(),
                        matricula=_matricula(u),
                        extra={"suspensa": bool(u.get("suspended")),
                               "admin": bool(u.get("isAdmin") or u.get("isDelegatedAdmin")),
                               "ou": u.get("orgUnitPath", "")},
                    ))
                token = resp.get("nextPageToken")
                if not token:
                    break
            # Alguns cadastros têm a sigla da secretaria no fim do nome ("Fulano de Tal SETP").
            sufixos = detectar_sufixos([normalizar_nome(n) for c in contas for n in c.nomes])
            for c in contas:
                c.sufixos = sufixos
            log.info("Google: %d contas carregadas; siglas ignoradas no fim dos nomes: %s",
                     len(contas), ", ".join(sorted(sufixos)) or "nenhuma")
            self._contas = contas
        return self._contas

    def motivo_para_nao_mexer(self, conta: Conta) -> str:
        if conta.email in self.protegidas:
            return "conta protegida (lista CONTAS_PROTEGIDAS)"
        if conta.extra.get("admin"):
            return "conta de administrador: desativar manualmente"
        if conta.extra.get("suspensa"):
            return "já estava suspensa"
        return ""

    def suspender(self, conta: Conta):
        """Troca a senha por uma aleatória, suspende e encerra as sessões abertas.

        A senha aleatória garante que, se a conta for reativada por alguns minutos
        (ex.: para copiar o e-mail antes da exclusão), a pessoa não consegue entrar.
        """
        executar(self.dir.users().update(
            userKey=conta.email,
            body={"suspended": True, "password": secrets.token_urlsafe(32)},
        ))
        try:
            self.dir.users().signOut(userKey=conta.email).execute()
        except Exception:  # a suspensão já bloqueia o acesso; o signOut é reforço
            log.warning("Google: falha no signOut de %s (conta já suspensa)", conta.email, exc_info=True)
        conta.extra["suspensa"] = True
