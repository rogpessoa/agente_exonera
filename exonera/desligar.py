"""Ações do dia 0 de cada desligamento e o chamado único no GLPI.

Para cada pessoa com status DETECTADO:
1. Google: acha a conta e suspende (senha aleatória + encerramento das sessões).
2. GLPI: desativa o usuário da pessoa.
3. Cetizap: exclui o usuário da pessoa.
Depois abre UM chamado no GLPI com todos os desligados do dia (ou acrescenta um
acompanhamento no chamado do dia, se ele já existe e está aberto), com o texto
tradicional da equipe. O resultado das ações automáticas não vai no chamado: vai
só no WhatsApp da equipe, para conferência.

Modo "simular": consulta os sistemas de verdade, mas não altera nada e não abre
chamado; só mostra o que faria. É o modo do --dry-run.
"""

from __future__ import annotations

import html
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

from .correspondencia import AMBIGUA, ENCONTRADA, donos_possiveis, procurar

log = logging.getLogger(__name__)

EXECUTAR, SIMULAR = "executar", "simular"


@dataclass
class Sistemas:
    """Clientes já autenticados. None = sistema desligado (não configurado)."""
    google: object | None = None
    glpi: object | None = None          # usado para desativar usuários e para o chamado
    cetizap: object | None = None
    erros: dict = field(default_factory=dict)   # sistema -> erro ao conectar


@dataclass
class ItemDesligamento:
    linha: object
    email_google: str = ""
    google: str = ""
    glpi: str = ""
    cetizap: str = ""


def _lista(contas) -> str:
    """Candidatos com o nome cadastrado, para a equipe conferir no chamado."""
    itens = {}
    for c in contas:
        nome = next((n.strip() for n in c.nomes if n and n.strip()), "")
        itens[c.email or c.id] = f"{c.email or c.id} ({nome})" if nome else (c.email or c.id)
    return ", ".join(itens[k] for k in sorted(itens))


def _texto_resultado(res, alvo_desc, motivo_bloqueio: str, acao_feita: str, acao_simulada: str,
                     simular: bool, agir) -> str:
    if res.situacao == ENCONTRADA and res.criterio not in ("e-mail", "nome"):
        alvo_desc = f"{alvo_desc} (achado por {res.criterio})"
    if res.situacao == ENCONTRADA:
        if motivo_bloqueio:
            return f"{alvo_desc}: não alterado — {motivo_bloqueio}"
        if simular:
            return f"{alvo_desc}: {acao_simulada}"
        agir()
        return f"{alvo_desc}: {acao_feita}"
    if res.situacao == AMBIGUA:
        return f"não alterado — mais de uma conta com esse nome ({_lista(res.candidatos)})"
    if res.candidatos:
        return f"não encontrado (parecidos: {_lista(res.candidatos)})"
    return "não encontrado"


def _google(sis: Sistemas, item: ItemDesligamento, simular: bool):
    if sis.google is None:
        item.google = sis.erros.get("google", "não configurado")
        return
    r = item.linha
    res = procurar(sis.google.contas(), r["nome"], matricula=r["matricula"] or "")
    if res.situacao == ENCONTRADA:
        item.email_google = res.conta.email
        bloqueio = sis.google.motivo_para_nao_mexer(res.conta)
        if bloqueio == "já estava suspensa":
            item.google = f"{res.conta.email}: já estava suspensa"
            return
    else:
        bloqueio = ""
    item.google = _texto_resultado(
        res, res.conta.email if res.conta else "", bloqueio, "suspensa", "seria suspensa", simular,
        lambda: sis.google.suspender(res.conta),
    )


def _glpi_usuario(sis: Sistemas, item: ItemDesligamento, simular: bool):
    if sis.glpi is None:
        item.glpi = sis.erros.get("glpi", "não configurado")
        return
    r = item.linha
    # GLPI guarda nomes curtos ("Fulano Silva"): aceita nome parcial com candidato único.
    # Desativar no GLPI se desfaz em um clique, ao contrário da exclusão no Cetizap.
    res = procurar(sis.glpi.usuarios_ativos(), r["nome"], email=item.email_google, aceitar_nome_parcial=True)
    desc = f"usuário #{res.conta.id} ({res.conta.extra.get('login')})" if res.conta else ""
    bloqueio = sis.glpi.motivo_para_nao_mexer(res.conta) if res.conta else ""
    if not bloqueio and res.situacao == ENCONTRADA and res.criterio == "nome parcial":
        bloqueio = _risco_nome_curto(sis, item, res.conta)
    item.glpi = _texto_resultado(res, desc, bloqueio, "desativado", "seria desativado", simular,
                                 lambda: sis.glpi.desativar_usuario(res.conta.id))


