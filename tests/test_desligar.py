"""Ações do dia 0 e chamado, com sistemas falsos."""

from datetime import date
from types import SimpleNamespace

import bot_exonera
from exonera.correspondencia import AMBIGUA, ENCONTRADA, NAO_ENCONTRADA, Conta, procurar
from exonera.desligar import Sistemas, desligar, montar_chamado
from exonera.registro import Registro
from exonera.sistemas.google_contas import GoogleContas

HOJE = date(2026, 12, 7)


# ---- correspondência ----------------------------------------------------

def test_procura_por_email_matricula_e_nome():
    contas = [
        Conta("1", ["Davi Kauan Souza Leal"], "davi.leal@pmvc", matricula="20304050"),
        Conta("2", ["Maria Santos"], "maria1@pmvc"),
        Conta("3", ["MARIA SANTOS"], "maria2@pmvc"),
        Conta("4", ["Luisa Rocha Silva"], "luisa@pmvc"),
    ]
    assert procurar(contas, "Fulano", email="DAVI.LEAL@pmvc").conta.id == "1"
    assert procurar(contas, "Outro Nome", matricula="20304050").criterio == "matrícula"
    assert procurar(contas, "Davi Kauan Souza Leal").situacao == ENCONTRADA
    assert procurar(contas, "LUÍSA ROCHA SILVA").conta.id == "4"          # acento e caixa
    r = procurar(contas, "Maria Santos")
    assert r.situacao == AMBIGUA and len(r.candidatos) == 2
    r = procurar(contas, "Davi Leal")
    assert r.situacao == NAO_ENCONTRADA and r.candidatos[0].id == "1"        # parecido, sem agir


def test_homonimo_com_matricula_diferente_nao_e_a_pessoa():
    contas = [Conta("1", ["Ana Souza"], "ana@pmvc", matricula="111")]
    r = procurar(contas, "Ana Souza", matricula="222")
    assert r.situacao == NAO_ENCONTRADA and r.candidatos[0].id == "1"


# ---- sistemas falsos ----------------------------------------------------

class GoogleFalso:
    def __init__(self, contas, protegidas=()):
        self._contas = contas
        self.suspensas = []
        self.protegidas = set(protegidas)

    def contas(self):
        return self._contas

    motivo_para_nao_mexer = GoogleContas.motivo_para_nao_mexer

    def suspender(self, conta):
        self.suspensas.append(conta.email)


class GlpiFalso:
    def __init__(self, usuarios):
        self._usuarios = usuarios
        self.desativados, self.chamados, self.acompanhamentos = [], [], []
        self.aberto = True

    def usuarios_ativos(self):
        return self._usuarios

    def motivo_para_nao_mexer(self, conta):
        return "é o usuário do próprio robô" if conta.id == "99" else ""

    def desativar_usuario(self, i):
        self.desativados.append(i)

    def criar_chamado(self, titulo, conteudo, **kw):
        self.chamados.append((titulo, conteudo, kw))
        return 100 + len(self.chamados)

    def chamado_aberto(self, i):
        return self.aberto

    def acompanhar(self, i, conteudo):
        self.acompanhamentos.append((i, conteudo))

    def fechar(self):
        pass


class CetizapFalso:
    email = "robo@pmvc"

    def __init__(self, usuarios):
        self._usuarios = usuarios
        self.excluidos = []

    def usuarios(self):
        return self._usuarios

    def motivo_para_nao_mexer(self, conta):
        return "usuário admin do Cetizap: remover manualmente" if conta.extra.get("perfil") == "admin" else ""

    def excluir(self, conta):
        self.excluidos.append(conta.id)


def sistemas():
    google = GoogleFalso([
        Conta("dan@pmvc", ["Davi Kauan Souza Leal"], "dan@pmvc", extra={}),
        Conta("chefe@pmvc", ["Chefe Admin"], "chefe@pmvc", extra={"admin": True}),
        Conta("velha@pmvc", ["Conta Velha"], "velha@pmvc", extra={"suspensa": True}),
        Conta("backup@pmvc", ["Backup Semgi"], "backup@pmvc", extra={}),
    ], protegidas={"backup@pmvc"})
    glpi = GlpiFalso([Conta("7", ["Davi Kauan Souza Leal", "Souza Leal Davi Kauan"], "dan@pmvc", extra={"login": "dan"})])
    cetizap = CetizapFalso([Conta("55", ["Davi K."], "dan@pmvc", extra={"perfil": "user"}),
                            Conta("56", ["Chefe Admin"], "chefe2@pmvc", extra={"perfil": "admin"})])
    return Sistemas(google=google, glpi=glpi, cetizap=cetizap)


