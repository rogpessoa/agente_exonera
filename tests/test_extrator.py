from datetime import date

from exonera.extrator import SCHEMA, extrair_atos
from exonera.texto import normalizar_ato, normalizar_matricula, normalizar_nome


def llm_fixo(respostas):
    chamadas = []

    def llm(instrucoes, conteudo, schema):
        chamadas.append(conteudo)
        return respostas[len(chamadas) - 1]

    llm.chamadas = chamadas
    return llm


def item(**kw):
    base = {"tipo": "EXONERACAO", "nome": "Fulano de Tal", "cargo": "Psicóloga", "secretaria": "SMS",
            "ato": "Decreto nº 24.531", "matricula": None, "data_efeito": None, "trecho": "exonera...",
            "motivo": "exoneração a pedido"}
    base.update(kw)
    return base


def test_normalizacoes():
    assert normalizar_nome("  Líá  Moura-de Oliveira ") == "LIA MOURA DE OLIVEIRA"
    assert normalizar_ato("Decreto nº 24.531") == "DECRETO 24531"
    assert normalizar_ato("DECRETO N° 24531") == "DECRETO 24531"
    assert normalizar_ato("PORTARIA Nº 328/2026") == "PORTARIA 328/2026"
    assert normalizar_matricula(123456.0) == "123456"
    assert normalizar_matricula("123456.0") == "123456"
    assert normalizar_matricula(None) == ""


def test_extrai_tipos_e_converte_datas():
    llm = llm_fixo([{"atos": [
        item(),
        item(tipo="RESCISAO", nome="Beltrana", ato="Portaria nº 328/2026", data_efeito="2026-12-01"),
    ]}])
    atos = extrair_atos({2: "texto"}, ["DECRETO Nº 24.531"], llm)
    assert [a.tipo for a in atos] == ["EXONERACAO", "RESCISAO"]
    assert atos[0].eh_desligamento and atos[1].eh_desligamento
    assert atos[1].data_efeito == date(2026, 12, 1)
    assert "DECRETO Nº 24.531" in llm.chamadas[0]
    assert atos[0].motivo == "exoneração a pedido"


def test_remove_duplicatas_entre_blocos_e_ignora_invalidos():
    llm = llm_fixo([
        {"atos": [item(), item(tipo="INVENTADO"), item(nome="  ")]},
        {"atos": [item(nome="FULANO DE TAL", ato="DECRETO N° 24531")]},
    ])
    atos = extrair_atos({1: "a" * 30, 2: "b" * 30}, [], llm, limite=40)
    assert len(llm.chamadas) == 2
    assert len(atos) == 1


def test_sem_texto_nao_chama_a_ia():
    llm = llm_fixo([])
    assert extrair_atos({}, [], llm) == []
    assert llm.chamadas == []


def test_schema_estrito_exige_todos_os_campos():
    props = SCHEMA["schema"]["properties"]["atos"]["items"]
    assert set(props["required"]) == set(props["properties"])
    assert SCHEMA["strict"] is True


def test_nao_e_desligamento_e_descartado():
    llm = llm_fixo([{"atos": [item(), item(tipo="NAO_E_DESLIGAMENTO", nome="Luísa", motivo="substituição em grupo de trabalho")]}])
    assert [a.nome for a in extrair_atos({1: "x"}, [], llm)] == ["Fulano de Tal"]
