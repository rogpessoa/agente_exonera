"""Extração estruturada (JSON) de exonerações e rescisões de contrato com IA."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date
from typing import Callable

from .texto import normalizar_ato, normalizar_nome

log = logging.getLogger(__name__)

TIPOS_DESLIGAMENTO = ("EXONERACAO", "RESCISAO")
TIPO_IGNORAR = "NAO_E_DESLIGAMENTO"
TIPOS = TIPOS_DESLIGAMENTO + (TIPO_IGNORAR,)
LIMITE_CARACTERES_POR_CHAMADA = 40_000

SCHEMA = {
    "name": "atos_de_pessoal",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["atos"],
        "properties": {
            "atos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["tipo", "motivo", "nome", "cargo", "secretaria", "ato",
                                 "matricula", "data_efeito", "trecho"],
                    "properties": {
                        "tipo": {"type": "string", "enum": list(TIPOS)},
                        "motivo": {"type": "string"},
                        "nome": {"type": "string"},
                        "cargo": {"type": ["string", "null"]},
                        "secretaria": {"type": ["string", "null"]},
                        "ato": {"type": "string"},
                        "matricula": {"type": ["string", "null"]},
                        "data_efeito": {"type": ["string", "null"]},
                        "trecho": {"type": "string"},
                    },
                },
            }
        },
    },
}

INSTRUCOES = """Você analisa atos de pessoal do Diário Oficial do Município de Vitória da Conquista (BA).
Receberá o texto de decretos e portarias. Extraia UMA entrada por pessoa em cada ato, com estes tipos:

- EXONERACAO: o ato exonera a pessoa de um cargo (em comissão ou efetivo), a pedido ou de ofício.
- RESCISAO: o ato rescinde ou encerra o contrato de trabalho da pessoa com a Prefeitura (temporário, REDA). Contratos com empresas não contam.
- NAO_E_DESLIGAMENTO: qualquer outro ato que cite a pessoa (veja a regra 2). Use esta categoria sempre que a pessoa continua com o mesmo cargo, emprego ou contrato depois do ato.

Regras:
1. Registre TODAS as pessoas exoneradas ou com contrato rescindido, inclusive quem é nomeado para outro cargo no mesmo ato ou na mesma edição. Não omita ninguém. Nomeações não são registradas.
2. Só é desligamento o que tira a pessoa do cargo, emprego ou contrato com a Prefeitura. Classifique como NAO_E_DESLIGAMENTO:
   - designação ou dispensa de membros de comissões (processante, de sindicância, de PAD, de licitação, de avaliação, de inventário ou qualquer outra), conselhos, comitês, grupos de trabalho, juntas ou bancas;
   - indicação ou substituição de representantes de secretarias em colegiados;
   - instauração, prorrogação ou arquivamento de processo administrativo disciplinar ou sindicância, e penalidades que não sejam demissão (advertência, suspensão), afastamento preventivo;
   - designação de fiscais/gestores de contrato, dispensa de função gratificada sem saída do cargo, férias, licenças, cessões (de ou para outro órgão), convênios, substituições temporárias, progressões, gratificações.
   - nomeações, aposentadoria, demissão, falecimento e qualquer outro ato que não seja exoneração ou rescisão de contrato.
   Antes de escolher EXONERACAO ou RESCISAO, confira: depois deste ato a pessoa deixa o cargo/emprego/contrato? Se a resposta for não, é NAO_E_DESLIGAMENTO.
