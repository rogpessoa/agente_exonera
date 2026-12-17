"""Mensagem do Cetizap (WhatsApp via Evolution API)."""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date

import requests

log = logging.getLogger(__name__)

ROTULO_TIPO = {
    "EXONERACAO": "Exoneração",
    "RESCISAO": "Rescisão de contrato",
    "ESTAGIO": "Fim de estágio",
}


def _data_br(valor) -> str:
    if not valor:
        return ""
    if isinstance(valor, str):
        valor = date.fromisoformat(valor[:10])
    return valor.strftime("%d/%m/%Y")


def _marca(texto) -> str:
    """✔ quando o robô resolveu; ⚠️ quando alguém da equipe precisa conferir."""
    texto = (texto or "").lower()
    if "parecidos" in texto or any(p in texto for p in ("não alterado", "erro", "não configurado")):
        return "⚠️"
    return "✔"


def _bloco_pessoa(r) -> str:
    partes = [f"• *{r['nome']}*"]
    if r["cargo"]:
        partes.append(f"  Cargo: {r['cargo']}")
    if r["fonte"] == "ESTAGIO":
        partes.append(f"  Matrícula: {r['matricula']} — desligamento em {_data_br(r['data_efeito'])}")
    else:
        rotulo = (r["motivo"] or ROTULO_TIPO.get(r["tipo"], r["tipo"])).strip()
        linha = f"  {rotulo[:1].upper()}{rotulo[1:]}: {r['ato'] or 'ato não identificado'}"
        if r["data_efeito"]:
            linha += f" (efeito em {_data_br(r['data_efeito'])})"
        partes.append(linha)
    if "acao_google" in r.keys() and r["processado_em"]:
        for rotulo, campo in (("E-mail", "acao_google"), ("GLPI", "acao_glpi"), ("Cetizap", "acao_cetizap")):
            partes.append(f"  {_marca(r[campo])} {rotulo}: {r[campo]}")
    return "\n".join(partes)


def _por_secretaria(linhas) -> str:
    grupos = defaultdict(list)
    for r in linhas:
        grupos[r["secretaria"] or "Secretaria não informada"].append(r)
    blocos = []
    for secretaria in sorted(grupos):
        pessoas = "\n".join(_bloco_pessoa(r) for r in grupos[secretaria])
        blocos.append(f"🏢 *{secretaria}*\n{pessoas}")
    return "\n\n".join(blocos)


def montar_mensagem(pendentes, edicoes_lidas: list[str]) -> str | None:
    """Monta o aviso do dia. Devolve None quando não há nada a dizer.

    `edicoes_lidas` são as edições do DOM processadas nesta execução; se houve
    edição nova sem nenhum desligamento, o aviso diz isso (como o robô antigo).
    """
    novos = [r for r in pendentes if r["status"] in ("DETECTADO", "PROCESSADO")]
    servidores = [r for r in novos if r["fonte"] == "DOM"]
    estagiarios = [r for r in novos if r["fonte"] == "ESTAGIO"]
    excluidos = [r for r in pendentes if r["status"] == "EXCLUIDO"]
    mantidos = [r for r in pendentes if r["status"] == "MANTIDO"]

    if not (servidores or estagiarios or excluidos or mantidos):
        if not edicoes_lidas:
            return None
        return ("🚨 *Radar de Desligamentos*\n\n"
                f"Nenhuma exoneração ou rescisão no Diário Oficial ({', '.join(edicoes_lidas)}). ✅")

    partes = ["🚨 *Radar de Desligamentos*"]
    chamados = sorted({r["chamado_glpi"] for r in novos if "chamado_glpi" in r.keys() and r["chamado_glpi"]})
    if chamados:
        partes.append("📋 Chamado GLPI nº " + ", ".join(str(c) for c in chamados))
    conferir = [r for r in novos if "acao_google" in r.keys() and r["processado_em"]
                and any(_marca(r[c]) == "⚠️" for c in ("acao_google", "acao_glpi", "acao_cetizap"))]
    if conferir:
        partes.append(f"⚠️ {len(conferir)} caso(s) para conferir (marcados com ⚠️ abaixo)")
    if edicoes_lidas:
        partes.append(f"Diário Oficial lido: edição {', '.join(edicoes_lidas)}")
    if servidores:
        partes.append(f"📰 *Servidores — Diário Oficial* ({len(servidores)})\n\n{_por_secretaria(servidores)}")
    elif edicoes_lidas:
        partes.append("📰 *Servidores — Diário Oficial*: nenhuma exoneração ou rescisão. ✅")
    if estagiarios:
        partes.append(f"🎓 *Estagiários — Núcleo de Estágio* ({len(estagiarios)})\n\n{_por_secretaria(estagiarios)}")
    if excluidos:
        linhas = "\n".join(f"• *{r['nome']}* ({r['email_google']})\n  E-mail: {r['arquivo_email'] or '-'}\n"
                           f"  Drive: {r['arquivo_drive'] or '-'}" for r in excluidos)
        partes.append(f"🗑️ *Contas excluídas após 30 dias* ({len(excluidos)})\n\n{linhas}")
    if mantidos:
        linhas = "\n".join(f"• *{r['nome']}* ({r['email_google']}): {r['arquivo_email'] or 'mantida'}" for r in mantidos)
        partes.append(f"♻️ *Contas mantidas no D+30* ({len(mantidos)})\n\n{linhas}")
    return "\n\n".join(partes)


def enviar_whatsapp(texto: str, url: str, instancia: str, api_key: str, destino: str):
    resp = requests.post(
        f"{url}/message/sendText/{instancia}",
        json={"number": destino, "text": texto},
        headers={"apikey": api_key, "Content-Type": "application/json"},
        timeout=60,
    )
    resp.raise_for_status()