def registro_com(*nomes, fonte="DOM"):
    reg = Registro(":memory:")
    for n in nomes:
        reg.adicionar_desligamento(chave=f"{fonte}|{n}", fonte=fonte, tipo="EXONERACAO", nome=n,
                                   nome_norm=n.upper(), hoje=HOJE, ato="Decreto nº 24.567",
                                   secretaria="SASHDS", data_publicacao=HOJE, motivo="exoneração de cargo em comissão")
    return reg


def test_desliga_quem_bate_e_nao_mexe_no_resto():
    sis = sistemas()
    reg = registro_com("Davi Kauan Souza Leal", "Chefe Admin", "Conta Velha", "Backup Semgi", "Ninguem Conhecido")
    itens = {i.linha["nome"]: i for i in desligar(reg.para_desligar(), sis, simular=False)}

    assert sis.google.suspensas == ["dan@pmvc"]
    assert itens["Davi Kauan Souza Leal"].google == "dan@pmvc: suspensa"
    assert "administrador" in itens["Chefe Admin"].google
    assert itens["Conta Velha"].google == "velha@pmvc: já estava suspensa"
    assert "protegida" in itens["Backup Semgi"].google
    assert itens["Ninguem Conhecido"].google == "não encontrado"

    assert sis.glpi.desativados == ["7"]                     # achado pelo e-mail do Google
    assert itens["Davi Kauan Souza Leal"].glpi == "usuário #7 (dan): desativado"
    assert sis.cetizap.excluidos == ["55"]                   # achado pelo e-mail, mesmo com nome diferente
    assert "admin do Cetizap" in itens["Chefe Admin"].cetizap


def test_simular_nao_altera_nada():
    sis = sistemas()
    reg = registro_com("Davi Kauan Souza Leal")
    item = desligar(reg.para_desligar(), sis, simular=True)[0]
    assert item.google == "dan@pmvc: seria suspensa" and item.cetizap.endswith("seria excluído")
    assert sis.google.suspensas == [] and sis.glpi.desativados == [] and sis.cetizap.excluidos == []


def test_erro_num_sistema_nao_impede_os_outros():
    sis = sistemas()

    def quebra(conta):
        raise RuntimeError("timeout")

    sis.google.suspender = quebra
    reg = registro_com("Davi Kauan Souza Leal")
    item = desligar(reg.para_desligar(), sis, simular=False)[0]
    assert item.google == "erro: timeout"
    assert sis.cetizap.excluidos == ["55"]


def test_sistema_sem_conexao_aparece_no_resultado():
    sis = sistemas()
    sis.cetizap = None
    sis.erros["cetizap"] = "erro ao conectar no Cetizap: 401"
    item = desligar(registro_com("Davi Kauan Souza Leal").para_desligar(), sis, simular=False)[0]
    assert item.cetizap == "erro ao conectar no Cetizap: 401"


# ---- fluxo completo + chamado -------------------------------------------

CFG = SimpleNamespace(chamado_solicitante="CTI", chamado_telefone="77988349292", glpi_tipo_chamado=2,
                      glpi_categoria_id=12, glpi_entidade_id=0, glpi_grupos_ids=[3, 4])


def test_fluxo_abre_um_chamado_por_dia_e_depois_acompanha():
    sis = sistemas()
    reg = registro_com("Davi Kauan Souza Leal", "Ninguem Conhecido")
    assert bot_exonera.processar_desligamentos(CFG, reg, HOJE, simular=False, sis=sis) == []

    assert len(sis.glpi.chamados) == 1
    titulo, conteudo, kw = sis.glpi.chamados[0]
    assert titulo == "Desativação de acessos — servidor exonerado"
    assert kw["grupos_ids"] == [3, 4] and kw["categoria_id"] == 12
    assert "Nome: Davi Kauan Souza Leal" in conteudo and "Número do Decreto: Decreto nº 24.567" in conteudo
    assert "Grupo Data Center: desativar a conta no Active Directory (AD), o e-mail institucional" in conteudo
    assert "77988349292" in conteudo
    for palavra in ("suspensa", "automaticamente", "não encontrado", "Radar"):   # nada da automação no chamado
        assert palavra not in conteudo
    linhas = reg.todas_as_linhas()
    assert {r["status"] for r in linhas} == {"PROCESSADO"} and {r["chamado_glpi"] for r in linhas} == {101}

    # nova execução no mesmo dia com novo desligado: acompanhamento no mesmo chamado
    reg.adicionar_desligamento(chave="EST|1", fonte="ESTAGIO", tipo="ESTAGIO", nome="Estagiaria Nova",
                               nome_norm="ESTAGIARIA NOVA", hoje=HOJE, data_efeito=HOJE, matricula="1")
    bot_exonera.processar_desligamentos(CFG, reg, HOJE, simular=False, sis=sis)
    assert len(sis.glpi.chamados) == 1 and sis.glpi.acompanhamentos[0][0] == 101
    assert "Estagiaria Nova" in sis.glpi.acompanhamentos[0][1]
    assert "Davi Kauan" not in sis.glpi.acompanhamentos[0][1]


