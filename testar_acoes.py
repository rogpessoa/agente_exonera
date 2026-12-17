"""Testa de verdade as ações do dia 0 com uma pessoa de teste.

    python testar_acoes.py --nome "Teste Radar"

Antes, crie a pessoa de teste com o MESMO nome nos sistemas que quer testar:
- Google: teste.radar@pmvc.ba.gov.br, nome "Teste Radar"  → será SUSPENSA;
- GLPI: usuário com o mesmo nome (e o mesmo e-mail)       → será DESATIVADO;
- Cetizap: usuário com o mesmo nome e o mesmo e-mail       → será EXCLUÍDO.

O script finge que "Teste Radar" saiu no Diário Oficial, mostra o que o robô
encontrou em cada sistema e só age depois que você digitar SIM. Depois:
- abre o chamado no GLPI com o título "[TESTE] ..." e SEM grupos atribuídos,
  para os outros setores não receberem (use --chamado-com-grupos para testar a
  atribuição também);
- manda o aviso no WhatsApp com "🧪 TESTE" no topo, para o WHATSAPP_DESTINO do
  .env ou para o número de --whatsapp-para (ex.: 5577999999999).

Usa um registro temporário: o registro de verdade não é alterado.
"""

import argparse
import logging
import os
import sys
import tempfile
from datetime import date

import exonera.desligar as desligar_mod
from bot_exonera import conectar_sistemas
from exonera import config as configuracao
from exonera.desligar import desligar, item_do_registro, registrar_chamado, resumo_acoes
from exonera.notificacao import enviar_whatsapp, montar_mensagem
from exonera.registro import Registro


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--nome", required=True, help='nome da pessoa de teste, ex.: "Teste Radar"')
    ap.add_argument("--matricula", default="")
    ap.add_argument("--whatsapp-para", default="", help="número ou grupo; padrão: WHATSAPP_DESTINO do .env")
    ap.add_argument("--chamado-com-grupos", action="store_true", help="atribui o chamado aos grupos do .env")
    ap.add_argument("--sem-chamado", action="store_true")
    ap.add_argument("--sem-whatsapp", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    cfg = configuracao.carregar()
    if not args.chamado_com_grupos:
        cfg.glpi_grupos_ids = []
    desligar_mod.titulo_chamado = lambda hoje, qtd: "[TESTE] Desativação de acessos — servidor exonerado"

    hoje = date.today()
    pasta = tempfile.mkdtemp(prefix="teste_acoes_")
    reg = Registro(os.path.join(pasta, "registro.db"))
    reg.adicionar_desligamento(
        chave=f"TESTE|{args.nome}", fonte="DOM", tipo="EXONERACAO", nome=args.nome.strip(),
        nome_norm=args.nome.strip().upper(), hoje=hoje, cargo="Cargo de teste", secretaria="TESTE",
        ato="Decreto de teste", matricula=args.matricula or None, data_publicacao=hoje,
        edicao="teste", motivo="teste do robô",
    )

    print("Conectando nos sistemas...")
    sis = conectar_sistemas(cfg)
    for erro in sis.erros.values():
        print("  FALHA", erro)
    try:
        linhas = reg.para_desligar()
        previa = desligar(linhas, sis, simular=True)
        print("\n----- O que o robô encontrou e faria -----")
        print(resumo_acoes(previa))
        print("-" * 50)
        if input('\nConfira se são as contas DE TESTE. Digite SIM para executar: ').strip().upper() != "SIM":
            sys.exit("Cancelado. Nada foi alterado.")

        def gravar(item):
            reg.marcar_processado(item.linha["chave"], email_google=item.email_google, acao_google=item.google,
                                  acao_glpi=item.glpi, acao_cetizap=item.cetizap)

        feitos = desligar(linhas, sis, simular=False, ao_terminar=gravar)
        print("\n----- O que foi feito -----")
        print(resumo_acoes(feitos))

        if not args.sem_chamado:
            if sis.glpi is None:
                print("\nChamado: GLPI não conectado.")
            else:
                itens = [item_do_registro(r) for r in reg.sem_chamado()]
                chamado = registrar_chamado(sis.glpi, reg, itens, hoje, cfg)
                reg.definir_chamado([r["chave"] for r in reg.sem_chamado()], chamado)
                base = cfg.glpi_api_url.rsplit("/apirest.php", 1)[0]
                print(f"\nChamado aberto: {base}/front/ticket.form.php?id={chamado}"
                      + ("" if args.chamado_com_grupos else "  (sem grupos atribuídos)"))
    finally:
        if sis.glpi is not None:
            sis.glpi.fechar()

    mensagem = "🧪 *TESTE* — pode ignorar\n\n" + montar_mensagem(reg.pendentes_de_aviso(), [])
    destino = args.whatsapp_para or cfg.whatsapp_destino
    if args.sem_whatsapp:
        print("\n----- Mensagem (não enviada) -----\n" + mensagem)
    elif not (cfg.evolution_url and destino):
        print("\nWhatsApp: falta EVOLUTION_URL ou destino no .env.\n" + mensagem)
    else:
        enviar_whatsapp(mensagem, cfg.evolution_url, cfg.evolution_instancia, cfg.evolution_api_key, destino)
        print(f"\nMensagem enviada no WhatsApp para {destino}.")

    print("\nPara desfazer: reative a conta Google no Admin console e o usuário no GLPI;"
          " o usuário do Cetizap foi excluído (crie de novo se precisar).")


if __name__ == "__main__":
    main()
