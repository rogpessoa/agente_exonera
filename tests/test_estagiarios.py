from datetime import date, datetime

import pytest

from exonera.estagiarios import filtrar_a_partir_do_corte, interpretar_linhas

CABECALHO = ["", "DATA FINAL", "DESLIGAMENTO", "DIAS DE RECESSO A USUFRUIR", "MATRÍCULA",
             "NOME DO ESTAGIÁRIO(A) ", "CH", "PODE ADITIVAR?", "CVT", "NÚMERO DO CVT",
             "COTA DA SECRETARIA:", "SECRETARIA - SETOR", "NÍVEL", "CURSO"]


def linha(deslig, matricula, nome="ESTAGIARIA TESTE", secretaria="SMS", curso="FARMÁCIA"):
    return [None, None, deslig, None, matricula, nome, "20h", "SIM", "SIM", "000",
            secretaria, f"{secretaria} - SETOR", "GRADUAÇÃO", curso]


def test_le_datas_de_varios_formatos():
    linhas = [CABECALHO,
              linha(datetime(2026, 11, 30), 310158.0),        # xlsx (openpyxl)
              linha(46356, 310159),                           # serial do Sheets = 30/11/2026
              linha("27/11/2026", "307925"),
              [None] * 5,                                     # linha vazia
              linha(None, 310160),                            # sem data -> ignorada
              linha(datetime(2026, 11, 30), None)]            # sem matrícula -> ignorada
    ds = interpretar_linhas(linhas)
    assert [(d.matricula, d.data_desligamento) for d in ds] == [
        ("310158", date(2026, 11, 30)), ("310159", date(2026, 11, 30)), ("307925", date(2026, 11, 27))]
    assert ds[0].secretaria == "SMS" and ds[0].curso == "FARMÁCIA"
    assert ds[0].chave == "EST|310158|2026-11-30"
    assert ds[0].linha == 2


def test_corte_remove_historico():
    ds = interpretar_linhas([CABECALHO, linha(datetime(2024, 1, 1), 1), linha(datetime(2026, 12, 7), 2)])
    assert [d.matricula for d in filtrar_a_partir_do_corte(ds, date(2026, 12, 7))] == ["2"]


def test_cabecalho_pode_estar_abaixo_de_um_titulo():
    ds = interpretar_linhas([["CONTROLE DE DESLIGADOS"], [], CABECALHO, linha(datetime(2026, 12, 1), 5)])
    assert ds[0].linha == 4


def test_sem_cabecalho_da_erro():
    with pytest.raises(ValueError):
        interpretar_linhas([["A", "B"], [1, 2]])


def test_le_xlsx_em_bytes(tmp_path):
    import openpyxl

    from exonera.estagiarios import ler_xlsx

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DESLIGADOS"
    ws.append(CABECALHO)
    ws.append(linha(datetime(2026, 12, 1), 310158))
    caminho = tmp_path / "p.xlsx"
    wb.save(caminho)
    ds = interpretar_linhas(ler_xlsx(caminho.read_bytes(), "DESLIGADOS"))
    assert ds[0].matricula == "310158" and ds[0].data_desligamento == date(2026, 12, 1)


def test_planilha_do_drive_escolhe_api_pelo_tipo(monkeypatch):
    from exonera import estagiarios, google_api

    monkeypatch.setattr(google_api, "servico_drive", lambda *a: "drive")
    monkeypatch.setattr(google_api, "servico_sheets", lambda *a: "sheets")
    monkeypatch.setattr(google_api, "baixar_arquivo", lambda drive, i: b"xlsx")
    monkeypatch.setattr(estagiarios, "ler_xlsx", lambda origem, aba: ["via xlsx", origem])
    monkeypatch.setattr(estagiarios, "ler_planilha_google", lambda s, i, aba: ["via sheets", s])

    monkeypatch.setattr(google_api, "tipo_do_arquivo", lambda d, i: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert estagiarios.ler_planilha_do_drive("c.json", "", "ID", "DESLIGADOS") == ["via xlsx", b"xlsx"]
    monkeypatch.setattr(google_api, "tipo_do_arquivo", lambda d, i: google_api.MIME_PLANILHA_GOOGLE)
    assert estagiarios.ler_planilha_do_drive("c.json", "", "ID", "DESLIGADOS") == ["via sheets", "sheets"]