def _risco_nome_curto(sis: Sistemas, item: ItemDesligamento, conta) -> str:
    """Cadastro do GLPI achado só por nome curto ("Maria Silva"): confere se não é de outra pessoa.

    Usa o diretório do Google como lista de pessoas da prefeitura. Devolve o motivo para
    não mexer, ou "" quando é seguro.
    """
    if sis.google is None:
        return "achado só por nome curto e sem o Google para conferir"
    google = sis.google.contas()
    proprio = (item.email_google or "").lower()
    por_email = {c.email.lower(): c for c in google if c.email}
    for email in conta.extra.get("emails", []) or ([conta.email] if conta.email else []):
        dono = por_email.get(email.lower())
        if dono and email.lower() != proprio:
            return f"o e-mail desse cadastro ({email}) é de outra pessoa"
    outros = [c for c in donos_possiveis(google, conta) if (c.email or "").lower() != proprio]
    if outros:
        return f"o nome curto também serve para {_lista(outros[:3])}" + (" e outros" if len(outros) > 3 else "")
    return ""


def _cetizap(sis: Sistemas, item: ItemDesligamento, simular: bool):
    if sis.cetizap is None:
        item.cetizap = sis.erros.get("cetizap", "não configurado")
        return
    r = item.linha
    res = procurar(sis.cetizap.usuarios(), r["nome"], email=item.email_google)
    bloqueio = sis.cetizap.motivo_para_nao_mexer(res.conta) if res.conta else ""
    desc = f"usuário {res.conta.email or res.conta.id}" if res.conta else ""
    item.cetizap = _texto_resultado(res, desc, bloqueio, "excluído", "seria excluído", simular,
                                    lambda: sis.cetizap.excluir(res.conta))


def _executar(nome_sistema: str, funcao, sis, item, simular, atributo):
    try:
        funcao(sis, item, simular)
    except Exception as exc:
        log.exception("%s: falha com %s", nome_sistema, item.linha["nome"])
        setattr(item, atributo, f"erro: {str(exc)[:200]}")


def desligar(linhas, sis: Sistemas, simular: bool, ao_terminar=None) -> list[ItemDesligamento]:
    """Executa as ações de cada pessoa. `ao_terminar(item)` grava o resultado logo em seguida,
    para que uma queda no meio não faça o robô repetir ações já feitas."""
    itens = []
    for linha in linhas:
        item = ItemDesligamento(linha)
        _executar("Google", _google, sis, item, simular, "google")
        _executar("GLPI", _glpi_usuario, sis, item, simular, "glpi")
        _executar("Cetizap", _cetizap, sis, item, simular, "cetizap")
        log.info("%s — Google: %s | GLPI: %s | Cetizap: %s", linha["nome"], item.google, item.glpi, item.cetizap)
        if ao_terminar:
            ao_terminar(item)
        itens.append(item)
    return itens


def item_do_registro(linha) -> ItemDesligamento:
    return ItemDesligamento(linha, email_google=linha["email_google"] or "", google=linha["acao_google"] or "",
                            glpi=linha["acao_glpi"] or "", cetizap=linha["acao_cetizap"] or "")


# ---- chamado -------------------------------------------------------------

def _e(texto) -> str:
    return html.escape(str(texto or ""))


def _data_br(valor) -> str:
    if not valor:
        return ""
    return date.fromisoformat(str(valor)[:10]).strftime("%d/%m/%Y")


def _pessoa_html(item: ItemDesligamento) -> str:
    """Pessoa no formato tradicional do chamado (sem nada sobre a automação)."""
    r = item.linha
    linha = f"Nome: {_e(r['nome'])}&nbsp;&nbsp;&nbsp;&nbsp; Cargo: {_e(r['cargo'] or '-')}"
    if r["fonte"] == "ESTAGIO":
        detalhe = f"Desligamento do estágio em {_data_br(r['data_efeito'])}"
    else:
        detalhe = f"Número do Decreto: {_e(r['ato'] or '-')}"
    return f"<p>{linha}<br>{detalhe}</p>"


