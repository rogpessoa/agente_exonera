"""Registro de Desligamentos (SQLite), com espelho opcional no Google Sheets.

Estados de um desligamento:
- AGENDADO: a data de efeito ainda não chegou (comum nos estagiários).
- DETECTADO: desligamento valendo, ainda sem as ações automáticas.
- PROCESSADO: ações do dia 0 feitas (conta Google suspensa, usuário do GLPI
  desativado, usuário do Cetizap excluído, chamado aberto no GLPI).
- EXCLUIDO: no D+30, e-mail e Drive arquivados e conta Google excluída.
- MANTIDO: no D+30 a conta estava reativada (a equipe atendeu um pedido): não é excluída.
- ENCERRADO: no D+30 não havia conta Google para arquivar (ou ela já não existia).

Regra combinada com a equipe: todo exonerado é desligado, inclusive quem é
renomeado para outro cargo. Se a pessoa continuar na Prefeitura e precisar dos
acessos de volta, ela pede por chamado.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime

ESTADOS = ("AGENDADO", "DETECTADO", "PROCESSADO", "EXCLUIDO", "MANTIDO", "ENCERRADO")
ESTADOS_FINAIS_AVISADOS = ("EXCLUIDO", "MANTIDO")

COLUNAS_PLANILHA = [
    ("status", "Status"), ("fonte", "Fonte"), ("tipo", "Tipo"), ("motivo", "Motivo"), ("nome", "Nome"),
    ("matricula", "Matrícula"), ("cargo", "Cargo"), ("secretaria", "Secretaria"),
    ("ato", "Ato"), ("data_publicacao", "Publicação"), ("data_efeito", "Data de efeito"),
    ("chamado_glpi", "Chamado GLPI"), ("email_google", "E-mail Google"), ("acao_google", "Google"),
    ("acao_glpi", "Usuário GLPI"), ("acao_cetizap", "Cetizap"), ("processado_em", "Processado em"),
    ("arquivo_email", "E-mail arquivado"), ("arquivo_drive", "Drive arquivado"), ("excluido_em", "Conta excluída em"),
    ("edicao", "Edição DOM"), ("link", "Link"), ("trecho", "Trecho do ato"),
    ("criado_em", "Registrado em"), ("atualizado_em", "Atualizado em"), ("chave", "Chave"),
]

ESQUEMA = """
CREATE TABLE IF NOT EXISTS desligamentos (
    chave TEXT PRIMARY KEY,
    fonte TEXT NOT NULL,
    tipo TEXT NOT NULL,
    nome TEXT NOT NULL,
    nome_norm TEXT NOT NULL,
    cargo TEXT, secretaria TEXT, ato TEXT, matricula TEXT,
    data_publicacao TEXT, data_efeito TEXT,
    edicao TEXT, link TEXT, trecho TEXT,
    status TEXT NOT NULL,
    motivo TEXT,
    status_notificado TEXT,
    email_google TEXT, acao_google TEXT, acao_glpi TEXT, acao_cetizap TEXT,
    chamado_glpi INTEGER, processado_em TEXT,
    arquivo_etapa TEXT, arquivo_transferencia TEXT, arquivo_email TEXT, arquivo_drive TEXT, excluido_em TEXT,
    criado_em TEXT NOT NULL, atualizado_em TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_deslig_nome ON desligamentos(nome_norm);
CREATE TABLE IF NOT EXISTS edicoes (
    codigo TEXT PRIMARY KEY,
    numero TEXT, data TEXT,
    processado_em TEXT NOT NULL,
    desligamentos INTEGER
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS copias (email TEXT NOT NULL, mensagem TEXT NOT NULL, PRIMARY KEY (email, mensagem));
"""


COLUNAS_NOVAS = [
    ("motivo", "TEXT"), ("email_google", "TEXT"), ("acao_google", "TEXT"), ("acao_glpi", "TEXT"),
    ("acao_cetizap", "TEXT"), ("chamado_glpi", "INTEGER"), ("processado_em", "TEXT"),
    ("arquivo_etapa", "TEXT"), ("arquivo_transferencia", "TEXT"), ("arquivo_email", "TEXT"),
    ("arquivo_drive", "TEXT"), ("excluido_em", "TEXT"), ("arquivo_drive_qtd", "INTEGER"),
]


PASTA_PENDENTE = "aguardando a pasta"


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _iso(d) -> str | None:
    return d.isoformat() if isinstance(d, date) else d


class Registro:
    def __init__(self, caminho: str):
        self.db = sqlite3.connect(caminho)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(ESQUEMA)
        colunas = {c["name"] for c in self.db.execute("PRAGMA table_info(desligamentos)")}
        for coluna, tipo in COLUNAS_NOVAS:  # registros criados antes dessas colunas existirem
            if coluna not in colunas:
                self.db.execute(f"ALTER TABLE desligamentos ADD COLUMN {coluna} {tipo}")

    def fechar(self):
        self.db.commit()
        self.db.close()

    # ---- meta ---------------------------------------------------------
    def meta(self, chave: str, padrao: str | None = None) -> str | None:
        linha = self.db.execute("SELECT v FROM meta WHERE k=?", (chave,)).fetchone()
        return linha["v"] if linha else padrao

    def definir_meta(self, chave: str, valor: str):
        self.db.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (chave, valor))
        self.db.commit()

    def data_meta(self, chave: str, padrao: date) -> date:
        """Lê uma data guardada; na primeira execução grava `padrao` e devolve ele."""
        valor = self.meta(chave)
        if valor:
            return date.fromisoformat(valor)
        self.definir_meta(chave, padrao.isoformat())
        return padrao

    # ---- edições ------------------------------------------------------
    def edicao_processada(self, codigo: str) -> bool:
        return self.db.execute("SELECT 1 FROM edicoes WHERE codigo=?", (codigo,)).fetchone() is not None

    def marcar_edicao(self, codigo: str, numero: str, data_ed, desligamentos: int):
        self.db.execute(
            "INSERT OR REPLACE INTO edicoes(codigo, numero, data, processado_em, desligamentos) VALUES (?,?,?,?,?)",
            (codigo, numero, _iso(data_ed), _agora(), desligamentos),
        )
        self.db.commit()

    # ---- desligamentos -----------------------------------------------
    def adicionar_desligamento(self, *, chave, fonte, tipo, nome, nome_norm, hoje: date,
                               cargo=None, secretaria=None, ato=None, matricula=None,
                               data_publicacao=None, data_efeito=None, edicao=None,
                               link=None, trecho=None, motivo=None) -> bool:
        """Insere se ainda não existe. Devolve True quando é novo."""
        efeito = data_efeito if isinstance(data_efeito, date) else None
        status = "AGENDADO" if efeito and efeito > hoje else "DETECTADO"
        agora = _agora()
        cur = self.db.execute(
            """INSERT OR IGNORE INTO desligamentos
               (chave,fonte,tipo,nome,nome_norm,cargo,secretaria,ato,matricula,data_publicacao,data_efeito,
                edicao,link,trecho,motivo,status,criado_em,atualizado_em)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (chave, fonte, tipo, nome, nome_norm, cargo, secretaria, ato, matricula,
             _iso(data_publicacao), _iso(data_efeito), edicao, link, trecho, motivo, status, agora, agora),
        )
        self.db.commit()
        return cur.rowcount == 1

    def ativar_agendados(self, hoje: date) -> int:
        cur = self.db.execute(
            "UPDATE desligamentos SET status='DETECTADO', atualizado_em=? WHERE status='AGENDADO' AND data_efeito<=?",
            (_agora(), hoje.isoformat()),
        )
        self.db.commit()
        return cur.rowcount

    # ---- ações do dia 0 ----------------------------------------------
    def para_desligar(self) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT * FROM desligamentos WHERE status='DETECTADO' ORDER BY fonte, secretaria, nome"
        ).fetchall()

    def marcar_processado(self, chave: str, *, email_google: str, acao_google: str, acao_glpi: str,
                          acao_cetizap: str):
        agora = _agora()
        self.db.execute(
            """UPDATE desligamentos SET status='PROCESSADO', email_google=?, acao_google=?, acao_glpi=?,
               acao_cetizap=?, processado_em=?, atualizado_em=? WHERE chave=?""",
            (email_google or None, acao_google, acao_glpi, acao_cetizap, agora, agora, chave),
        )
        self.db.commit()

    def sem_chamado(self) -> list[sqlite3.Row]:
        """Já processados que ainda não entraram em nenhum chamado (ex.: o GLPI estava fora do ar)."""
        return self.db.execute(
            """SELECT * FROM desligamentos WHERE status='PROCESSADO' AND chamado_glpi IS NULL
               ORDER BY fonte, secretaria, nome"""
        ).fetchall()

    def definir_chamado(self, chaves: list[str], chamado: int):
        for chave in chaves:
            self.db.execute("UPDATE desligamentos SET chamado_glpi=?, atualizado_em=? WHERE chave=?",
                            (chamado, _agora(), chave))
        self.db.commit()

    # ---- D+30 -----------------------------------------------------------
    def para_arquivar(self, processados_ate: date) -> list[sqlite3.Row]:
        """Processados há pelo menos N dias (processado_em <= data limite) e ainda não finalizados."""
        return self.db.execute(
            """SELECT * FROM desligamentos WHERE status='PROCESSADO' AND substr(processado_em, 1, 10) <= ?
               ORDER BY processado_em""",
            (processados_ate.isoformat(),),
        ).fetchall()

    def pastas_pendentes(self) -> list[sqlite3.Row]:
        """Excluídos cuja pasta do Drive ainda não apareceu na conta de arquivo."""
        return self.db.execute("SELECT * FROM desligamentos WHERE arquivo_drive LIKE ? ORDER BY excluido_em",
                               (PASTA_PENDENTE + "%",)).fetchall()

    def atualizar(self, chave: str, **campos):
        permitidos = {"status", "arquivo_etapa", "arquivo_transferencia", "arquivo_email", "arquivo_drive",
                      "excluido_em", "arquivo_drive_qtd"}
        assert set(campos) <= permitidos, campos
        sets = ", ".join(f"{c}=?" for c in campos)
        self.db.execute(f"UPDATE desligamentos SET {sets}, atualizado_em=? WHERE chave=?",
                        (*campos.values(), _agora(), chave))
        self.db.commit()

    def mensagens_copiadas(self, email: str) -> set[str]:
        return {r["mensagem"] for r in self.db.execute("SELECT mensagem FROM copias WHERE email=?", (email,))}

    def marcar_copiada(self, email: str, mensagem: str):
        self.db.execute("INSERT OR IGNORE INTO copias VALUES (?,?)", (email, mensagem))
        self.db.commit()

    # ---- notificação --------------------------------------------------
    def pendentes_de_aviso(self) -> list[sqlite3.Row]:
        """O que mudou e ainda não foi avisado no Cetizap: novos desligamentos e resultados do D+30."""
        return self.db.execute(
            """SELECT * FROM desligamentos
               WHERE (status IN ('DETECTADO','PROCESSADO') AND status_notificado IS NULL)
                  OR (status IN ('EXCLUIDO','MANTIDO') AND (status_notificado IS NULL OR status_notificado != status))
               ORDER BY fonte, secretaria, nome"""
        ).fetchall()

    def marcar_avisados(self, chaves: list[str]):
        for chave in chaves:
            self.db.execute("UPDATE desligamentos SET status_notificado=status WHERE chave=?", (chave,))
        self.db.commit()

    # ---- exportação ---------------------------------------------------
    def todas_as_linhas(self) -> list[sqlite3.Row]:
        return self.db.execute(
            """SELECT * FROM desligamentos
               ORDER BY CASE status WHEN 'AGENDADO' THEN 1 ELSE 0 END,
                        CASE WHEN status != 'AGENDADO' THEN COALESCE(data_efeito, data_publicacao) END DESC,
                        COALESCE(data_efeito, data_publicacao), nome"""
        ).fetchall()


def exportar_para_planilha(registro: Registro, servico_sheets, planilha_id: str, aba: str):
    """Reescreve a aba do espelho com o conteúdo atual do registro (somente leitura para a equipe)."""
    linhas = [[titulo for _, titulo in COLUNAS_PLANILHA]]
    for r in registro.todas_as_linhas():
        linhas.append([r[campo] if r[campo] is not None else "" for campo, _ in COLUNAS_PLANILHA])
    valores = servico_sheets.spreadsheets().values()
    valores.clear(spreadsheetId=planilha_id, range=f"'{aba}'").execute()
    valores.update(
        spreadsheetId=planilha_id, range=f"'{aba}'!A1",
        valueInputOption="RAW", body={"values": linhas},
    ).execute()
