# Radar de Desligamentos (agente_exonera)

Automação do fluxo de desligamentos da PMVC. Reúne as **exonerações e rescisões do
Diário Oficial** e os **desligamentos de estagiários** da planilha do núcleo de estágio
num **Registro de Desligamentos**, e avisa a equipe no Cetizap.

## O que o robô faz

A cada execução:

1. **Diário Oficial** — lê a página inicial do DOM, pega as edições ainda não processadas
   (inclusive edições extras do mesmo dia), baixa o PDF e manda para a IA só as páginas
   dos decretos e portarias (+ a página seguinte de cada uma). A IA devolve JSON com
   as **exonerações** e **rescisões de contrato** (comissões, conselhos, cessões etc. são ignorados).
   Todo exonerado é desligado, inclusive quem é renomeado para outro cargo: se a pessoa
   continuar na Prefeitura e precisar dos acessos, ela pede por chamado.
2. **Estagiários** — lê a aba `DESLIGADOS`, coluna `DESLIGAMENTO`, da planilha do Núcleo de
   Estágio. O desligamento só vale quando a data chega; antes disso fica `AGENDADO`.
   Desligamentos anteriores à data de corte (padrão: dia da primeira execução) são histórico.
3. **Desligamento (dia 0)** — para cada pessoa:
   - **Google:** suspende a conta, troca a senha por uma aleatória e encerra as sessões;
   - **GLPI:** desativa o usuário;
   - **Cetizap:** exclui o usuário.

   O robô só age quando acha **uma** conta que bate com certeza (mesmo e-mail, mesma
   matrícula ou mesmo nome completo). Nunca mexe em admins (Google e Cetizap) nem nas
   contas de `CONTAS_PROTEGIDAS`. Nome não encontrado ou com mais de uma conta fica para
   a equipe, indicado no chamado.
4. **Chamado no GLPI** — um chamado por dia com todos os desligados, no **texto tradicional**
   que a equipe já usava (nada sobre a automação). Se o robô rodar de novo no mesmo dia e achar
   mais gente, acrescenta um acompanhamento. O resultado das ações automáticas (e os casos ⚠️
   para conferir, como nomes parecidos) vai só no WhatsApp da equipe.
5. **D+30** — 30 dias depois, para cada conta Google suspensa pelo robô:
   - se a equipe **reativou** a conta nesse período (a pessoa pediu os acessos de volta),
     ela é **mantida**;
   - senão, o robô copia o e-mail para a **conta de arquivo** (um marcador por pessoa),
     transfere o Drive e move a pasta para o **drive compartilhado do ano**, confere se nada
     ficou para trás e **exclui a conta**, liberando a licença.

   Para ler o Gmail, a conta precisa estar ativa: o robô a reativa só durante a cópia (a senha
   já é aleatória desde o dia 0) e a suspende de novo se precisar parar no meio. O que não
   terminar continua na próxima execução.
6. **Aviso no Cetizap** e **espelho do registro** no Google Sheets.

| Status | Significado |
|---|---|
| `AGENDADO` | Data de desligamento ainda não chegou |
| `DETECTADO` | Desligamento valendo, ações ainda não feitas |
| `PROCESSADO` | Ações do dia 0 feitas e chamado aberto |
| `EXCLUIDO` | D+30: e-mail e Drive arquivados, conta excluída |
| `MANTIDO` | D+30: a equipe reativou a conta, não foi excluída |
| `ENCERRADO` | D+30: não havia conta Google para arquivar |

Com `ACOES_MODO=simular` (padrão) ou `--dry-run`, o robô consulta os sistemas de verdade,
mas não altera nada e não abre chamado: só mostra o que faria. O D+30 tem uma chave
própria, `EXCLUSAO_MODO`, também `simular` por padrão.

## Configuração dos sistemas

**Google**
1. No projeto do Google Cloud, ative **Admin SDK API** (inclui a transferência de dados),
   **Google Sheets API**, **Google Drive API** e **Gmail API**.
2. Função de admin para a conta de serviço. No Admin console, *Conta > Funções de administrador*:
   - só dia 0: a função pré-definida **Admin de gerenciamento de usuários** basta;
   - com D+30: crie uma função personalizada (ex.: "Radar de Desligamentos") com os privilégios de
     **Usuários** (ler, atualizar, suspender, excluir, forçar saída) e de **Transferência de dados**.

   Em seguida, *Atribuir contas de serviço* e informe o e-mail da conta de serviço. Essas funções
   não alcançam contas de administradores.
3. Só para o D+30: *Segurança > Controles de API > Delegação em todo o domínio*, adicione o
   **ID do cliente** da conta de serviço (campo `client_id` do JSON) com os escopos:
   ```
   https://www.googleapis.com/auth/gmail.readonly,https://www.googleapis.com/auth/gmail.insert,https://www.googleapis.com/auth/gmail.labels,https://www.googleapis.com/auth/drive
   ```
4. Só para o D+30: crie a **conta de arquivo** (licença Enterprise, para usar o armazenamento do
   pool), coloque-a em `ARQUIVO_CONTA` e confirme que ela pode criar drives compartilhados.
5. Compartilhe a planilha do Núcleo (leitor) e a do registro (editor) com o e-mail da conta de serviço.

**GLPI**
1. *Configurar > Geral > API*: ative a API REST e o login com token; crie um cliente de API
   (gera o `App-Token`), de preferência restrito ao IP do servidor do robô.
2. Crie um usuário para o robô com perfil que possa abrir chamados e editar usuários e gere o
   token de API dele (Preferências > Chaves de acesso remoto).
3. Anote os IDs da categoria, da entidade e dos grupos (aparecem na URL ao abrir cada um).

**Cetizap**
1. Crie um usuário **admin** para o robô, com horário de trabalho 00:00–23:59 e sem filas.
2. `CETIZAP_API_URL` é o endereço do **backend** (a API), não o da tela de atendimento.

## Instalação

```bash
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
cp .env-example .env   # e preencha
```

Google: crie uma conta de serviço no Google Cloud com a **Google Sheets API** e a **Google Drive API** ativadas
(o Drive é necessário porque a planilha do núcleo é um .xlsx guardado no Drive),
baixe o JSON e aponte `GOOGLE_CREDENCIAIS` para ele. Depois, **ou** compartilhe a planilha
do núcleo de estágio (leitura) e a planilha do registro (edição) com o e-mail da conta de
serviço, **ou** use delegação em todo o domínio com `GOOGLE_IMPERSONAR`.

## Uso

```bash
python bot_exonera.py                 # execução normal (cron, 1x por dia)
python bot_exonera.py --dry-run       # simula: consulta tudo, não altera nada, não envia WhatsApp
python bot_exonera.py --dry-run --detalhes   # + o trecho de cada ato usado pela IA
python bot_exonera.py --dry-run --sem-dom --xlsx planilha.xlsx --hoje 2026-11-27
```

Exemplo de cron (todo dia às 9h e às 17h, para pegar edições publicadas mais tarde):

```
0 9,17 * * * cd /caminho/agente_exonera && venv/bin/python bot_exonera.py >> radar.log 2>&1
```

## Testar o D+30 antes de ligar

```bash
python testar_d30.py                     # confere permissões e delegação (não altera nada)
python testar_d30.py --conta-teste teste.radar@pmvc.ba.gov.br --excluir-de-verdade
                                         # processo completo numa conta de teste descartável
```

## Testes

```bash
pip install pytest && python -m pytest
```
