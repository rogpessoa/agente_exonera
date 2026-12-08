"""Radar de Desligamentos — fase 1 (modo sombra).

Roda uma vez por dia (cron). Em cada execução:
1. lê as edições novas do Diário Oficial e extrai exonerações e rescisões de contrato;
2. lê a aba DESLIGADOS da planilha do núcleo de estágio;
3. grava tudo no Registro de Desligamentos;
4. desliga cada pessoa: suspende a conta Google, desativa o usuário do GLPI e
   exclui o usuário do Cetizap (só quando acha UMA conta que bate com certeza);
5. abre um chamado único no GLPI com todos os desligados do dia (texto tradicional);
6. D+30: copia o e-mail para a conta de arquivo, move o Drive para o drive
   compartilhado do ano e exclui a conta Google (se a equipe não a reativou);
7. avisa no Cetizap e atualiza o espelho do registro no Google Sheets.

Com ACOES_MODO=simular (padrão) ou --dry-run, os sistemas são consultados mas
nada é alterado e nenhum chamado é aberto: o robô só mostra o que faria.
O D+30 tem uma chave própria, EXCLUSAO_MODO (também "simular" por padrão).

Uso:
    python bot_exonera.py               # execução normal
    python bot_exonera.py --dry-run     # simula: consulta tudo, não altera nada, não envia WhatsApp
    python bot_exonera.py --dry-run --xlsx planilha.xlsx --sem-dom --hoje 2026-11-27
"""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys
import tempfile
from datetime import date

from exonera import config as configuracao
from exonera.dom import ClienteDOM, extrair_texto, listar_edicoes, paginas_para_ler, total_de_paginas
from exonera.estagiarios import filtrar_a_partir_do_corte, interpretar_linhas, ler_planilha_do_drive, ler_xlsx
from exonera.extrator import extrair_atos, llm_openai
from exonera.arquivar import arquivar
from exonera.desligar import (Sistemas, desligar, item_do_registro, montar_chamado, registrar_chamado,
                              resumo_acoes)
from exonera.notificacao import enviar_whatsapp, montar_mensagem
from exonera.registro import Registro, exportar_para_planilha

log = logging.getLogger("radar")


def processar_dom(cfg, reg: Registro, hoje: date, html: str | None = None, llm=None) -> tuple[list[str], list[str]]:
    """Devolve (edições lidas, erros)."""
    cliente = ClienteDOM(cfg.dom_url, cfg.dom_verificar_ssl)
    edicoes = listar_edicoes(html if html is not None else cliente.pagina_inicial())
    if not edicoes:
        return [], ["Diário Oficial: nenhuma edição encontrada na página (o site mudou?)"]

    inicio = cfg.dom_data_inicio or reg.data_meta("dom_data_inicio", hoje)
    lidas, erros = [], []
    for ed in reversed(edicoes):  # da mais antiga para a mais nova
        if ed.data and ed.data < inicio:
            continue
        if reg.edicao_processada(ed.codigo):
            continue
        try:
            atos = []
            if ed.atos and not ed.atos_de_pessoal:
                log.info("Edição %s sem decretos/portarias.", ed.numero)
            else:
                pdf = cliente.baixar_pdf(ed)
                paginas = paginas_para_ler(ed, total_de_paginas(pdf))
                log.info("Edição %s: lendo páginas %s", ed.numero, paginas)
                if llm is None:
                    llm = llm_openai(cfg.openai_api_key, cfg.openai_model)
                atos = extrair_atos(extrair_texto(pdf, paginas), [a.titulo for a in ed.atos_de_pessoal], llm)
        except Exception as exc:  # uma edição com problema não pode travar as outras
            log.exception("Falha na edição %s", ed.numero)
            erros.append(f"Diário Oficial, edição {ed.numero}: {exc}")
            continue

        n_desl = 0
        link = ed.url_visualizar(cfg.dom_url)
        for a in atos:
            n_desl += reg.adicionar_desligamento(
                chave=f"DOM|{ed.codigo}|{a.tipo}|{a.nome_norm}|{a.ato_norm}",
                fonte="DOM", tipo=a.tipo, nome=a.nome, nome_norm=a.nome_norm, hoje=hoje,
                cargo=a.cargo, secretaria=a.secretaria, ato=a.ato, matricula=a.matricula,
                data_publicacao=ed.data or hoje, data_efeito=a.data_efeito,
                edicao=ed.numero, link=link, trecho=a.trecho, motivo=a.motivo,
            )
        reg.marcar_edicao(ed.codigo, ed.numero, ed.data, n_desl)
        log.info("Edição %s: %d desligamento(s).", ed.numero, n_desl)
        lidas.append(ed.numero)
    return lidas, erros


