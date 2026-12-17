"""D+30 com Google falso."""

import base64
from datetime import date, timedelta
from types import SimpleNamespace

from exonera.arquivar import arquivar
from exonera.notificacao import montar_mensagem
from exonera.registro import Registro
from exonera.sistemas.arquivo_google import ArquivoGoogle

D0 = date(2026, 12, 7)
D30 = D0 + timedelta(days=30)
CFG = SimpleNamespace(dias_ate_exclusao=30, arquivo_tempo_max_min=60, arquivo_marcador="Desligados")


class ArquivoFalso:
    conta_arquivo = "arquivo@pmvc"

    def __init__(self, contas):
        self.contas = contas          # email -> {"suspended": bool, "msgs": [...], "isAdmin": bool}
        self.arquivo = []             # (email, msg, marcador)
        self.excluidas = []
        self.transferencias = {}
        self.status_transf = "completed"
        self.historico = []           # (email, suspensa)
        self.falhar_copia = False
        self.arquivos = 2             # arquivos no Drive de cada pessoa
        self.pasta_aparece_em = 0     # quantas consultas até a pasta transferida aparecer
        self.consultas_pasta = 0

    def usuario(self, email):
        c = self.contas.get(email)
        return None if c is None else {"id": email, "suspended": c["suspended"], "isAdmin": c.get("isAdmin", False)}

    def definir_suspensa(self, email, s):
        self.contas[email]["suspended"] = s
        self.historico.append((email, s))

    def excluir(self, email):
        assert not self.contas[email]["suspended"] or True
        self.excluidas.append(email)
        del self.contas[email]

    def gmail_da_pessoa(self, email):
        assert not self.contas[email]["suspended"], "Gmail de conta suspensa não é acessível"
        return email

    def ids_das_mensagens(self, gmail):
        return list(self.contas[gmail]["msgs"])

    def marcador(self, caminho):
        return caminho

    def copiar_mensagem(self, gmail, msg, marcador):
        if self.falhar_copia:
            raise RuntimeError("quota")
        self.arquivo.append((gmail, msg, marcador))

    def iniciar_transferencia_drive(self, email):
        self.transferencias[email] = f"T-{email}"
        return f"T-{email}"

    def situacao_transferencia(self, tid):
        return self.status_transf

    def arquivos_no_drive(self, email):
        assert not self.contas[email]["suspended"], "Drive de conta suspensa não é acessível"
        return self.arquivos

    def guardar_pasta_transferida(self, email, nome, ano):
        self.consultas_pasta += 1
        if self.consultas_pasta <= self.pasta_aparece_em:
            return None
        return f'pasta "{nome}" no drive compartilhado "Arquivo de Desligados {ano}"'


def registro_processado(nome, email, acao):
    reg = Registro(":memory:")
    reg.adicionar_desligamento(chave=f"K|{nome}", fonte="DOM", tipo="EXONERACAO", nome=nome, nome_norm=nome.upper(),
                               hoje=D0, secretaria="SMS", data_publicacao=D0)
    reg.marcar_processado(f"K|{nome}", email_google=email, acao_google=acao, acao_glpi="-", acao_cetizap="-")
    reg.db.execute("UPDATE desligamentos SET processado_em=?", (f"{D0.isoformat()}T09:00:00",))
    reg.db.commit()
    return reg


def linha(reg):
    return reg.todas_as_linhas()[0]


def test_antes_de_30_dias_nao_faz_nada():
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    assert arquivar(arq, reg, D30 - timedelta(days=1), CFG, simular=False) == []
    assert arq.historico == [] and linha(reg)["status"] == "PROCESSADO"


