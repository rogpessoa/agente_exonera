"""Fluxo completo do DOM com PDF e IA falsos."""

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import bot_exonera
from exonera.dom import ClienteDOM
from exonera.registro import Registro
from tests.test_dom import pdf_de_teste

HTML = (Path(__file__).parent / "fixtures" / "dom_home.html").read_text(encoding="utf-8")
CFG = SimpleNamespace(dom_url="https://dom.pmvc.ba.gov.br", dom_verificar_ssl=False, dom_data_inicio=None,
                      openai_api_key="", openai_model="x")


def test_processa_edicao_nova_uma_vez_e_desliga_inclusive_renomeados(monkeypatch):
    pdfs = []
    monkeypatch.setattr(ClienteDOM, "baixar_pdf",
                        lambda self, ed: pdfs.append(ed.codigo) or pdf_de_teste(["capa", "decretos", "cont.", "portaria"]))
    conteudos = []

    def llm(instrucoes, conteudo, schema):
        conteudos.append(conteudo)
        base = {"cargo": None, "secretaria": "SMS", "matricula": None, "data_efeito": None, "trecho": "...",
                "motivo": "exoneração"}
        return {"atos": [
            {**base, "tipo": "EXONERACAO", "nome": "Marta Carvalho", "ato": "Decreto nº 24.572"},
            {**base, "tipo": "EXONERACAO", "nome": "Lia Moura", "ato": "Decreto nº 24.572"},
            {**base, "tipo": "RESCISAO", "nome": "Bruno Silva", "ato": "Portaria nº 328/2026"},
            {**base, "tipo": "NAO_E_DESLIGAMENTO", "nome": "Luísa", "ato": "Portaria nº 336/2026"},
        ]}

    reg = Registro(":memory:")
    hoje = date(2026, 12, 3)  # primeira execução: edições a partir de hoje
    lidas, erros = bot_exonera.processar_dom(CFG, reg, hoje, HTML, llm)

    assert erros == []
    assert lidas == ["4.365", "4.366"]          # da mais antiga para a mais nova
    assert pdfs == ["7NQ0rpVE"]                 # 4.365 não tem decreto/portaria: nem baixa o PDF
    assert "PÁGINA 2" in conteudos[0] and "PÁGINA 1" not in conteudos[0]
    st = {r["nome"]: r["status"] for r in reg.todas_as_linhas()}
    assert st == {"Marta Carvalho": "DETECTADO", "Lia Moura": "DETECTADO", "Bruno Silva": "DETECTADO"}

    # segunda execução no mesmo dia: nada é reprocessado
    assert bot_exonera.processar_dom(CFG, reg, hoje, HTML, llm) == ([], [])
    assert len(conteudos) == 1


def test_edicoes_anteriores_ao_inicio_sao_ignoradas(monkeypatch):
    monkeypatch.setattr(ClienteDOM, "baixar_pdf", lambda self, ed: (_ for _ in ()).throw(AssertionError("não deveria baixar")))
    reg = Registro(":memory:")
    assert bot_exonera.processar_dom(CFG, reg, date(2026, 12, 5), HTML, lambda *a: {"atos": []}) == ([], [])


def test_falha_numa_edicao_nao_marca_como_processada(monkeypatch):
    monkeypatch.setattr(ClienteDOM, "baixar_pdf", lambda self, ed: pdf_de_teste(["a", "b", "c", "d"]))

    def llm_quebrada(*a):
        raise RuntimeError("timeout")

    reg = Registro(":memory:")
    lidas, erros = bot_exonera.processar_dom(CFG, reg, date(2026, 12, 3), HTML, llm_quebrada)
    assert lidas == ["4.365"] and "4.366" in erros[0]
    assert not reg.edicao_processada("7NQ0rpVE")
