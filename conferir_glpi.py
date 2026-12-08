"""Confere se o robô consegue ligar cada usuário ativo do GLPI à pessoa certa. Só lê; não altera nada.

    python conferir_glpi.py

Para cada usuário ativo do GLPI, procura a pessoa no Google (lista de pessoas da prefeitura):
- por e-mail ou login (o jeito mais seguro);
- por nome completo igual;
- por nome curto ("Maria Silva"), que só vale se servir para UMA pessoa do Google.

Mostra um resumo e grava conferencia_glpi.csv com os cadastros que o robô NÃO
conseguiria desativar sozinho (para a equipe completar o e-mail no GLPI) e os que
continuam ativos no GLPI mas cuja conta Google já está suspensa.
"""

import csv
import logging
from collections import Counter

from bot_exonera import conectar_sistemas
from exonera import config as configuracao
from exonera.correspondencia import _partes, donos_possiveis
from exonera.texto import normalizar_nome

ARQUIVO = "conferencia_glpi.csv"
OK = {"ligado por e-mail", "ligado por login", "nome completo igual", "nome curto, uma pessoa só (robô acha)"}


def classificar(conta, google, por_email) -> tuple[str, list]:
    emails = [e.lower() for e in conta.extra.get("emails", []) or []]
    login = (conta.extra.get("login") or "").lower()
    for e in emails:
        if e in por_email:
            return "ligado por e-mail", [por_email[e]]
    por_local = [c for c in google if login and c.email and c.email.lower().split("@")[0] == login]
    if len(por_local) == 1:
        return "ligado por login", por_local
    nomes = {n for n in conta.nomes_norm if len(_partes(n)) >= 2}
    if not nomes:
        return "só um nome no cadastro (robô não acha)", []
    iguais = [c for c in google if nomes & c.nomes_norm]
    if len(iguais) == 1:
        return "nome completo igual", iguais
    donos = donos_possiveis(google, conta)
    if len(donos) == 1:
        return "nome curto, uma pessoa só (robô acha)", donos
    if len(donos) > 1:
        return "nome curto que serve para várias pessoas (robô não mexe)", donos
    return "não achado no Google (robô não acha)", []


def main():
    logging.basicConfig(level=logging.WARNING)
    sis = conectar_sistemas(configuracao.carregar())
    for nome, erro in sis.erros.items():
        print(f"[{nome}] {erro}")
    if not (sis.google and sis.glpi):
        raise SystemExit("Preciso do Google e do GLPI conectados.")
    try:
        google = sis.google.contas()
        por_email = {c.email.lower(): c for c in google if c.email}
        vistos, linhas, resumo = set(), [], Counter()
        for conta in sis.glpi.usuarios_ativos():
            if conta.id in vistos:
                continue
            vistos.add(conta.id)
            situacao, donos = classificar(conta, google, por_email)
            resumo[situacao] += 1
            suspensa = len(donos) == 1 and donos[0].extra.get("suspensa")
            if suspensa:
                resumo["(ativo no GLPI, mas a conta Google já está suspensa)"] += 1
            if situacao not in OK or suspensa:
                linhas.append({
                    "id_glpi": conta.id, "login": conta.extra.get("login", ""),
                    "nome_no_glpi": next((n for n in conta.nomes if n.strip()), ""),
                    "email_no_glpi": ", ".join(conta.extra.get("emails", []) or []),
                    "situacao": situacao + (" — conta Google já suspensa" if suspensa else ""),
                    "possiveis_donos": "; ".join(f"{c.email} ({c.nomes[0]})" for c in donos[:5]),
                })
    finally:
        sis.glpi.fechar()

    total = len(vistos)
    print(f"\nUsuários ativos no GLPI: {total}\n")
    for situacao, qtd in resumo.most_common():
        print(f"  {qtd:4d}  {situacao}")
    linhas.sort(key=lambda l: (l["situacao"], normalizar_nome(l["nome_no_glpi"])))
    with open(ARQUIVO, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0].keys()) if linhas else ["id_glpi"], delimiter=";")
        w.writeheader()
        w.writerows(linhas)
    print(f"\n{len(linhas)} cadastro(s) para olhar em {ARQUIVO} (abre no Excel).")


if __name__ == "__main__":
    main()