def test_chamado_que_falhou_e_tentado_de_novo():
    sis = sistemas()
    reg = registro_com("Davi Kauan Souza Leal")

    def falha(*a, **kw):
        raise RuntimeError("GLPI fora do ar")

    sis.glpi.criar_chamado = falha
    erros = bot_exonera.processar_desligamentos(CFG, reg, HOJE, simular=False, sis=sis)
    assert "GLPI fora do ar" in erros[0]
    assert reg.todas_as_linhas()[0]["status"] == "PROCESSADO"      # ações não se repetem
    assert sis.google.suspensas == ["dan@pmvc"]

    sis2 = sistemas()
    bot_exonera.processar_desligamentos(CFG, reg, HOJE, simular=False, sis=sis2)
    assert sis2.google.suspensas == []                                # não suspende de novo
    assert len(sis2.glpi.chamados) == 1 and "Davi Kauan Souza Leal" in sis2.glpi.chamados[0][1]


def test_simulacao_nao_grava_nem_abre_chamado(capsys):
    sis = sistemas()
    reg = registro_com("Davi Kauan Souza Leal")
    bot_exonera.processar_desligamentos(CFG, reg, HOJE, simular=True, sis=sis)
    assert sis.glpi.chamados == [] and reg.todas_as_linhas()[0]["status"] == "DETECTADO"
    saida = capsys.readouterr().out
    assert "SIMULAÇÃO" in saida and "dan@pmvc: seria suspensa" in saida and "<li>" not in saida


def test_chamado_escapa_html():
    reg = registro_com("Fulano <script>")
    from exonera.desligar import ItemDesligamento
    html = montar_chamado([ItemDesligamento(reg.para_desligar()[0])], "CTI", "1")
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_mensagem_mostra_chamado_e_acoes():
    from exonera.notificacao import montar_mensagem
    sis = sistemas()
    reg = registro_com("Davi Kauan Souza Leal")
    bot_exonera.processar_desligamentos(CFG, reg, HOJE, simular=False, sis=sis)
    msg = montar_mensagem(reg.pendentes_de_aviso(), [])
    assert "📋 Chamado GLPI nº 101" in msg
    assert "✔ E-mail: dan@pmvc: suspensa" in msg and "✔ Cetizap: usuário dan@pmvc: excluído" in msg
    assert "para conferir" not in msg


def test_parecidos_mais_amplos():
    contas = [Conta("1", ["Helena Lima Alves"], "helena@pmvc"), Conta("2", ["Helena Souza"], "rs@pmvc"),
              Conta("3", ["Ana Helena Alves"], "ara@pmvc")]
    r = procurar(contas, "Helena de Deus Lima Alves")
    assert r.situacao == NAO_ENCONTRADA and [c.id for c in r.candidatos] == ["1"]


def test_sigla_no_fim_login_e_nome_parcial():
    from exonera.correspondencia import detectar_sufixos
    nomes = ["CAIO VITOR OLIVEIRA BARROS SETP", "ANA MARIA SOUZA SETP", "JOAO PEDRO LIMA SETP",
             "MARIA JOSE SANTOS SMS", "PAULO SANTOS SILVA SMS", "CARLA DIAS SMS", "JOSE SANTOS LIMA",
             "JOAO SILVA JUNIOR", "PEDRO LIMA JUNIOR", "CARLOS DIAS JUNIOR"]
    suf = detectar_sufixos(nomes)
    assert suf == {"SETP", "SMS"}                       # SANTOS/LIMA aparecem no meio de outros nomes
    google = [Conta("caio@pmvc", ["Caio Vitor Oliveira Barros SETP"], "caio.barros@pmvc", sufixos=suf)]
    r = procurar(google, "CAIO VITOR OLIVEIRA BARROS")
    assert r.situacao == ENCONTRADA and r.criterio == "nome"

    glpi = [Conta("266", ["Caio Oliveira", "Oliveira Caio", "Oliveira"], "", logins=["caio.barros"]),
            Conta("300", ["Ana Souza", "Souza Ana", "Souza"], "")]
    assert procurar(glpi, "Caio Vitor Oliveira Barros", email="caio.barros@pmvc").criterio == "e-mail"
    r = procurar(glpi, "Ana Maria Souza", aceitar_nome_parcial=True)
    assert r.situacao == ENCONTRADA and r.criterio == "nome parcial"
    assert procurar(glpi, "Ana Maria Souza").situacao == NAO_ENCONTRADA          # sem parcial, não age
    glpi.append(Conta("301", ["Ana Souza"], ""))
    assert procurar(glpi, "Ana Maria Souza", aceitar_nome_parcial=True).situacao == AMBIGUA
    assert procurar(glpi, "Ana Paula Lima", aceitar_nome_parcial=True).situacao == NAO_ENCONTRADA