3. motivo: em poucas palavras, o que o ato faz com a pessoa, ex.: "exoneração a pedido", "exoneração de cargo em comissão", "rescisão de contrato temporário".
4. nome: exatamente como escrito no ato. cargo: o cargo de que a pessoa sai, como escrito; null se não constar.
5. secretaria: secretaria/órgão de lotação como escrito no ato; null se não constar.
6. ato: tipo, órgão emissor se houver, número e ano, sem a data por extenso. Ex.: "Decreto nº 24.572", "Portaria SASHDS nº 205/2026".
7. matricula: só se o ato trouxer; senão null. data_efeito: data em que o ato produz efeito no formato AAAA-MM-DD, só se o ato disser (ex.: "a partir de 01/12/2026"); senão null.
8. trecho: até 200 caracteres do texto do ato que comprovam a entrada.
9. Não invente nada. Se não houver atos desses tipos, devolva "atos": []."""


@dataclass
class AtoExtraido:
    tipo: str
    nome: str
    cargo: str | None
    secretaria: str | None
    ato: str
    matricula: str | None
    data_efeito: date | None
    trecho: str
    motivo: str = ""

    @property
    def nome_norm(self) -> str:
        return normalizar_nome(self.nome)

    @property
    def ato_norm(self) -> str:
        return normalizar_ato(self.ato)

    @property
    def eh_desligamento(self) -> bool:
        return self.tipo in TIPOS_DESLIGAMENTO


LLM = Callable[[str, str, dict], dict]


def llm_openai(api_key: str, modelo: str) -> LLM:
    from openai import OpenAI

    cliente = OpenAI(api_key=api_key)

    def chamar(instrucoes: str, conteudo: str, schema: dict) -> dict:
        resp = cliente.chat.completions.create(
            model=modelo,
            temperature=0,
            response_format={"type": "json_schema", "json_schema": schema},
            messages=[
                {"role": "system", "content": instrucoes},
                {"role": "user", "content": conteudo},
            ],
        )
        msg = resp.choices[0].message
        if getattr(msg, "refusal", None):
            raise RuntimeError(f"A IA recusou a extração: {msg.refusal}")
        return json.loads(msg.content)

    return chamar


def _agrupar_paginas(textos: dict[int, str], limite: int) -> list[str]:
    blocos, atual = [], ""
    for pagina in sorted(textos):
        trecho = f"\n=== PÁGINA {pagina} ===\n{textos[pagina]}"
        if atual and len(atual) + len(trecho) > limite:
            blocos.append(atual)
            atual = ""
        atual += trecho
    if atual:
        blocos.append(atual)
    return blocos


def _data(valor):
    if not valor:
        return None
    try:
        return date.fromisoformat(valor[:10])
    except ValueError:
        return None


def _limpo(valor):
    if valor is None:
        return None
    valor = str(valor).strip()
    return valor or None


def extrair_atos(textos: dict[int, str], titulos: list[str], llm: LLM,
                 limite: int = LIMITE_CARACTERES_POR_CHAMADA) -> list[AtoExtraido]:
    """Chama a IA por blocos de páginas e junta o resultado sem duplicatas."""
    if not textos:
        return []
    cabecalho = ""
    if titulos:
        cabecalho = "Atos de pessoal listados nesta edição:\n" + "\n".join(f"- {t}" for t in titulos) + "\n"

    vistos, resultado = set(), []
    for bloco in _agrupar_paginas(textos, limite):
        dados = llm(INSTRUCOES, cabecalho + bloco, SCHEMA)
        for item in dados.get("atos", []):
            if item.get("tipo") not in TIPOS or not _limpo(item.get("nome")):
                log.warning("Entrada ignorada (tipo/nome inválido): %s", item)
                continue
            if item["tipo"] == TIPO_IGNORAR:
                log.info("Não é desligamento: %s — %s (%s)", item.get("nome"), item.get("motivo"), item.get("ato"))
                continue
            ato = AtoExtraido(
                tipo=item["tipo"],
                nome=_limpo(item["nome"]),
                cargo=_limpo(item.get("cargo")),
                secretaria=_limpo(item.get("secretaria")),
                ato=_limpo(item.get("ato")) or "",
                matricula=_limpo(item.get("matricula")),
                data_efeito=_data(item.get("data_efeito")),
                trecho=(_limpo(item.get("trecho")) or "")[:300],
                motivo=_limpo(item.get("motivo")) or "",
            )
            chave = (ato.tipo, ato.nome_norm, ato.ato_norm)
            if chave in vistos:
                continue
            vistos.add(chave)
            resultado.append(ato)
    return resultado
