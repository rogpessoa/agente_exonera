"""Clientes de GLPI, Cetizap e Google com HTTP/API falsos."""

import json

from exonera.sistemas.cetizap import ClienteCetizap
from exonera.sistemas.glpi import ClienteGLPI
from exonera.sistemas.google_contas import GoogleContas


class Resp:
    def __init__(self, status=200, dados=None):
        self.status_code = status
        self.content = b"" if dados is None else json.dumps(dados).encode()
        self.text = self.content.decode()

    def json(self):
        return json.loads(self.content)


class SessaoFalsa:
    def __init__(self, respostas):
        self.respostas = respostas  # lista de (metodo, trecho_url, Resp)
        self.chamadas = []
        self.headers = {}
        self.verify = True

    def request(self, metodo, url, **kw):
        self.chamadas.append((metodo, url, kw))
        for m, trecho, resp in self.respostas:
            if m == metodo and trecho in url:
                return resp
        raise AssertionError(f"chamada inesperada {metodo} {url}")

    def get(self, url, **kw):
        return self.request("GET", url, **kw)


def test_glpi_sessao_usuarios_desativar_e_chamado():
    g = ClienteGLPI("https://glpi/apirest.php/", "APP", "USR")
    g.sessao_http = SessaoFalsa([
        ("GET", "initSession", Resp(200, {"session_token": "S1"})),
        ("GET", "getFullSession", Resp(200, {"session": {"glpiID": 8}})),
        ("GET", "search/User", Resp(200, {"data": [
            {"2": 7, "1": "davi.leal", "5": "dan@pmvc$#$davi.pessoal@pmvc", "9": "Davi Kauan", "34": "Souza Leal"},
            {"2": 8, "1": "maria@pmvc", "5": None, "9": "Maria", "34": "Santos"},
        ]})),
        ("PUT", "User/7", Resp(200, [{"7": True}])),
        ("POST", "Ticket", Resp(201, {"id": 555})),
        ("GET", "Ticket/555", Resp(200, {"id": 555, "status": 1})),
        ("PUT", "Ticket/555", Resp(200, [{"555": True}])),
    ])
    g.abrir()
    contas = g.usuarios_ativos()
    assert {c.email for c in contas} == {"dan@pmvc", "davi.pessoal@pmvc", "maria@pmvc"}
    dan = next(c for c in contas if c.id == "7")
    assert "DAVI KAUAN SOUZA LEAL" in dan.nomes_norm
    assert "próprio robô" in g.motivo_para_nao_mexer(next(c for c in contas if c.id == "8"))
    g.desativar_usuario("7")
    assert g.id_do_usuario("davi.leal") == 7 and g.id_do_usuario("Davi Kauan Souza Leal") == 7
    assert g.id_do_usuario("12") == 12
    assert g.criar_chamado("t", "<p>x</p>", categoria_id=12, grupos_ids=[3, 4], localizacao_id=444,
                           tecnico_id=7, status=2) == 555

    metodo, url, kw = next(c for c in g.sessao_http.chamadas if c[0] == "POST" and "Ticket" in c[1])
    assert kw["headers"]["Session-Token"] == "S1" and kw["headers"]["App-Token"] == "APP"
    dados = kw["json"]["input"]
    assert dados["_groups_id_assign"] == [3, 4] and dados["itilcategories_id"] == 12
    assert dados["locations_id"] == 444 and dados["_users_id_assign"] == 7 and dados["_users_id_requester"] == 8
    assert dados["status"] == 2
    assert g.sessao_http.chamadas[-1][2]["json"] == {"input": {"id": 555, "status": 2}}   # GLPI pôs "novo": corrige
    assert g.sessao_http.chamadas[3][2]["json"] == {"input": {"id": 7, "is_active": 0}}


def test_glpi_erro_vira_excecao_legivel():
    g = ClienteGLPI("https://glpi/apirest.php", "APP", "USR")
    g.sessao_http = SessaoFalsa([("GET", "initSession", Resp(401, ["ERROR_GLPI_LOGIN_USER_TOKEN", "token inválido"]))])
    try:
        g.abrir()
        assert False
    except RuntimeError as exc:
        assert "401" in str(exc)


def test_cetizap_login_paginacao_e_exclusao():
    c = ClienteCetizap("https://cetizap/api", "robo@pmvc", "senha")
    c.http = SessaoFalsa([
        ("POST", "auth/login", Resp(200, {"token": "T", "user": {}})),
        ("GET", "users", Resp(200, {"users": [{"id": 1, "name": "Ana", "email": "ANA@pmvc", "profile": "user"}],
                                    "hasMore": False})),
        ("DELETE", "users/1", Resp(200, {"message": "User deleted"})),
    ])
    c.entrar()
    assert c.http.headers["Authorization"] == "Bearer T"
    contas = c.usuarios()
    assert contas[0].email == "ana@pmvc"
    c.excluir(contas[0])
    assert c.http.chamadas[-1][0] == "DELETE"


class DiretorioFalso:
    def __init__(self, paginas):
        self.paginas = paginas
        self.atualizados, self.signouts = [], []

    def users(self):
        return self

    def list(self, **kw):
        assert kw["domain"] == "pmvc.ba.gov.br" and "customer" not in kw
        pagina = self.paginas[kw.get("pageToken") or 0]
        return Exec(pagina)

    def update(self, userKey, body):
        self.atualizados.append((userKey, body))
        return Exec({})

    def signOut(self, userKey):
        self.signouts.append(userKey)
        return Exec({})


class Exec:
    def __init__(self, valor):
        self.valor = valor

    def execute(self):
        return self.valor


def test_google_lista_paginas_e_suspende_com_senha_aleatoria():
    d = DiretorioFalso({
        0: {"users": [{"primaryEmail": "Dan@pmvc", "name": {"fullName": "Davi Kauan"}, "suspended": False,
                       "externalIds": [{"type": "organization", "value": "20304050"}]}], "nextPageToken": 1},
        1: {"users": [{"primaryEmail": "adm@pmvc", "name": {"fullName": "Adm"}, "isAdmin": True}]},
    })
    g = GoogleContas(d, "pmvc.ba.gov.br", protegidas={"All.B.SEMGI@pmvc"})
    contas = g.contas()
    assert [c.email for c in contas] == ["dan@pmvc", "adm@pmvc"]
    assert contas[0].matricula == "20304050"
    assert "administrador" in g.motivo_para_nao_mexer(contas[1])
    g.suspender(contas[0])
    chave, corpo = d.atualizados[0]
    assert chave == "dan@pmvc" and corpo["suspended"] is True and len(corpo["password"]) >= 32
    assert d.signouts == ["dan@pmvc"]
    assert "all.b.semgi@pmvc" in g.protegidas