def test_mensagem_marca_casos_para_conferir():
    from exonera.notificacao import montar_mensagem
    sis = sistemas()
    reg = registro_com("Davi Leal")          # só parecido no Google
    bot_exonera.processar_desligamentos(CFG, reg, HOJE, simular=False, sis=sis)
    msg = montar_mensagem(reg.pendentes_de_aviso(), [])
    assert "⚠️ 1 caso(s) para conferir" in msg and "⚠️ E-mail: não encontrado (parecidos: dan@pmvc (Davi Kauan Souza Leal))" in msg


def test_chamado_de_estagiario_no_formato_tradicional():
    reg = Registro(":memory:")
    reg.adicionar_desligamento(chave="EST|1", fonte="ESTAGIO", tipo="ESTAGIO", nome="Ana Estagiaria", nome_norm="ANA ESTAGIARIA",
                               hoje=HOJE, data_efeito=HOJE, matricula="1", cargo="Estagiário(a) — DIREITO", secretaria="PGM")
    from exonera.desligar import ItemDesligamento
    html = montar_chamado([ItemDesligamento(reg.para_desligar()[0])], "CTI", "1")
    assert "Comunicamos o desligamento dos(as) seguintes estagiários(as):" in html
    assert "Desligamento do estágio em 07/12/2026" in html


def _sis_nome_curto(google_contas, glpi_contas):
    google = GoogleFalso(google_contas, protegidas=set())
    return Sistemas(google=google, glpi=GlpiFalso(glpi_contas), cetizap=None)


def test_nome_curto_no_glpi_de_uma_so_pessoa_e_desativado():
    sis = _sis_nome_curto(
        [Conta("ana@pmvc", ["Ana Maria Souza Lima"], "ana@pmvc", extra={}),
         Conta("bia@pmvc", ["Beatriz Souza"], "bia@pmvc", extra={})],
        [Conta("300", ["Ana Souza", "Souza Ana", "Souza"], "", extra={"login": "ana.souza", "emails": []})])
    reg = registro_com("Ana Maria Souza Lima")
    item = desligar(reg.para_desligar(), sis, simular=False)[0]
    assert item.glpi.endswith(": desativado") and "nome parcial" in item.glpi


def test_nome_curto_no_glpi_que_serve_para_outra_pessoa_nao_e_mexido():
    sis = _sis_nome_curto(
        [Conta("ana@pmvc", ["Ana Maria Souza Lima"], "ana@pmvc", extra={}),
         Conta("ana2@pmvc", ["Ana Paula Souza"], "ana2@pmvc", extra={})],
        [Conta("300", ["Ana Souza", "Souza Ana", "Souza"], "", extra={"login": "ana.souza", "emails": []})])
    reg = registro_com("Ana Maria Souza Lima")
    item = desligar(reg.para_desligar(), sis, simular=False)[0]
    assert "não alterado" in item.glpi and "ana2@pmvc" in item.glpi
    assert sis.glpi.desativados == []


def test_nome_curto_de_estagiario_sem_google_que_e_de_um_servidor_nao_e_mexido():
    sis = _sis_nome_curto(
        [Conta("joao@pmvc", ["Joao Pedro Lima"], "joao@pmvc", extra={})],
        [Conta("400", ["Joao Lima", "Lima Joao", "Lima"], "", extra={"login": "joao.lima", "emails": []})])
    reg = registro_com("Joao Carlos Lima", fonte="ESTAGIO")
    item = desligar(reg.para_desligar(), sis, simular=False)[0]
    assert "não alterado" in item.glpi and "joao@pmvc" in item.glpi


def test_nome_curto_com_email_de_outra_pessoa_no_glpi_nao_e_mexido():
    sis = _sis_nome_curto(
        [Conta("ana@pmvc", ["Ana Maria Souza Lima"], "ana@pmvc", extra={}),
         Conta("chefe@pmvc", ["Fulano Chefe"], "chefe@pmvc", extra={})],
        [Conta("300", ["Ana Souza", "Souza Ana", "Souza"], "chefe@pmvc",
               extra={"login": "ana.souza", "emails": ["chefe@pmvc"]})])
    reg = registro_com("Ana Maria Souza Lima")
    item = desligar(reg.para_desligar(), sis, simular=False)[0]
    assert "é de outra pessoa" in item.glpi
