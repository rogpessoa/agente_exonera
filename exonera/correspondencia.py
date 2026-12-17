"""Encontrar a conta de uma pessoa num sistema (Google, GLPI, Cetizap).

Regra de segurança: o robô só age quando há UMA conta que bate.
Critérios, nesta ordem:
1. e-mail igual (ou login igual à parte antes do @ do e-mail do Google);
2. matrícula igual (quando o sistema guarda a matrícula);
3. nome completo igual depois de normalizar (sem acentos, maiúsculas, espaços),
   ignorando a sigla de secretaria que alguns cadastros põem no fim do nome;
4. só onde o sistema permitir (GLPI): nome parcial — mesmo primeiro nome e todos
   os nomes do cadastro presentes no nome completo da pessoa, com um único candidato.
Se nada bate, ou se mais de uma conta bate, o robô não mexe e o caso vai para o
chamado com os possíveis candidatos, para alguém da equipe resolver.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .texto import normalizar_matricula, normalizar_nome

ENCONTRADA = "encontrada"
NAO_ENCONTRADA = "nao_encontrada"
AMBIGUA = "ambigua"

PARTICULAS = {"DE", "DA", "DO", "DAS", "DOS", "E"}
# Ficam sempre no fim do nome, mas fazem parte dele: nunca são tratados como sigla.
AGNOMES = {"JUNIOR", "JR", "NETO", "NETA", "FILHO", "FILHA", "SOBRINHO", "SOBRINHA", "SEGUNDO", "TERCEIRO"}


@dataclass
class Conta:
    id: str
    nomes: list[str]                 # formas do nome como o sistema guarda (ex.: "Nome Sobrenome", "Sobrenome Nome")
    email: str = ""
    matricula: str = ""
    extra: dict = field(default_factory=dict)
    logins: list[str] = field(default_factory=list)   # identificadores alternativos (ex.: login do GLPI)
    sufixos: frozenset = frozenset()                   # siglas que podem estar no fim do nome (ex.: SETP)

    @property
    def nomes_norm(self) -> set[str]:
        nomes = set()
        for n in self.nomes:
            norm = normalizar_nome(n)
            if not norm:
                continue
            nomes.add(norm)
            partes = norm.split()
            while len(partes) > 2 and partes[-1] in self.sufixos:   # "FULANO DE TAL SETP" -> "FULANO DE TAL"
                partes = partes[:-1]
                nomes.add(" ".join(partes))
        return nomes


@dataclass
class Resultado:
    situacao: str
    conta: Conta | None = None
    candidatos: list[Conta] = field(default_factory=list)
    criterio: str = ""


def _partes(nome_norm: str) -> list[str]:
    return [p for p in nome_norm.split() if p not in PARTICULAS]


def detectar_sufixos(nomes_norm: list[str], minimo: int = 3, tamanho_max: int = 8) -> frozenset:
    """Palavras que aparecem várias vezes no FIM de nomes e nunca no meio: siglas de secretaria.

    Sobrenomes comuns (SANTOS, SILVA) também aparecem no meio de outros nomes, então ficam de fora.
    """
    no_fim, no_meio = Counter(), Counter()
    for n in nomes_norm:
        partes = n.split()
        if len(partes) < 3:
            continue
        no_fim[partes[-1]] += 1
        for p in partes[:-1]:
            no_meio[p] += 1
    return frozenset(p for p, q in no_fim.items()
                     if q >= minimo and no_meio[p] == 0 and len(p) <= tamanho_max and p not in AGNOMES)


def parecidos(contas: list[Conta], nome_norm: str, limite: int = 5) -> list[Conta]:
    """Contas com o mesmo primeiro nome e pelo menos mais um nome em comum (só sugestão, nunca ação)."""
    alvo = _partes(nome_norm)
    if len(alvo) < 2:
        return []
    pontuados = {}
    for c in contas:
        for n in c.nomes_norm:
            partes = _partes(n)
            if not partes or partes[0] != alvo[0]:
                continue
            comuns = len(set(partes[1:]) & set(alvo[1:]))
            if comuns >= 1:
                chave = c.email or c.id
                pontuados[chave] = max(pontuados.get(chave, (0, c))[0], comuns), c
    ordenados = sorted(pontuados.values(), key=lambda x: -x[0])
    return [c for _, c in ordenados[:limite]]


def _bate_parcial(conta: Conta, alvo: list[str]) -> bool:
    for n in conta.nomes_norm:
        partes = _partes(n)
        if len(partes) >= 2 and partes[0] == alvo[0] and set(partes[1:]) <= set(alvo[1:]):
            return True
    return False


def donos_possiveis(contas: list[Conta], conta_curta: Conta) -> list[Conta]:
    """Contas (ex.: do Google) cujo nome completo é compatível com o nome curto de `conta_curta`.

    Serve para saber se um cadastro "Maria Silva" no GLPI pode ser de mais de uma pessoa.
    """
    saida = []
    for c in contas:
        if any(_bate_parcial(conta_curta, _partes(n)) for n in c.nomes_norm if len(_partes(n)) >= 2):
            saida.append(c)
    return _unicos(saida)


def _unicos(contas: list[Conta]) -> list[Conta]:
    vistos, saida = set(), []
    for c in contas:
        if c.id not in vistos:
            vistos.add(c.id)
            saida.append(c)
    return saida


def procurar(contas: list[Conta], nome: str, email: str = "", matricula: str = "",
             aceitar_nome_parcial: bool = False) -> Resultado:
    email = (email or "").strip().lower()
    local = email.split("@")[0] if email else ""
    matricula = normalizar_matricula(matricula)
    nome_norm = normalizar_nome(nome)

    if email:
        por_email = _unicos([c for c in contas
                             if (c.email and c.email.lower() == email)
                             or any(l.lower() in (email, local) for l in c.logins if l)])
        if len(por_email) == 1:
            return Resultado(ENCONTRADA, por_email[0], criterio="e-mail")

    if matricula:
        por_matricula = _unicos([c for c in contas if c.matricula and normalizar_matricula(c.matricula) == matricula])
        if len(por_matricula) == 1:
            return Resultado(ENCONTRADA, por_matricula[0], criterio="matrícula")

    por_nome = _unicos([c for c in contas if nome_norm and nome_norm in c.nomes_norm])
    if len(por_nome) == 1:
        conta = por_nome[0]
        if matricula and conta.matricula and normalizar_matricula(conta.matricula) != matricula:
            # mesmo nome, matrícula diferente: é um homônimo, não a pessoa desligada
            return Resultado(NAO_ENCONTRADA, candidatos=[conta], criterio="nome com matrícula diferente")
        return Resultado(ENCONTRADA, conta, criterio="nome")
    if len(por_nome) > 1:
        return Resultado(AMBIGUA, candidatos=por_nome, criterio="nome")

    alvo = _partes(nome_norm)
    if aceitar_nome_parcial and len(alvo) >= 2:
        parciais = _unicos([c for c in contas if _bate_parcial(c, alvo)])
        if len(parciais) == 1:
            return Resultado(ENCONTRADA, parciais[0], criterio="nome parcial")
        if len(parciais) > 1:
            return Resultado(AMBIGUA, candidatos=parciais, criterio="nome parcial")

    # Nenhuma igual: sugere nomes parecidos, só para o chamado (o robô não age sobre eles).
    return Resultado(NAO_ENCONTRADA, candidatos=parecidos(contas, nome_norm))