def processar_estagio(cfg, reg: Registro, hoje: date, xlsx: str = "") -> int:
    """Devolve quantos desligamentos novos entraram no registro."""
    caminho = xlsx or cfg.estagio_xlsx
    if caminho:
        linhas = ler_xlsx(caminho, cfg.estagio_aba)
    elif cfg.estagio_planilha_id:
        linhas = ler_planilha_do_drive(cfg.google_credenciais, cfg.google_impersonar,
                                       cfg.estagio_planilha_id, cfg.estagio_aba)
    else:
        log.info("Planilha de estágio não configurada; pulando.")
        return 0

    corte = cfg.estagio_data_corte or reg.data_meta("estagio_data_corte", hoje)
    novos = 0
    for d in filtrar_a_partir_do_corte(interpretar_linhas(linhas), corte):
        novos += reg.adicionar_desligamento(
            chave=d.chave, fonte="ESTAGIO", tipo="ESTAGIO", nome=d.nome, nome_norm=d.nome_norm, hoje=hoje,
            cargo=f"Estagiário(a) — {d.curso}" if d.curso else "Estagiário(a)",
            secretaria=d.secretaria or d.setor or None, matricula=d.matricula,
            data_efeito=d.data_desligamento,
        )
    log.info("Estagiários: %d desligamento(s) novo(s) a partir de %s.", novos, corte)
    return novos


def _erro_curto(exc) -> str:
    """Mensagem de erro curta para o chamado e o WhatsApp (o detalhe completo fica no log)."""
    resp = getattr(exc, "resp", None)
    if resp is not None and hasattr(exc, "reason"):  # googleapiclient HttpError
        return f"HTTP {resp.status} — {exc.reason}"[:160]
    return str(exc).replace("\n", " ")[:160]


def conectar_sistemas(cfg) -> Sistemas:
    """Conecta nos sistemas configurados e carrega as contas uma vez. Falha num sistema não para os outros."""
    sis = Sistemas()
    if cfg.google_acoes and cfg.google_credenciais:
        try:
            from exonera.google_api import servico_diretorio
            from exonera.sistemas.google_contas import GoogleContas
            protegidas = set(cfg.contas_protegidas) | ({cfg.arquivo_conta} if cfg.arquivo_conta else set())
            google = GoogleContas(servico_diretorio(cfg.google_credenciais), cfg.google_dominio, protegidas)
            google.contas()
            sis.google = google
        except Exception as exc:
            log.exception("Google: falha ao conectar")
            sis.erros["google"] = f"erro ao conectar no Google: {_erro_curto(exc)}"
    if cfg.glpi_api_url:
        try:
            from exonera.sistemas.glpi import ClienteGLPI
            glpi = ClienteGLPI(cfg.glpi_api_url, cfg.glpi_app_token, cfg.glpi_user_token, cfg.glpi_verificar_ssl)
            glpi.abrir()
            glpi.usuarios_ativos()
            sis.glpi = glpi
        except Exception as exc:
            log.exception("GLPI: falha ao conectar")
            sis.erros["glpi"] = f"erro ao conectar no GLPI: {_erro_curto(exc)}"
    if cfg.cetizap_api_url:
        try:
            from exonera.sistemas.cetizap import ClienteCetizap
            cetizap = ClienteCetizap(cfg.cetizap_api_url, cfg.cetizap_email, cfg.cetizap_senha,
                                     cfg.cetizap_verificar_ssl)
            cetizap.entrar()
            cetizap.usuarios()
            sis.cetizap = cetizap
        except Exception as exc:
            log.exception("Cetizap: falha ao conectar")
            sis.erros["cetizap"] = f"erro ao conectar no Cetizap: {_erro_curto(exc)}"
    return sis