def test_caminho_completo_arquiva_e_exclui():
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1", "m2"]}})
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    assert arquivar(arq, reg, D30, CFG, simular=False) == []
    assert [m for _, m, _ in arq.arquivo] == ["m1", "m2"]
    assert arq.arquivo[0][2] == "Desligados/2026/2026-12-07 – Ana – SMS"
    assert arq.excluidas == ["ana@pmvc"] and arq.transferencias == {"ana@pmvc": "T-ana@pmvc"}
    r = linha(reg)
    assert r["status"] == "EXCLUIDO" and r["excluido_em"]
    assert r["arquivo_email"].startswith("2 de 2 mensagens") and "Arquivo de Desligados 2026" in r["arquivo_drive"]
    msg = montar_mensagem(reg.pendentes_de_aviso(), [])
    assert "Contas excluídas após 30 dias* (1)" in msg and "ana@pmvc" in msg


def test_transferencia_em_andamento_volta_a_suspender_e_continua_depois():
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    arq.status_transf = "inProgress"
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arquivar(arq, reg, D30, CFG, simular=False)
    assert arq.contas["ana@pmvc"]["suspended"] is True            # voltou a ficar suspensa
    assert linha(reg)["status"] == "PROCESSADO" and linha(reg)["arquivo_etapa"] == "DRIVE"

    arq.contas["ana@pmvc"]["msgs"].append("m2")                    # chegou e-mail na janela reativada
    arq.status_transf = "completed"
    arquivar(arq, reg, D30 + timedelta(days=1), CFG, simular=False)
    assert [m for _, m, _ in arq.arquivo] == ["m1", "m2"]           # m1 não foi copiada duas vezes
    assert len(arq.transferencias) == 1 and linha(reg)["status"] == "EXCLUIDO"


def test_conta_reativada_pela_equipe_e_mantida():
    arq = ArquivoFalso({"ana@pmvc": {"suspended": False, "msgs": ["m1"]}})
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arquivar(arq, reg, D30, CFG, simular=False)
    assert arq.excluidas == [] and arq.arquivo == [] and linha(reg)["status"] == "MANTIDO"
    assert "Contas mantidas no D+30* (1)" in montar_mensagem(reg.pendentes_de_aviso(), [])


def test_sem_conta_google_encerra():
    reg = registro_processado("Estagiario", "", "não encontrado")
    arquivar(ArquivoFalso({}), reg, D30, CFG, simular=False)
    assert linha(reg)["status"] == "ENCERRADO"


def test_conta_que_ja_sumiu_encerra():
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arquivar(ArquivoFalso({}), reg, D30, CFG, simular=False)
    assert linha(reg)["status"] == "ENCERRADO"


def test_prazo_esgotado_continua_sem_repetir(monkeypatch):
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": [f"m{i}" for i in range(5)]}})
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    import exonera.arquivar as mod
    chamadas = {"n": 0}

    def acabou(self):
        chamadas["n"] += 1
        return chamadas["n"] > 3   # deixa copiar 2 mensagens

    monkeypatch.setattr(mod.Prazo, "acabou", acabou)
    arquivar(arq, reg, D30, CFG, simular=False)
    assert len(arq.arquivo) == 2 and arq.contas["ana@pmvc"]["suspended"] is True
    monkeypatch.setattr(mod.Prazo, "acabou", lambda self: False)
    arquivar(arq, reg, D30, CFG, simular=False)
    assert sorted(m for _, m, _ in arq.arquivo) == [f"m{i}" for i in range(5)]
    assert linha(reg)["status"] == "EXCLUIDO"


def test_falha_na_copia_volta_a_suspender_e_reporta():
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    arq.falhar_copia = True
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    erros = arquivar(arq, reg, D30, CFG, simular=False)
    assert "quota" in erros[0] and arq.contas["ana@pmvc"]["suspended"] is True and arq.excluidas == []


def test_simular_nao_mexe():
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arquivar(arq, reg, D30, CFG, simular=True)
    assert arq.historico == [] and arq.arquivo == [] and linha(reg)["status"] == "PROCESSADO"


# ---- ArquivoGoogle com serviços falsos ----------------------------------

class Exec:
    def __init__(self, v):
        self.v = v

    def execute(self, **kw):
        return self.v


