"""Lista os IDs do GLPI que vão no .env: categorias, grupos e entidades.

Uso (na pasta do robô, com o venv ativo):
    python listar_ids_glpi.py
    python listar_ids_glpi.py exonera      # filtra pelo nome

Usa GLPI_API_URL, GLPI_APP_TOKEN e GLPI_USER_TOKEN do .env. Só lê; não altera nada.
"""

import sys

from exonera import config as configuracao
from exonera.sistemas.glpi import ClienteGLPI


def main():
    filtro = " ".join(sys.argv[1:]).lower()
    cfg = configuracao.carregar()
    faltando = [n for n, v in (("GLPI_API_URL", cfg.glpi_api_url), ("GLPI_APP_TOKEN", cfg.glpi_app_token),
                               ("GLPI_USER_TOKEN", cfg.glpi_user_token)) if not v]
    if faltando:
        sys.exit(f"Preencha no .env: {', '.join(faltando)}")

    glpi = ClienteGLPI(cfg.glpi_api_url, cfg.glpi_app_token, cfg.glpi_user_token, cfg.glpi_verificar_ssl)
    glpi.abrir()
    try:
        for titulo, tipo, extra in (
            ("CATEGORIAS (GLPI_CATEGORIA_ID)", "ITILCategory", None),
            ("GRUPOS (GLPI_GRUPOS_IDS) — só os que podem ser atribuídos servem", "Group", "is_assign"),
            ("ENTIDADES (GLPI_ENTIDADE_ID)", "Entity", None),
        ):
            itens = glpi._pedir("GET", tipo, params={"range": "0-1999"}) or []
            print(f"\n=== {titulo} ===")
            for i in sorted(itens, key=lambda x: str(x.get("completename") or x.get("name"))):
                nome = i.get("completename") or i.get("name") or ""
                if filtro and filtro not in nome.lower():
                    continue
                marca = ""
                if extra:
                    marca = "" if i.get(extra) else "   (NÃO pode ser atribuído)"
                print(f"{i['id']:>6}  {nome}{marca}")
        print(f"\nUsuários ativos visíveis para este token: {len({c.id for c in glpi.usuarios_ativos()})}")
    finally:
        glpi.fechar()


if __name__ == "__main__":
    main()