def processar_desligamentos(cfg, reg: Registro, hoje: date, simular: bool, sis: Sistemas | None = None) -> list[str]:
    """Ações do dia 0 + chamado do dia. Devolve a lista de erros."""
    linhas = reg.para_desligar()
    pendentes_chamado = reg.sem_chamado()
    if not linhas and not pendentes_chamado:
        return []

    erros = []
    sis = sis or conectar_sistemas(cfg)
    erros += list(sis.erros.values())
    try:
        if simular:
            itens = desligar(linhas, sis, simular=True)
            if itens:
                print("\n----- SIMULAÇÃO: nada foi alterado. O que o robô faria -----")
                print(resumo_acoes(itens))
                print("\n----- Chamado que seria aberto no GLPI -----")
                print(_html_para_texto(montar_chamado(itens, cfg.chamado_solicitante, cfg.chamado_telefone)))
                print("-" * 70)
            return erros

        def gravar(item):
            reg.marcar_processado(item.linha["chave"], email_google=item.email_google, acao_google=item.google,
                                  acao_glpi=item.glpi, acao_cetizap=item.cetizap)

        desligar(linhas, sis, simular=False, ao_terminar=gravar)

        sem_chamado = reg.sem_chamado()
        if sem_chamado and sis.glpi is not None:
            try:
                chamado = registrar_chamado(sis.glpi, reg, [item_do_registro(r) for r in sem_chamado], hoje, cfg)
                reg.definir_chamado([r["chave"] for r in sem_chamado], chamado)
                log.info("Chamado GLPI nº %s com %d desligamento(s).", chamado, len(sem_chamado))
            except Exception as exc:  # fica sem chamado e é tentado de novo na próxima execução
                log.exception("GLPI: falha ao abrir o chamado")
                erros.append(f"Chamado no GLPI: {str(exc)[:200]}")
    finally:
        if sis.glpi is not None:
            sis.glpi.fechar()
    return erros


def conectar_arquivo(cfg):
    if not (cfg.arquivo_conta and cfg.google_credenciais and cfg.google_acoes):
        return None
    from exonera import google_api
    from exonera.sistemas.arquivo_google import ArquivoGoogle
    return ArquivoGoogle(google_api.servico_diretorio(cfg.google_credenciais),
                         google_api.servico_transferencia(cfg.google_credenciais),
                         cfg.google_credenciais, cfg.arquivo_conta, cfg.arquivo_drive_prefixo)


