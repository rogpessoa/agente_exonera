from datetime import date

import pytest

from exonera.notificacao import montar_mensagem
from exonera.registro import Registro

HOJE = date(2026, 12, 7)


@pytest.fixture
def reg():
    r = Registro(":memory:")
    yield r
    r.fechar()


def desl(reg, nome="FULANO", fonte="DOM", **kw):
    base = dict(chave=f"{fonte}|{nome}|{kw.get('data_efeito')}", fonte=fonte,
                tipo="EXONERACAO" if fonte == "DOM" else "ESTAGIO",
                nome=nome, nome_norm=nome, hoje=HOJE, secretaria="SMS",
                ato="Decreto nº 1" if fonte == "DOM" else None,
                data_publicacao=HOJE if fonte == "DOM" else None)
    base.update(kw)
    return reg.adicionar_desligamento(**base)


def status(reg):
    return {r["nome"]: r["status"] for r in reg.todas_as_linhas()}


def test_insercao_e_idempotente(reg):
    assert desl(reg) is True
    assert desl(reg) is False
    assert len(reg.todas_as_linhas()) == 1


def test_data_futura_fica_agendada_ate_chegar(reg):
    desl(reg, nome="EST", fonte="ESTAGIO", data_efeito=date(2026, 12, 10), matricula="1")
    assert status(reg) == {"EST": "AGENDADO"}
    assert reg.pendentes_de_aviso() == []
    assert reg.ativar_agendados(date(2026, 12, 9)) == 0
    assert reg.ativar_agendados(date(2026, 12, 10)) == 1
    assert status(reg) == {"EST": "DETECTADO"}





def test_aviso_sai_uma_vez_so(reg):
    desl(reg, nome="FULANO")
    assert [r["nome"] for r in reg.pendentes_de_aviso()] == ["FULANO"]
    reg.marcar_avisados(["DOM|FULANO|None"])
    assert reg.pendentes_de_aviso() == []


def test_meta_grava_data_na_primeira_execucao(reg):
    assert reg.data_meta("corte", HOJE) == HOJE
    assert reg.data_meta("corte", date(2030, 1, 1)) == HOJE


def test_edicao_processada(reg):
    assert not reg.edicao_processada("ABC")
    reg.marcar_edicao("ABC", "4.366", HOJE, 1)
    assert reg.edicao_processada("ABC")


def test_mensagem_agrupa_por_fonte_e_secretaria(reg):
    desl(reg, nome="SERVIDORA A", cargo="Psicóloga", secretaria="Secretaria Municipal de Saúde")
    desl(reg, nome="ESTAGIARIO B", fonte="ESTAGIO", data_efeito=HOJE, matricula="310158",
         cargo="Estagiário(a) — DIREITO", secretaria="PGM")
    desl(reg, nome="SERVIDOR C", secretaria="SMED", motivo="exoneração a pedido")
    msg = montar_mensagem(reg.pendentes_de_aviso(), ["4.366"])
    assert "edição 4.366" in msg
    assert "*Servidores — Diário Oficial* (2)" in msg and "SERVIDOR C" in msg
    assert "Exoneração a pedido: Decreto nº 1" in msg
    assert "*Estagiários — Núcleo de Estágio* (1)" in msg and "310158" in msg and "07/12/2026" in msg
    assert "Revisar" not in msg


def test_mensagem_de_dia_sem_desligamentos():
    assert "Nenhuma exoneração" in montar_mensagem([], ["4.366"])
    assert montar_mensagem([], []) is None



def test_registro_antigo_sem_coluna_motivo_e_atualizado(tmp_path):
    import sqlite3

    caminho = tmp_path / "antigo.db"
    db = sqlite3.connect(caminho)
    db.execute("""CREATE TABLE desligamentos (chave TEXT PRIMARY KEY, fonte TEXT NOT NULL, tipo TEXT NOT NULL,
        nome TEXT NOT NULL, nome_norm TEXT NOT NULL, cargo TEXT, secretaria TEXT, ato TEXT, matricula TEXT,
        data_publicacao TEXT, data_efeito TEXT, edicao TEXT, link TEXT, trecho TEXT, status TEXT NOT NULL,
        motivo_revisao TEXT, status_notificado TEXT, criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL)""")
    db.execute("""CREATE TABLE edicoes (codigo TEXT PRIMARY KEY, numero TEXT, data TEXT,
        processado_em TEXT NOT NULL, desligamentos INTEGER, nomeacoes INTEGER)""")
    db.commit()
    db.close()
    r = Registro(str(caminho))
    assert desl(r, motivo="exoneração a pedido")
    assert r.todas_as_linhas()[0]["motivo"] == "exoneração a pedido"
    r.marcar_edicao("ABC", "4.366", HOJE, 1)
    assert r.edicao_processada("ABC")
    r.fechar()


def test_planilha_mostra_detectados_primeiro(reg):
    desl(reg, nome="AGENDADO LONGE", fonte="ESTAGIO", data_efeito=date(2026, 12, 31), matricula="1")
    desl(reg, nome="AGENDADO PERTO", fonte="ESTAGIO", data_efeito=date(2026, 12, 9), matricula="2")
    desl(reg, nome="ANTIGO", data_publicacao=date(2026, 12, 1))
    desl(reg, nome="RECENTE", data_publicacao=date(2026, 12, 4))
    assert [r["nome"] for r in reg.todas_as_linhas()] == ["RECENTE", "ANTIGO", "AGENDADO PERTO", "AGENDADO LONGE"]
