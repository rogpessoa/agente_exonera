from datetime import date
from pathlib import Path

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

from exonera.dom import extrair_texto, listar_edicoes, paginas_para_ler, total_de_paginas

HTML = (Path(__file__).parent / "fixtures" / "dom_home.html").read_text(encoding="utf-8")


def pdf_de_teste(paginas: list[str]) -> bytes:
    doc = pymupdf.open()
    for texto in paginas:
        doc.new_page().insert_text((50, 72), texto)
    dados = doc.tobytes()
    doc.close()
    return dados


def test_lista_edicoes_com_codigo_data_e_atos():
    eds = listar_edicoes(HTML)
    assert [e.codigo for e in eds] == ["7NQ0rpVE", "1NZP0gjq"]
    ed = eds[0]
    assert ed.numero == "4.366"
    assert ed.data == date(2026, 12, 4)
    assert len(ed.atos) == 4
    assert [a.pagina for a in ed.atos_de_pessoal] == [2, 2, 4]
    assert ed.url_pdf("https://dom.pmvc.ba.gov.br") == "https://dom.pmvc.ba.gov.br/diarios/baixar/7NQ0rpVE"


def test_edicao_sem_decretos_nao_tem_atos_de_pessoal():
    ed = listar_edicoes(HTML)[1]
    assert ed.atos and not ed.atos_de_pessoal


def test_paginas_inclui_a_seguinte_e_respeita_o_total():
    ed = listar_edicoes(HTML)[0]
    assert paginas_para_ler(ed, 10) == [2, 3, 4, 5]
    assert paginas_para_ler(ed, 4) == [2, 3, 4]


def test_sem_lista_de_atos_le_o_pdf_inteiro():
    ed = listar_edicoes(HTML)[0]
    ed.atos = []
    assert paginas_para_ler(ed, 3) == [1, 2, 3]


def test_extrai_texto_so_das_paginas_pedidas():
    pdf = pdf_de_teste(["capa", "DECRETO 24.572 exonera FULANO", "anexo"])
    assert total_de_paginas(pdf) == 3
    textos = extrair_texto(pdf, [2, 9])
    assert list(textos) == [2]
    assert "FULANO" in textos[2]
