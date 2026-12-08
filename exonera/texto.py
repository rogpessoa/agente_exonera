"""Normalização de nomes e números de atos, usada para comparar registros."""

import re
import unicodedata


def sem_acentos(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in texto if not unicodedata.combining(c))


def normalizar_nome(nome: str) -> str:
    """'  Lía  Moura de Oliveira ' -> 'LIA MOURA DE OLIVEIRA'."""
    nome = sem_acentos(nome).upper()
    nome = re.sub(r"[^A-Z ]", " ", nome)
    return re.sub(r"\s+", " ", nome).strip()


def normalizar_ato(ato: str) -> str:
    """'Decreto nº 24.531' -> 'DECRETO 24531'; 'PORTARIA Nº 328/2026' -> 'PORTARIA 328/2026'."""
    ato = sem_acentos(ato).upper()
    ato = re.sub(r"\bN\s*[O0º°.]?\s*(?=\d)", " ", ato)
    ato = re.sub(r"(?<=\d)\.(?=\d)", "", ato)
    ato = re.sub(r"[^A-Z0-9/ ]", " ", ato)
    return re.sub(r"\s+", " ", ato).strip()


def normalizar_matricula(valor) -> str:
    """Matrículas chegam como 123456, 123456.0 ou '123456'."""
    if valor is None or valor == "":
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    texto = str(valor).strip()
    if re.fullmatch(r"\d+\.0+", texto):
        texto = texto.split(".")[0]
    return re.sub(r"\D", "", texto)
