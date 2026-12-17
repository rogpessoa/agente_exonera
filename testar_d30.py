"""Testa o D+30 (arquivamento e exclusão) de verdade.

1) Só conferir as permissões (não altera nada):
       python testar_d30.py

2) Rodar o processo completo numa CONTA DE TESTE descartável:
       python testar_d30.py --conta-teste teste.radar@pmvc.ba.gov.br --excluir-de-verdade

   O robô suspende a conta, copia os e-mails para a conta de arquivo (marcador
   Desligados/<ano>/...), transfere o Drive para o drive compartilhado do ano e
   EXCLUI a conta de teste. Use uma conta criada só para isso, com alguns e-mails
   e arquivos dentro. Ela pode ser restaurada no Admin console em até 20 dias.
"""

import argparse
import logging
import os
import sys
import tempfile
import time
from datetime import date, timedelta

from bot_exonera import conectar_arquivo
from exonera import config as configuracao
from exonera import google_api as g
from exonera.arquivar import arquivar
from exonera.registro import Registro


def checar(nome: str, funcao):
    try:
        detalhe = funcao()
        print(f"  OK    {nome}" + (f" — {detalhe}" if detalhe else ""))
        return True
    except Exception as exc:
        print(f"  FALHA {nome} — {str(exc)[:300]}")
        return False


def _existe(arq, email: str) -> str:
    if not arq.usuario(email):
        raise RuntimeError("a conta de arquivo não existe")
    return "ok"


def conferir_permissoes(cfg) -> bool:
    if not cfg.arquivo_conta:
        sys.exit("Preencha ARQUIVO_CONTA no .env.")
    arq = conectar_arquivo(cfg)
    print(f"Conta de arquivo: {cfg.arquivo_conta}\n")
    ok = [
        checar("Admin SDK: ler a conta de arquivo", lambda: _existe(arq, cfg.arquivo_conta)),
        checar("Transferência de dados (função de admin)", lambda: f"aplicativo Drive id {arq._app_drive()}"),
        checar("Delegação: Gmail da conta de arquivo (ler marcadores)",
               lambda: f"{len(arq._gmail_do_arquivo().users().labels().list(userId='me').execute().get('labels', []))} marcadores"),
        checar("Delegação: Gmail de leitura (gmail.readonly)",
               lambda: f"{len(arq.ids_das_mensagens(arq.gmail_da_pessoa(cfg.arquivo_conta)))} mensagens na conta de arquivo"),
        checar("Delegação: Drive da conta de arquivo",
               lambda: f"{len(arq._drive_do_arquivo().drives().list(pageSize=50).execute().get('drives', []))} drives compartilhados visíveis"),
        checar("Delegação: contar arquivos no Drive de uma conta",
               lambda: f"{arq.arquivos_no_drive(cfg.arquivo_conta)} arquivos na conta de arquivo"),
    ]
    print("\nTudo certo para o D+30." if all(ok) else "\nCorrija os itens com FALHA antes de ligar o D+30.")
    return all(ok)


def teste_completo(cfg, conta: str):
    conta = conta.strip().lower()
    if conta == cfg.arquivo_conta or conta in cfg.contas_protegidas:
        sys.exit("Essa conta é a de arquivo ou está em CONTAS_PROTEGIDAS. Use uma conta de teste.")
    diretorio = g.servico_diretorio(cfg.google_credenciais)
    usuario = diretorio.users().get(userKey=conta, fields="primaryEmail,name/fullName,isAdmin").execute()
    if usuario.get("isAdmin"):
        sys.exit("Essa conta é administradora. Use uma conta de teste comum.")
    nome = usuario["name"]["fullName"]
    print(f"Conta de teste: {conta} ({nome})")

    # registro temporário: a conta "foi desligada" há 30 dias e suspensa pelo robô
    reg = Registro(os.path.join(tempfile.mkdtemp(), "teste-d30.db"))
    hoje = date.today()
    reg.adicionar_desligamento(chave="TESTE|" + conta, fonte="DOM", tipo="EXONERACAO", nome=nome,
                               nome_norm=nome.upper(), hoje=hoje, secretaria="TESTE", data_publicacao=hoje)
    reg.marcar_processado("TESTE|" + conta, email_google=conta, acao_google=f"{conta}: suspensa",
                          acao_glpi="-", acao_cetizap="-")
    reg.db.execute("UPDATE desligamentos SET processado_em=?", (f"{(hoje - timedelta(days=cfg.dias_ate_exclusao)).isoformat()}T09:00:00",))
    reg.db.commit()
    diretorio.users().update(userKey=conta, body={"suspended": True}).execute()
    # O Google leva alguns segundos para mostrar a suspensão; sem esperar, o robô acharia
    # que a conta está ativa (reativada pela equipe) e a manteria.
    for _ in range(30):
        if diretorio.users().get(userKey=conta, fields="suspended").execute().get("suspended"):
            break
        time.sleep(5)
    else:
        sys.exit("A suspensão não apareceu no Google depois de 2,5 minutos. Tente de novo.")
    print("Conta suspensa. Rodando o D+30...\n")

    arq = conectar_arquivo(cfg)
    for rodada in range(1, 13):  # a transferência do Drive pode levar alguns minutos
        erros = arquivar(arq, reg, hoje, cfg, simular=False)
        linha = reg.todas_as_linhas()[0]
        print(f"[rodada {rodada}] status={linha['status']} etapa={linha['arquivo_etapa']}")
        for e in erros:
            print("  erro:", e)
        if linha["status"] != "PROCESSADO" or erros:
            break
        time.sleep(30)
    linha = reg.todas_as_linhas()[0]
    print(f"\nResultado: {linha['status']}\n  E-mail: {linha['arquivo_email']}\n  Drive: {linha['arquivo_drive']}")
    if linha["status"] == "EXCLUIDO":
        print(f"\nConfira na conta {cfg.arquivo_conta}: o marcador no Gmail e a pasta no drive compartilhado.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--conta-teste", default="")
    p.add_argument("--excluir-de-verdade", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = configuracao.carregar()
    if not args.conta_teste:
        conferir_permissoes(cfg)
        return
    if not args.excluir_de_verdade:
        sys.exit("O teste completo EXCLUI a conta de teste. Repita com --excluir-de-verdade para confirmar.")
    if not conferir_permissoes(cfg):
        sys.exit(1)
    print()
    teste_completo(cfg, args.conta_teste)


if __name__ == "__main__":
    main()
