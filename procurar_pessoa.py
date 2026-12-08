"""Mostra como o robô encontraria uma pessoa no Google, no GLPI e no Cetizap. Só lê; não altera nada.

Uso (na pasta do robô, com o venv ativo):
    python procurar_pessoa.py "Nome Completo da Pessoa"
    python procurar_pessoa.py "Nome Completo" --matricula 20304050
"""

import argparse
import logging

from bot_exonera import conectar_sistemas
from exonera import config as configuracao
from exonera.correspondencia import procurar


def mostrar(sistema: str, contas, nome: str, email: str = "", matricula: str = "", parcial: bool = False) -> str:
    r = procurar(contas, nome, email=email, matricula=matricula, aceitar_nome_parcial=parcial)
    print(f"\n[{sistema}] {r.situacao}" + (f" (por {r.criterio})" if r.criterio else ""))
    if r.conta:
        print(f"  -> {r.conta.email or r.conta.id} | nomes: {', '.join(r.conta.nomes)} | {r.conta.extra}")
    for c in r.candidatos:
        login = f" | login: {c.logins[0]}" if c.logins else ""
        print(f"  parecido: {c.email or c.id}{login} | {', '.join(n for n in c.nomes if n)}")
    return r.conta.email if r.conta else ""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("nome")
    p.add_argument("--matricula", default="")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING)
    sis = conectar_sistemas(configuracao.carregar())
    for nome_sis, erro in sis.erros.items():
        print(f"[{nome_sis}] {erro}")
    email = ""
    if sis.google:
        email = mostrar("Google", sis.google.contas(), args.nome, matricula=args.matricula)
    if sis.glpi:
        mostrar("GLPI", sis.glpi.usuarios_ativos(), args.nome, email=email, parcial=True)
        sis.glpi.fechar()
    if sis.cetizap:
        mostrar("Cetizap", sis.cetizap.usuarios(), args.nome, email=email)


if __name__ == "__main__":
    main()
