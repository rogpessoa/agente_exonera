"""GLPI 11 pela API REST "legacy" (apirest.php), com App-Token + token do usuário do robô."""

from __future__ import annotations

import logging

import requests

from ..correspondencia import Conta

log = logging.getLogger(__name__)

# Campos da busca de usuários (search options padrão do GLPI)
CAMPO_LOGIN, CAMPO_ID, CAMPO_EMAIL, CAMPO_ATIVO, CAMPO_NOME, CAMPO_SOBRENOME = 1, 2, 5, 8, 9, 34
STATUS_FECHADOS = {5, 6}  # solucionado, fechado
SEPARADORES_MULTIVALOR = ("$$##$$", "$#$")


def _valores(texto) -> list[str]:
    if texto is None:
        return []
    texto = str(texto)
    for sep in SEPARADORES_MULTIVALOR:
        texto = texto.replace(sep, "\n")
    return [v.strip() for v in texto.splitlines() if v.strip()]


class ClienteGLPI:
    def __init__(self, url_api: str, app_token: str, user_token: str, verificar_ssl: bool = True, timeout: int = 60):
        self.url = url_api.rstrip("/")
        self.app_token = app_token
        self.user_token = user_token
        self.sessao_http = requests.Session()
        self.sessao_http.verify = verificar_ssl
        self.timeout = timeout
        self.token_sessao = ""
        self.meu_id = ""  # usuário dono do token (o robô): nunca é desativado
        self._usuarios: list[Conta] | None = None

    # ---- sessão -------------------------------------------------------
    def _cabecalhos(self) -> dict:
        h = {"Content-Type": "application/json", "App-Token": self.app_token}
        if self.token_sessao:
            h["Session-Token"] = self.token_sessao
        return h

    def _pedir(self, metodo: str, caminho: str, **kw):
        r = self.sessao_http.request(metodo, f"{self.url}/{caminho.lstrip('/')}",
                                     headers=self._cabecalhos(), timeout=self.timeout, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"GLPI {metodo} {caminho}: HTTP {r.status_code} — {r.text[:300]}")
        return r.json() if r.content else None

    def abrir(self):
        h = {"Content-Type": "application/json", "App-Token": self.app_token,
             "Authorization": f"user_token {self.user_token}"}
        r = self.sessao_http.get(f"{self.url}/initSession", headers=h, timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"GLPI initSession: HTTP {r.status_code} — {r.text[:300]}")
        self.token_sessao = r.json()["session_token"]
        try:
            sessao = (self._pedir("GET", "getFullSession") or {}).get("session", {})
            self.meu_id = str(sessao.get("glpiID", ""))
        except Exception:
            log.warning("GLPI: não foi possível identificar o usuário do token", exc_info=True)

    def fechar(self):
        if self.token_sessao:
            try:
                self._pedir("GET", "killSession")
            except Exception:
                pass
            self.token_sessao = ""

    # ---- usuários -----------------------------------------------------
    def usuarios_ativos(self) -> list[Conta]:
        if self._usuarios is None:
            params = {
                "criteria[0][field]": CAMPO_ATIVO, "criteria[0][searchtype]": "equals", "criteria[0][value]": 1,
                "range": "0-9999",
            }
            for i, campo in enumerate((CAMPO_ID, CAMPO_LOGIN, CAMPO_EMAIL, CAMPO_NOME, CAMPO_SOBRENOME)):
                params[f"forcedisplay[{i}]"] = campo
            resp = self._pedir("GET", "search/User", params=params) or {}
            contas = []
            for linha in resp.get("data", []):
                nome = (linha.get(str(CAMPO_NOME)) or "").strip()
                sobrenome = (linha.get(str(CAMPO_SOBRENOME)) or "").strip()
                login = (linha.get(str(CAMPO_LOGIN)) or "").strip()
                emails = [e.lower() for e in _valores(linha.get(str(CAMPO_EMAIL)))]
                if "@" in login and login.lower() not in emails:
                    emails.append(login.lower())
                conta = Conta(
                    id=str(linha.get(str(CAMPO_ID))),
                    nomes=[f"{nome} {sobrenome}", f"{sobrenome} {nome}", sobrenome],
                    email=emails[0] if emails else "",
                    extra={"login": login, "emails": emails},
                    logins=[login] if login else [],
                )
                contas.append(conta)
                # um usuário com vários e-mails vira várias entradas com o mesmo id
                for outro in emails[1:]:
                    contas.append(Conta(id=conta.id, nomes=conta.nomes, email=outro, extra=conta.extra,
                                        logins=conta.logins))
            log.info("GLPI: %d usuários ativos carregados.", len({c.id for c in contas}))
            self._usuarios = contas
        return self._usuarios

    def motivo_para_nao_mexer(self, conta: Conta) -> str:
        if self.meu_id and conta.id == self.meu_id:
            return "é o usuário do próprio robô (dono do token da API)"
        return ""

    def desativar_usuario(self, usuario_id: str):
        self._pedir("PUT", f"User/{usuario_id}", json={"input": {"id": int(usuario_id), "is_active": 0}})

    # ---- chamados -----------------------------------------------------
    def criar_chamado(self, titulo: str, conteudo_html: str, *, tipo: int = 2, categoria_id: int = 0,
                      entidade_id: int | None = None, grupos_ids: list[int] | None = None,
                      localizacao_id: int = 0, tecnico_id: int = 0, status: int = 0) -> int:
        dados = {"name": titulo, "content": conteudo_html, "type": tipo}
        if categoria_id:
            dados["itilcategories_id"] = categoria_id
        if entidade_id is not None:
            dados["entities_id"] = entidade_id
        if grupos_ids:
            dados["_groups_id_assign"] = grupos_ids
        if localizacao_id:
            dados["locations_id"] = localizacao_id
        if tecnico_id:
            dados["_users_id_assign"] = tecnico_id
        if self.meu_id:
            dados["_users_id_requester"] = int(self.meu_id)  # requerente: o usuário do robô
        if status:
            dados["status"] = status
        chamado = int(self._pedir("POST", "Ticket", json={"input": dados})["id"])
        if status:
            # o GLPI pode recalcular o status ao criar (ex.: "Novo" sem atribuição); garante o pedido
            atual = int((self._pedir("GET", f"Ticket/{chamado}") or {}).get("status", status))
            if atual != status:
                self._pedir("PUT", f"Ticket/{chamado}", json={"input": {"id": chamado, "status": status}})
        return chamado

    def id_do_usuario(self, referencia: str) -> int:
        """ID de um usuário ativo pelo número, login ou nome (ex.: o técnico do chamado)."""
        ref = (referencia or "").strip()
        if ref.isdigit():
            return int(ref)
        from ..texto import normalizar_nome
        alvo = normalizar_nome(ref)
        achados = {c.id for c in self.usuarios_ativos()
                   if (c.extra.get("login") or "").lower() == ref.lower() or alvo in c.nomes_norm}
        if len(achados) != 1:
            raise RuntimeError(f"técnico \"{ref}\" " + ("não encontrado" if not achados else
                               f"ambíguo ({', '.join(sorted(achados))})") + " entre os usuários ativos do GLPI")
        return int(achados.pop())

    def chamado_aberto(self, chamado_id: int) -> bool:
        try:
            dados = self._pedir("GET", f"Ticket/{chamado_id}") or {}
        except RuntimeError:
            return False
        return int(dados.get("status", 6)) not in STATUS_FECHADOS and not dados.get("is_deleted")

    def acompanhar(self, chamado_id: int, conteudo_html: str):
        self._pedir("POST", "ITILFollowup", json={"input": {
            "itemtype": "Ticket", "items_id": chamado_id, "content": conteudo_html}})
