"""Configuração lida do .env (veja .env-example)."""

import os
from dataclasses import dataclass, field
from datetime import date

from dotenv import load_dotenv


def _bool(valor: str, padrao: bool = False) -> bool:
    if valor is None or valor == "":
        return padrao
    return valor.strip().lower() in {"1", "true", "sim", "s", "yes"}


def _lista(valor: str, minusculo: bool = True) -> list | set:
    itens = [x.strip() for x in (valor or "").split(",") if x.strip()]
    return {x.lower() for x in itens} if minusculo else itens


def _data(valor: str):
    return date.fromisoformat(valor) if valor else None


@dataclass
class Config:
    # Diário Oficial
    dom_url: str = "https://dom.pmvc.ba.gov.br"
    dom_verificar_ssl: bool = False
    dom_data_inicio: date | None = None  # edições anteriores são ignoradas

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"

    # Planilha do núcleo de estágio
    estagio_planilha_id: str = ""
    estagio_aba: str = "DESLIGADOS"
    estagio_xlsx: str = ""  # alternativa local à planilha Google (testes)
    estagio_data_corte: date | None = None  # desligamentos anteriores = histórico

    # Google (conta de serviço)
    google_credenciais: str = ""
    google_impersonar: str = ""  # usuário para delegação em todo o domínio (opcional)
    google_dominio: str = "pmvc.ba.gov.br"

    # Registro
    registro_db: str = "registro.db"
    registro_planilha_id: str = ""  # espelho do registro no Google Sheets (opcional)
    registro_aba: str = "Registro"

    # Ações automáticas
    acoes_modo: str = "simular"  # "simular" (só mostra) ou "executar"
    contas_protegidas: set = field(default_factory=set)
    google_acoes: bool = True

    # D+30: arquivamento e exclusão
    exclusao_modo: str = "simular"  # "simular" ou "executar"
    dias_ate_exclusao: int = 30
    arquivo_conta: str = ""  # conta que recebe e-mails e Drive dos desligados
    arquivo_drive_prefixo: str = "Arquivo de Desligados"
    arquivo_marcador: str = "Desligados"
    arquivo_tempo_max_min: float = 90

    # GLPI (API REST legacy: .../apirest.php)
    glpi_api_url: str = ""
    glpi_app_token: str = ""
    glpi_user_token: str = ""
    glpi_verificar_ssl: bool = True
    glpi_tipo_chamado: int = 2  # 1 = incidente, 2 = requisição
    glpi_categoria_id: int = 0
    glpi_entidade_id: int | None = None
    glpi_grupos_ids: list = field(default_factory=list)
    glpi_localizacao_id: int = 0
    glpi_tecnico: str = ""      # login, nome ou ID do técnico atribuído ao chamado
    glpi_status_chamado: int = 2  # 1 novo, 2 em atendimento (atribuído), 3 planejado, 4 pendente
    chamado_solicitante: str = "CTI"
    chamado_telefone: str = ""

    # Cetizap (API do backend)
    cetizap_api_url: str = ""
    cetizap_email: str = ""
    cetizap_senha: str = ""
    cetizap_verificar_ssl: bool = True

    # WhatsApp (Evolution API -> Cetizap)
    enviar_whatsapp: bool = True
    evolution_url: str = ""
    evolution_instancia: str = ""
    evolution_api_key: str = ""
    whatsapp_destino: str = ""

    extras: dict = field(default_factory=dict)


def carregar() -> Config:
    load_dotenv(override=True)  # o .env manda, mesmo se a variável já existir no sistema
    e = os.getenv
    return Config(
        dom_url=(e("DOM_URL") or "https://dom.pmvc.ba.gov.br").rstrip("/"),
        dom_verificar_ssl=_bool(e("DOM_VERIFICAR_SSL"), False),
        dom_data_inicio=_data(e("DOM_DATA_INICIO")),
        openai_api_key=e("OPENAI_API_KEY", ""),
        openai_model=e("OPENAI_MODEL") or "gpt-4o-mini",
        estagio_planilha_id=e("ESTAGIO_PLANILHA_ID", ""),
        estagio_aba=e("ESTAGIO_ABA") or "DESLIGADOS",
        estagio_xlsx=e("ESTAGIO_XLSX", ""),
        estagio_data_corte=_data(e("ESTAGIO_DATA_CORTE")),
        google_credenciais=e("GOOGLE_CREDENCIAIS", ""),
        google_impersonar=e("GOOGLE_IMPERSONAR", ""),
        google_dominio=(e("GOOGLE_DOMINIO") or "pmvc.ba.gov.br").strip().lower(),
        registro_db=e("REGISTRO_DB") or "registro.db",
        registro_planilha_id=e("REGISTRO_PLANILHA_ID", ""),
        registro_aba=e("REGISTRO_ABA") or "Registro",
        acoes_modo=(e("ACOES_MODO") or "simular").strip().lower(),
        contas_protegidas=_lista(e("CONTAS_PROTEGIDAS")),
        google_acoes=_bool(e("GOOGLE_ACOES"), True),
        exclusao_modo=(e("EXCLUSAO_MODO") or "simular").strip().lower(),
        dias_ate_exclusao=int(e("DIAS_ATE_EXCLUSAO") or 30),
        arquivo_conta=(e("ARQUIVO_CONTA") or "").strip().lower(),
        arquivo_drive_prefixo=e("ARQUIVO_DRIVE_PREFIXO") or "Arquivo de Desligados",
        arquivo_marcador=e("ARQUIVO_MARCADOR") or "Desligados",
        arquivo_tempo_max_min=float(e("ARQUIVO_TEMPO_MAX_MIN") or 90),
        glpi_api_url=(e("GLPI_API_URL") or "").rstrip("/"),
        glpi_app_token=e("GLPI_APP_TOKEN", ""),
        glpi_user_token=e("GLPI_USER_TOKEN", ""),
        glpi_verificar_ssl=_bool(e("GLPI_VERIFICAR_SSL"), True),
        glpi_tipo_chamado=int(e("GLPI_TIPO_CHAMADO") or 2),
        glpi_categoria_id=int(e("GLPI_CATEGORIA_ID") or 0),
        glpi_entidade_id=int(e("GLPI_ENTIDADE_ID")) if e("GLPI_ENTIDADE_ID") else None,
        glpi_grupos_ids=[int(x) for x in _lista(e("GLPI_GRUPOS_IDS"), minusculo=False)],
        glpi_localizacao_id=int(e("GLPI_LOCALIZACAO_ID") or 0),
        glpi_tecnico=e("GLPI_TECNICO", "").strip(),
        glpi_status_chamado=int(e("GLPI_STATUS_CHAMADO") or 2),
        chamado_solicitante=e("CHAMADO_SOLICITANTE") or "CTI",
        chamado_telefone=e("CHAMADO_TELEFONE", ""),
        cetizap_api_url=(e("CETIZAP_API_URL") or "").rstrip("/"),
        cetizap_email=e("CETIZAP_EMAIL", ""),
        cetizap_senha=e("CETIZAP_SENHA", ""),
        cetizap_verificar_ssl=_bool(e("CETIZAP_VERIFICAR_SSL"), True),
        enviar_whatsapp=_bool(e("ENVIAR_WHATSAPP"), True),
        evolution_url=(e("EVOLUTION_API_URL") or "").rstrip("/"),
        evolution_instancia=e("EVOLUTION_INSTANCE", ""),
        evolution_api_key=e("EVOLUTION_API_KEY", ""),
        whatsapp_destino=e("WHATSAPP_DESTINO", ""),
    )