class Trava:
    """Impede duas execuções ao mesmo tempo (o D+30 pode demorar mais que o intervalo do cron)."""

    VALIDADE_HORAS = 6

    def __init__(self, caminho: str):
        self.caminho = caminho
        self.ativa = False

    def __enter__(self):
        import time
        if os.path.exists(self.caminho):
            idade_h = (time.time() - os.path.getmtime(self.caminho)) / 3600
            if idade_h < self.VALIDADE_HORAS:
                raise SystemExit(f"Outra execução está em andamento ({self.caminho}). Saindo.")
            log.warning("Trava antiga (%.1f h) ignorada.", idade_h)
            os.remove(self.caminho)
        fd = os.open(self.caminho, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        self.ativa = True
        return self

    def __exit__(self, *exc):
        if self.ativa:
            os.remove(self.caminho)


def _html_para_texto(html: str) -> str:
    import re
    texto = re.sub(r"<br\s*/?>|</p>|</li>|<ul>", "\n", html)
    texto = re.sub(r"<li>", "  • ", texto)
    texto = re.sub(r"<[^>]+>", "", texto)
    import html as _html
    return re.sub(r"\n{3,}", "\n\n", _html.unescape(texto)).strip()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="não envia WhatsApp nem grava no registro real")
    p.add_argument("--hoje", type=date.fromisoformat, help="simula outra data (AAAA-MM-DD)")
    p.add_argument("--sem-dom", action="store_true", help="não lê o Diário Oficial")
    p.add_argument("--sem-estagio", action="store_true", help="não lê a planilha de estágio")
    p.add_argument("--xlsx", default="", help="lê a planilha de estágio de um .xlsx local")
    p.add_argument("--html", default="", help="lê a página inicial do DOM de um arquivo (testes)")
    p.add_argument("--detalhes", action="store_true",
                   help="mostra o trecho do ato que a IA usou para cada caso do Diário (para conferência)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = configuracao.carregar()
    hoje = args.hoje or date.today()

    caminho_db = cfg.registro_db
    if args.dry_run:  # trabalha numa cópia para não marcar edições/avisos de verdade
        tmp = os.path.join(tempfile.mkdtemp(), "registro-dry-run.db")
        if os.path.exists(caminho_db):
            shutil.copy(caminho_db, tmp)
        caminho_db = tmp
    trava = Trava(caminho_db + ".lock")
    trava.__enter__()
    reg = Registro(caminho_db)

    lidas, erros = [], []
    try:
        if not args.sem_dom:
            try:
                html = open(args.html, encoding="utf-8").read() if args.html else None
                lidas, erros_dom = processar_dom(cfg, reg, hoje, html)
                erros += erros_dom
            except Exception as exc:
                log.exception("Falha ao ler o Diário Oficial")
                erros.append(f"Diário Oficial: {exc}")
        if not args.sem_estagio:
            try:
                processar_estagio(cfg, reg, hoje, args.xlsx)
            except Exception as exc:
                log.exception("Falha ao ler a planilha de estágio")
                erros.append(f"Planilha de estágio: {exc}")

        ativados = reg.ativar_agendados(hoje)
        if ativados:
            log.info("%d desligamento(s) agendado(s) passaram a valer hoje.", ativados)

        simular = args.dry_run or cfg.acoes_modo != "executar"
        if simular and not args.dry_run:
            log.warning("ACOES_MODO=%s: nada será alterado nos sistemas (use ACOES_MODO=executar).", cfg.acoes_modo)
        erros += processar_desligamentos(cfg, reg, hoje, simular)

        simular_d30 = args.dry_run or cfg.exclusao_modo != "executar"
        try:
            erros += arquivar(conectar_arquivo(cfg), reg, hoje, cfg, simular_d30)
        except Exception as exc:
            log.exception("D+30: falha geral")
            erros.append(f"D+30: {str(exc)[:200]}")

        pendentes = reg.pendentes_de_aviso()
        mensagem = montar_mensagem(pendentes, lidas)
        if erros:
            resumidos = list(dict.fromkeys(e.splitlines()[0][:200] for e in erros))
            aviso = "⚠️ *Falhas nesta execução* (ver logs):\n" + "\n".join(f"• {e}" for e in resumidos)
            mensagem = f"{mensagem}\n\n{aviso}" if mensagem else f"🚨 *Radar de Desligamentos*\n\n{aviso}"

        if args.detalhes:
            print("\n----- DETALHES (Diário Oficial) -----")
            for r in pendentes:
                if r["fonte"] == "DOM":
                    print(f"\n{r['nome']} | {r['motivo'] or r['tipo']} | {r['ato']} | ed. {r['edicao']}"
                          f"\n  trecho: {r['trecho']}")

        if not mensagem:
            log.info("Nada novo para avisar.")
        elif args.dry_run or not cfg.enviar_whatsapp:
            print("\n----- MENSAGEM (não enviada) -----\n" + mensagem + "\n----------------------------------")
            if not args.dry_run:  # WhatsApp desligado: o espelho no Sheets é o canal
                reg.marcar_avisados([r["chave"] for r in pendentes])
        else:
            try:
                enviar_whatsapp(mensagem, cfg.evolution_url, cfg.evolution_instancia,
                                cfg.evolution_api_key, cfg.whatsapp_destino)
                log.info("Aviso enviado no WhatsApp.")
                reg.marcar_avisados([r["chave"] for r in pendentes])
            except Exception as exc:  # fica pendente e vai no próximo aviso
                log.exception("Falha ao enviar o WhatsApp")
                erros.append(f"WhatsApp: {exc}")

        if cfg.registro_planilha_id and not args.dry_run:
            try:
                from exonera.google_api import servico_sheets
                exportar_para_planilha(reg, servico_sheets(cfg.google_credenciais, cfg.google_impersonar),
                                       cfg.registro_planilha_id, cfg.registro_aba)
                log.info("Espelho do registro atualizado no Google Sheets.")
            except Exception as exc:
                log.exception("Falha ao atualizar o espelho no Google Sheets")
                erros.append(f"Espelho no Sheets: {exc}")
    finally:
        reg.fechar()
        trava.__exit__(None, None, None)
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main())
