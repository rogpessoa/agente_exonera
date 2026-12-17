"""D+30: arquiva e-mail e Drive de quem foi desligado e exclui a conta Google.

Para cada desligamento PROCESSADO há pelo menos N dias (padrão 30):
- sem conta Google suspensa pelo robô → ENCERRADO (nada a arquivar);
- conta já não existe → ENCERRADO;
- conta ATIVA → MANTIDO: a equipe reativou a pedido da pessoa (ex.: foi renomeada),
  e o robô não exclui;
- conta suspensa → arquiva e exclui, em etapas que continuam na próxima execução
  se o tempo acabar ou algo falhar:
    EMAIL:   reativa a conta por instantes (a senha já é aleatória desde o D0),
             copia as mensagens para a conta de arquivo, com um marcador por pessoa;
    DRIVE:   conta os arquivos da pessoa, transfere o Drive para a conta de arquivo
             e move a pasta para o drive compartilhado do ano. O Google pode levar
             alguns minutos para mostrar a pasta depois da transferência: se ela não
             aparecer, a conta é excluída mesmo assim (os arquivos já são da conta de
             arquivo) e a pasta é organizada numa execução seguinte;
    EXCLUIR: confere se nenhuma mensagem ficou para trás e exclui a conta.
  Ao sair de qualquer etapa sem excluir, a conta volta a ficar suspensa.
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

log = logging.getLogger(__name__)

from .registro import PASTA_PENDENTE

EMAIL, DRIVE, EXCLUIR = "EMAIL", "DRIVE", "EXCLUIR"
ESPERA_PASTA = (12, 10)        # tentativas × segundos esperando a pasta transferida aparecer
DIAS_PROCURANDO_PASTA = 7


def _foi_suspensa_pelo_robo(linha) -> bool:
    acao = linha["acao_google"] or ""
    return bool(linha["email_google"]) and (acao.endswith(": suspensa") or acao.endswith(": já estava suspensa"))


def _nome_marcador(linha, prefixo: str) -> str:
    data = (linha["processado_em"] or "")[:10]
    ano = data[:4] or str(date.today().year)
    secretaria = (linha["secretaria"] or "").replace("/", "-").strip()
    nome = linha["nome"].replace("/", "-").strip()
    return f"{prefixo}/{ano}/{data} – {nome}" + (f" – {secretaria}" if secretaria else "")


def _nome_pasta(linha) -> str:
    data = (linha["processado_em"] or "")[:10]
    partes = [p for p in (data, linha["nome"], linha["secretaria"] or "") if p]
    return " – ".join(partes) + f" ({linha['email_google']})"


class Prazo:
    def __init__(self, minutos: float):
        self.fim = time.monotonic() + minutos * 60

    def acabou(self) -> bool:
        return time.monotonic() >= self.fim


def _copiar_email(arq, reg, linha, prazo: Prazo, prefixo_marcador: str) -> bool:
    """Copia o que falta. True quando todas as mensagens estão na conta de arquivo."""
    email = linha["email_google"]
    gmail = arq.gmail_da_pessoa(email)
    ids = arq.ids_das_mensagens(gmail)
    feitas = reg.mensagens_copiadas(email)
    faltam = [i for i in ids if i not in feitas]
    marcador = arq.marcador(_nome_marcador(linha, prefixo_marcador)) if faltam else None
    for msg_id in faltam:
        if prazo.acabou():
            break
        arq.copiar_mensagem(gmail, msg_id, marcador)
        reg.marcar_copiada(email, msg_id)
    copiadas = len(reg.mensagens_copiadas(email) & set(ids))
    reg.atualizar(linha["chave"], arquivo_email=f"{copiadas} de {len(ids)} mensagens copiadas para "
                                               f"{arq.conta_arquivo} (marcador {_nome_marcador(linha, prefixo_marcador)})")
    return copiadas == len(ids)


def _ano(linha) -> int:
    return int((linha["processado_em"] or str(date.today().year))[:4])


def _guardar_pasta(arq, linha, prazo: Prazo, qtd) -> str:
    """Organiza a pasta transferida; se ainda não apareceu, devolve o texto de pendência."""
    tentativas, intervalo = ESPERA_PASTA
    for i in range(tentativas):
        resultado = arq.guardar_pasta_transferida(linha["email_google"], _nome_pasta(linha), _ano(linha))
        if resultado:
            return resultado
        if i + 1 < tentativas and not prazo.acabou():
            time.sleep(intervalo)
    arquivos = f"{qtd} arquivo(s) transferido(s)" if qtd else "Drive transferido"
    return f"{PASTA_PENDENTE} aparecer em {arq.conta_arquivo} ({arquivos})"


def organizar_pastas_pendentes(arq, reg, hoje: date, prazo: Prazo) -> list[str]:
    """Tenta de novo mover as pastas que ainda não tinham aparecido. Devolve os erros."""
    erros = []
    for linha in reg.pastas_pendentes():
        if prazo.acabou():
            break
        email = linha["email_google"]
        try:
            resultado = arq.guardar_pasta_transferida(email, _nome_pasta(linha), _ano(linha))
            if resultado:
                reg.atualizar(linha["chave"], arquivo_drive=resultado)
                log.info("D+30: %s: %s", email, resultado)
                continue
            desde = date.fromisoformat((linha["excluido_em"] or hoje.isoformat())[:10])
            if (hoje - desde).days >= DIAS_PROCURANDO_PASTA:
                aviso = (f"pasta transferida não encontrada em {arq.conta_arquivo}; "
                         f"procurar no Meu Drive por \"{email}\"")
                reg.atualizar(linha["chave"], arquivo_drive=aviso)
                erros.append(f"D+30 {email}: {aviso}")
        except Exception as exc:
            log.exception("D+30: falha ao organizar a pasta de %s", email)
            erros.append(f"D+30 {email}: pasta do Drive: {str(exc)[:200]}")
    return erros


def arquivar_um(arq, reg, linha, prazo: Prazo, cfg, simular: bool) -> str:
    """Avança o D+30 de uma pessoa. Devolve uma linha de log."""
    chave, email = linha["chave"], linha["email_google"]
    if not _foi_suspensa_pelo_robo(linha):
        if not simular:
            reg.atualizar(chave, status="ENCERRADO")
        return f"{linha['nome']}: sem conta Google suspensa pelo robô; nada a arquivar"

    usuario = arq.usuario(email)
    if usuario is None:
        if not simular:
            reg.atualizar(chave, status="ENCERRADO", arquivo_email="conta já não existia no D+30")
        return f"{email}: conta já não existe"
    if usuario.get("isAdmin"):
        if not simular:
            reg.atualizar(chave, status="MANTIDO", arquivo_email="conta virou administradora; não excluída")
        return f"{email}: é admin, mantida"
    if not usuario.get("suspended") and not linha["arquivo_etapa"]:
        if not simular:
            reg.atualizar(chave, status="MANTIDO",
                          arquivo_email="conta reativada pela equipe antes do D+30; não excluída")
        return f"{email}: conta ativa (reativada pela equipe), mantida"
    if simular:
        return f"{email}: seria arquivada (e-mail + Drive) e excluída"

    etapa = linha["arquivo_etapa"] or EMAIL
    reativada = False
    try:
        if etapa == EMAIL:
            reg.atualizar(chave, arquivo_etapa=EMAIL)
            if usuario.get("suspended"):
                arq.definir_suspensa(email, False)
                reativada = True
            if not _copiar_email(arq, reg, linha, prazo, cfg.arquivo_marcador):
                return f"{email}: cópia do e-mail continua na próxima execução"
            etapa = DRIVE
            reg.atualizar(chave, arquivo_etapa=DRIVE)

        if etapa == DRIVE:
            transferencia = reg.db.execute("SELECT arquivo_transferencia FROM desligamentos WHERE chave=?",
                                           (chave,)).fetchone()[0]
            if not transferencia:
                if not reativada and arq.usuario(email).get("suspended"):
                    arq.definir_suspensa(email, False)
                    reativada = True
                qtd = arq.arquivos_no_drive(email)
                reg.atualizar(chave, arquivo_drive_qtd=qtd)
                transferencia = arq.iniciar_transferencia_drive(email)
                reg.atualizar(chave, arquivo_transferencia=transferencia)
            situacao = arq.situacao_transferencia(transferencia)
            if situacao == "failed":
                reg.atualizar(chave, arquivo_transferencia=None)
                return f"{email}: transferência do Drive falhou; será refeita na próxima execução"
            if situacao != "completed":
                return f"{email}: transferência do Drive em andamento ({situacao})"
            qtd = reg.db.execute("SELECT arquivo_drive_qtd FROM desligamentos WHERE chave=?", (chave,)).fetchone()[0]
            if qtd == 0:
                reg.atualizar(chave, arquivo_drive="sem arquivos no Drive")
            else:
                reg.atualizar(chave, arquivo_drive=_guardar_pasta(arq, linha, prazo, qtd))
            etapa = EXCLUIR
            reg.atualizar(chave, arquivo_etapa=EXCLUIR)

        if etapa == EXCLUIR:
            # confere de novo: podem ter chegado mensagens enquanto a conta esteve reativada
            if not reativada and arq.usuario(email).get("suspended"):
                arq.definir_suspensa(email, False)
                reativada = True
            if not _copiar_email(arq, reg, linha, prazo, cfg.arquivo_marcador):
                return f"{email}: faltam mensagens novas para copiar; exclusão na próxima execução"
            arq.excluir(email)
            reativada = False
            reg.atualizar(chave, status="EXCLUIDO", arquivo_etapa=None, excluido_em=datetime.now().isoformat(timespec="seconds"))
            return f"{email}: arquivada e excluída"
    finally:
        if reativada:
            try:
                arq.definir_suspensa(email, True)
            except Exception:
                log.exception("%s: falha ao suspender de novo — verificar manualmente", email)
    return f"{email}: etapa {etapa}"


def arquivar(arq, reg, hoje: date, cfg, simular: bool) -> list[str]:
    """Processa todos os desligamentos vencidos. Devolve os erros."""
    limite = hoje - timedelta(days=cfg.dias_ate_exclusao)
    prazo = Prazo(cfg.arquivo_tempo_max_min)
    erros = []
    if arq is not None and not simular:
        erros += organizar_pastas_pendentes(arq, reg, hoje, prazo)
    linhas = reg.para_arquivar(limite)
    if not linhas:
        return erros
    for linha in linhas:
        if prazo.acabou():
            log.info("D+30: tempo da execução esgotado; continua na próxima.")
            break
        if arq is None and _foi_suspensa_pelo_robo(linha):
            continue  # arquivamento não configurado: espera
        try:
            log.info("D+30: %s", arquivar_um(arq, reg, linha, prazo, cfg, simular))
        except Exception as exc:
            log.exception("D+30: falha com %s", linha["email_google"])
            erros.append(f"D+30 {linha['email_google']}: {str(exc)[:200]}")
    return erros
