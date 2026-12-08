"""Usuários (atendentes) do Cetizap, pela API do backend.

O robô entra com um usuário de perfil admin próprio (horário de trabalho 00:00–23:59,
senão o login é recusado fora do expediente).
"""

from __future__ import annotations

import logging

import requests

from ..correspondencia import Conta

log = logging.getLogger(__name__)


class ClienteCetizap:
    def __init__(self, url_backend: str, email: str, senha: str, verificar_ssl: bool = True, timeout: int = 60):
        self.url = url_backend.rstrip("/")
        self.email = email
        self.senha = senha
        self.http = requests.Session()
        self.http.verify = verificar_ssl
        self.timeout = timeout
        self._usuarios: list[Conta] | None = None

    def _pedir(self, metodo: str, caminho: str, **kw):
        r = self.http.request(metodo, f"{self.url}/{caminho.lstrip('/')}", timeout=self.timeout, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Cetizap {metodo} {caminho}: HTTP {r.status_code} — {r.text[:300]}")
        return r.json() if r.content else None

    def entrar(self):
        dados = self._pedir("POST", "auth/login", json={"email": self.email, "password": self.senha})
        self.http.headers["Authorization"] = f"Bearer {dados['token']}"

    def usuarios(self) -> list[Conta]:
        if self._usuarios is None:
            contas, pagina = [], 1
            while True:
                dados = self._pedir("GET", "users", params={"searchParam": "", "pageNumber": pagina}) or {}
                for u in dados.get("users", []):
                    contas.append(Conta(
                        id=str(u["id"]), nomes=[u.get("name") or ""], email=(u.get("email") or "").lower(),
                        extra={"perfil": u.get("profile", "")},
                    ))
                if not dados.get("hasMore"):
                    break
                pagina += 1
            log.info("Cetizap: %d usuários carregados.", len(contas))
            self._usuarios = contas
        return self._usuarios

    def motivo_para_nao_mexer(self, conta: Conta) -> str:
        if conta.email == self.email.lower():
            return "é o usuário do próprio robô"
        if conta.extra.get("perfil") == "admin":
            return "usuário admin do Cetizap: remover manualmente"
        return ""

    def excluir(self, conta: Conta):
        self._pedir("DELETE", f"users/{conta.id}")