def _lista_html(itens: list[ItemDesligamento]) -> str:
    grupos = defaultdict(list)
    for item in itens:
        grupos[item.linha["secretaria"] or "Secretaria não informada"].append(item)
    partes = []
    for secretaria in sorted(grupos):
        pessoas = "".join(_pessoa_html(i) for i in grupos[secretaria])
        partes.append(f"<p><b>{_e(secretaria)}</b></p>{pessoas}")
    return "".join(partes)


def _abertura(itens: list[ItemDesligamento]) -> str:
    servidores = any(i.linha["fonte"] != "ESTAGIO" for i in itens)
    estagiarios = any(i.linha["fonte"] == "ESTAGIO" for i in itens)
    if servidores and estagiarios:
        return "Comunicamos a exoneração/desligamento dos(as) seguintes servidores(as) e estagiários(as):"
    if estagiarios:
        return "Comunicamos o desligamento dos(as) seguintes estagiários(as):"
    return "Comunicamos a exoneração dos(as) seguintes servidores(as):"


def montar_chamado(itens: list[ItemDesligamento], solicitante: str, telefone: str) -> str:
    """Texto tradicional do chamado de desativação de acessos, igual ao que a equipe já abria."""
    return (
        f"<p>Nome: {_e(solicitante)}<br>Telefone: {_e(telefone)}</p>"
        "<p><b>Descrição da demanda:</b></p>"
        f"<p>{_abertura(itens)}</p>"
        f"{_lista_html(itens)}"
        "<p>Em cumprimento às normas de segurança da informação, solicitamos a desativação imediata de "
        "todos os acessos do(a) referido(a) servidor(a) aos sistemas institucionais, conforme atribuições "
        "de cada grupo técnico:</p><ul>"
        "<li>Grupo Manutenção: revogar o acesso ao chat institucional.</li>"
        "<li>Grupo Sistema de Informação: desativar os usuários no sistema GEP e nos demais sistemas próprios.</li>"
        "<li>Grupo Gestão de Dados: desativar os usuários dos sistemas terceirizados.</li>"
        "<li>Grupo Data Center: desativar a conta no Active Directory (AD), o e-mail institucional e o acesso à VPN.</li>"
        "</ul>"
        "<p>Ressaltamos que os acessos deverão ser bloqueados de forma imediata, sem necessidade de prazo "
        "adicional para execução, tendo em vista o desligamento do vínculo funcional.</p>"
    )


def titulo_chamado(hoje: date, quantidade: int) -> str:
    return "Desativação de acessos — servidor exonerado"


def resumo_acoes(itens: list[ItemDesligamento]) -> str:
    """O que o robô fez com cada pessoa (vai só para a equipe, no WhatsApp / na simulação)."""
    linhas = []
    for i in itens:
        linhas.append(f"{i.linha['nome']}\n  E-mail: {i.google}\n  GLPI: {i.glpi}\n  Cetizap: {i.cetizap}")
    return "\n".join(linhas)


def registrar_chamado(glpi, reg, itens: list[ItemDesligamento], hoje: date, cfg) -> int:
    """Abre o chamado do dia ou acrescenta acompanhamento no que já existe e está aberto."""
    conteudo = montar_chamado(itens, cfg.chamado_solicitante, cfg.chamado_telefone)
    chave_meta = f"chamado_glpi_{hoje.isoformat()}"
    existente = reg.meta(chave_meta)
    if existente and glpi.chamado_aberto(int(existente)):
        hora = datetime.now().strftime("%H:%M")
        glpi.acompanhar(int(existente), f"<p><b>Complemento ({hora}):</b></p>{conteudo}")
        return int(existente)
    chamado = glpi.criar_chamado(
        titulo_chamado(hoje, len(itens)), conteudo, tipo=cfg.glpi_tipo_chamado,
        categoria_id=cfg.glpi_categoria_id, entidade_id=cfg.glpi_entidade_id, grupos_ids=cfg.glpi_grupos_ids,
        localizacao_id=getattr(cfg, "glpi_localizacao_id", 0),
        tecnico_id=glpi.id_do_usuario(cfg.glpi_tecnico) if getattr(cfg, "glpi_tecnico", "") else 0,
        status=getattr(cfg, "glpi_status_chamado", 0),
    )
    reg.definir_meta(chave_meta, str(chamado))
    return chamado