class GmailFalso:
    def __init__(self):
        self.labels_existentes = [{"name": "Desligados", "id": "L0"}]
        self.criados, self.importados = [], []

    def users(self):
        return self

    def labels(self):
        return self

    def messages(self):
        return self

    def list(self, **kw):
        return Exec({"labels": self.labels_existentes})

    def create(self, userId, body):
        self.criados.append(body["name"])
        return Exec({"id": f"L{len(self.criados)}"})

    def get(self, userId, id, format):
        return Exec({"raw": base64.urlsafe_b64encode(b"Subject: oi\r\n\r\ncorpo").decode().rstrip("=")})

    def import_(self, **kw):
        self.importados.append(kw)
        return Exec({"id": "novo"})


def test_marcador_aninhado_e_importacao():
    gm = GmailFalso()
    arq = ArquivoGoogle(None, None, "c.json", "Arquivo@pmvc", "Arquivo de Desligados",
                        fabrica=lambda cred, usuario, nome, versao, escopos: gm)
    assert arq.marcador("Desligados/2026/2026-12-07 – Ana") == "L2"
    assert gm.criados == ["Desligados/2026", "Desligados/2026/2026-12-07 – Ana"]
    assert arq.marcador("Desligados/2026/2026-12-07 – Ana") == "L2" and len(gm.criados) == 2   # cache
    arq.copiar_mensagem(gm, "m1", "L2")
    kw = gm.importados[0]
    assert kw["body"] == {"labelIds": ["L2"]} and kw["internalDateSource"] == "dateHeader"
    assert kw["media_body"].mimetype() == "message/rfc822"


def _sem_espera(monkeypatch):
    import exonera.arquivar as m
    monkeypatch.setattr(m, "ESPERA_PASTA", (3, 0))


def test_sem_arquivos_no_drive_nao_procura_pasta(monkeypatch):
    _sem_espera(monkeypatch)
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    arq.arquivos = 0
    arquivar(arq, reg, D30, CFG, simular=False)
    assert linha(reg)["status"] == "EXCLUIDO"
    assert linha(reg)["arquivo_drive"] == "sem arquivos no Drive"
    assert arq.consultas_pasta == 0


def test_pasta_demora_um_pouco_e_e_encontrada_na_espera(monkeypatch):
    _sem_espera(monkeypatch)
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    arq.pasta_aparece_em = 2
    arquivar(arq, reg, D30, CFG, simular=False)
    assert linha(reg)["status"] == "EXCLUIDO"
    assert "drive compartilhado" in linha(reg)["arquivo_drive"]


def test_pasta_que_nao_aparece_fica_pendente_e_e_organizada_depois(monkeypatch):
    _sem_espera(monkeypatch)
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    arq.pasta_aparece_em = 3
    arquivar(arq, reg, D30, CFG, simular=False)
    assert linha(reg)["status"] == "EXCLUIDO"      # os arquivos já são da conta de arquivo
    assert linha(reg)["arquivo_drive"].startswith("aguardando a pasta")
    assert "2 arquivo(s)" in linha(reg)["arquivo_drive"]
    arquivar(arq, reg, D30 + timedelta(days=1), CFG, simular=False)
    assert "drive compartilhado" in linha(reg)["arquivo_drive"]


def test_pasta_que_nunca_aparece_vira_aviso_depois_de_uma_semana(monkeypatch):
    _sem_espera(monkeypatch)
    reg = registro_processado("Ana", "ana@pmvc", "ana@pmvc: suspensa")
    arq = ArquivoFalso({"ana@pmvc": {"suspended": True, "msgs": ["m1"]}})
    arq.pasta_aparece_em = 10**6
    arquivar(arq, reg, D30, CFG, simular=False)
    assert arquivar(arq, reg, date.today() + timedelta(days=1), CFG, simular=False) == []
    erros = arquivar(arq, reg, date.today() + timedelta(days=8), CFG, simular=False)
    assert erros and "não encontrada" in linha(reg)["arquivo_drive"]
