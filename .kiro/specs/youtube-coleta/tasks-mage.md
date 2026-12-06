# Tarefas — Mage (`vtrack-consumidor`) — Revisão da coleta do YouTube (issue #49)

Requisitos e design: `requirements.md` (req. 4 a 10) e `design.md` (seção "Mage").
Depende da parte da Capitu (`tasks-capitu.md`) já em produção: as chaves `busca_inicio`/`busca_fim` em `GET /api/termos/3` e o `POST /api/youtube_proc/{termo_id}`.

## 0. Antes de começar
- [x] 0.1 Regra de busca e checkpoint (Decisão 1)
  - Decidido (03/12): desenho da issue atualizada em 30/11, com status `'I'` e sem janelas. A janela fixa de 7 dias, implementada e testada em 30/11, foi substituída.
- [ ] 0.2 Conferir no Google Cloud a cota real de `search.list` por chave e quantas chaves existem em `youtube_keys.json` (Pendência 1)
- [ ] 0.3 Decidir com o Josir onde ficam os documentos dos 8 projetos sem prefixo: `vtrack-prod-*` ou um prefixo próprio, e se o Gestão lê esse índice (Pendência 4)

## 1. Implementação
- [x] 1. Juntar `utils/youtube/` em `utils/youtube.py` e ajustar os imports de `channels.py` e `update_data_youtube_channel_api.py`
  - Feito (30/11), ainda sem commit. Sobrou o `.pyc` órfão `data_loaders/__pycache__/youtube_consumidor_api.cpython-310.pyc`, que deve ser apagado.
- [x] 2. Remover o pipeline antigo `youtube_consumer` e os blocos dele
  - Feito (30/11), ainda sem commit.
- [x] 3. `utils/capitu.py`: repassar `busca_inicio`, `busca_fim` e `status`; criar `registrar_youtube_proc` (req. 4.1, 8)
- [x] 4. `utils/youtube.py` (`APIKeyRotator`): `order='date'` no `search.list` (req. 4.4); `execute_with_rotation` só rotaciona em erro de cota, e os outros `HttpError` sobem para falhar o termo (req. 10)
  - Feito (30/11): os motivos do erro são lidos de `error_details` ou, se não vierem, do corpo da resposta (`_motivos_erro`). Um 403 que não é de cota (ex.: `forbidden`) também é relançado.
- [x] 5. `utils/youtube.py` (coleta e `YoutubeApi`): `_coletar_termo` por termo, com limite de 500 e `truncado`; `LimiteAtingido` com as linhas parciais (req. 5, 8.5)
  - Feito (30/11): `listar_videos` e `_iter_youtube_rows` foram removidos.
- [x] 6. `custom/youtube_vtracker.py`: laço por termo com janela, sem Postgres, validação do prefixo, id `yt:{video}` (um por vídeo, Decisão 8), envio antes do checkpoint, falhas por termo e XMPP (req. 4, 6, 7, 8)
  - Feito (30/11): o código do datalake foi removido do bloco (o git guarda o histórico).
  - Se todas as chaves já estiverem esgotadas ao iniciar, o bloco avisa por XMPP e termina sem erro, como na cota esgotada no meio da execução.
  - Os overrides `dt_inicio`/`dt_fim` valem para todos os termos da execução; use-os junto com `termo_ids`.
- [x] 7. Kwargs `termo_ids`, `max_termos`, `dry_run`, `opensearch_profile`, `capitu_profile`, `janela_dias`, `max_por_termo`; remover `max_registros` (req. 5.3, 9)
- [x] 8. `io_config.yaml` local: perfil `opensearch-local` ativo (Pendência 5)
  - Feito (30/11): o `io_config.yaml` local já apontava `opensearch-prod` para o OpenSearch do docker, e ganhou também `opensearch-local` com os mesmos valores. O arquivo não é versionado.
  - Num teste local, o índice de cotas (`youtube_account_limits`) também fica no OpenSearch local. As chamadas à API do YouTube, porém, gastam a cota real das chaves.
- [x] 8.1 Verificação com mocks (sem YouTube, Capitu ou OpenSearch reais), rodada no container do Mage: `utils` (7 grupos) e bloco (62 checagens), tudo OK. Os scripts ficaram no scratchpad da sessão, fora do repositório.
- [x] 9. Verificação manual local, ponta a ponta (design, "Mage", passos 1 a 5)
  - Feito (30/11), passos 1 a 3 do design: trigger `@once` "Teste local - projeto 91" no Mage, com a API real do YouTube, a Capitu local (`runserver :8000`) e o OpenSearch local.
    - 3 termos com janela de 7 dias, 109 vídeos coletados (1, 23 e 85), 0 erros, nenhum truncado; cota contada: 309.
    - 108 documentos em `capitu-2026-11-1`: um vídeo do Deworming veio repetido nas duas páginas da busca e virou um documento só (`yt:{video}`).
    - Na Capitu, `ult_data` ficou no fim da janela de cada termo, com status `A`, e há 3 `Processamento` "Importação Youtube" concluídos.
  - Gestão local (worktree `gestao-minerva-issue40`, branch `feature/indice-projeto`, porta 8001): o link "Ver resultado" do projeto 91 (`ds=telegram&idx=capitu`) abre o dashboard e o dataset com os vídeos. O DataSource `telegram` do banco local do worktree foi apontado para o OpenSearch local (há cópia do banco anterior).
  - Os passos 4 (`truncado`) e 5 (erro 400) não foram rodados contra a API real; estão cobertos só pela verificação com mocks.
  - O trigger "Teste local - projeto 91" está em `pipelines/youtube_to_vtrack/triggers.yaml` e deve sair antes do commit. O trigger "A cada 4 horas" fica, inativo.
  - Capitu: `runserver` na porta 8000 do host com `twitsearch/local.py`, que tem o token do Mage em `AUTH_KEYS` e `host.docker.internal` em `ALLOWED_HOSTS`. O container `web` (8081) não serve, porque o `docker/local_docker.py` tem `AUTH_KEYS = {}`.
  - Projeto 91 carregado pelo seed local (`docker/seeds/projeto91_youtube.py`, fora do git).

## 1.1 Revisão de 03/12 — desenho da issue atualizada (status `'I'`, Decisão 1)
As tarefas 3, 5, 6, 7 e 9 acima foram feitas com a janela de 7 dias. Esta revisão adapta o que muda.
- [x] R1. `utils/capitu.py`: `registrar_youtube_proc(..., limite=False, ...)` manda `limite` no lugar de `truncado` (req. 3.3)
- [x] R2. `utils/youtube.py`: `_coletar_termo` devolve `(rows, limite)` (antes `truncado`), com a mesma regra (req. 5.2)
- [x] R3. `custom/youtube_vtracker.py`: busca a faixa inteira da Capitu, sem janela; `dt_final` conforme a Decisão 9; remove o kwarg `janela_dias`; `limite` no lugar de `truncado` nos totais e nos logs (req. 4.2, 8.2, 9.5)
  - Feito (03/12): `calcular_dt_final` aplica a Decisão 9. Com `limite` e nenhum vídeo datado, usa o fim da faixa e avisa no log. Em `por_termo`, as chaves passaram a `busca_inicio`, `busca_fim`, `limite` e `dt_final`.
- [ ] R4. Verificação com mocks atualizada (scripts no scratchpad) e verificação local ponta a ponta (design, "Mage", passos 1 a 4), incluindo um estouro forçado com `max_por_termo` baixo
  - Mocks feitos (03/12): utils OK, bloco com 72 checagens OK.
  - Ponta a ponta (04/12), projeto 91 local: faixas inteiras sem limite (628 e 550 vídeos, termos chegando a `'C'`, reabertura com `dtfinal` +2 meses); limite forçado com `max_por_termo=100` no Deworming (`'I'` com `dt_final` = vídeo mais antigo gravado; a 2ª execução voltou a `dtinicio` e recoletou cerca de 52 de 100 vídeos, Pendências 6 e 7).
- [ ] R5. Tirar o trigger "Teste local - projeto 91" do `triggers.yaml` antes do commit, e trocar a variável `janela_dias` do trigger "A cada 4 horas" (deixa de existir)
  - `janela_dias` removido dos dois triggers (03/12). O trigger de teste continua no arquivo até o fim dos testes locais.

## 1.2 Correção de 04/12 — `topo` (Decisão 10)
- [x] C1. `registrar_youtube_proc(..., busca_fim=None, ...)` manda `busca_fim` no payload; o bloco passa `rfc3339(before)` (req. 8.2)
- [x] C2. Verificação com mocks e teste local com `max_por_termo=100` no Deworming, até o termo chegar a `'C'` sem recoletar (design, "Mage", passo 4)
  - Feito (04/12). Mocks: utils OK e bloco com 73 checagens OK.
  - Ponta a ponta, Deworming de 01/06 a 01/07/2025, partindo de `ult_data` = 01/06, com `max_por_termo=100`:
    - execução 1: faixa 01/06 → 01/07, 100 vídeos, quebra em 16/06; ficou `'I'`, com `inicio_pendente` = 01/06 e `topo` = 01/07;
    - execução 2: faixa 01/06 → 16/06 (antes da correção, ia de 01/01), 100 vídeos, quebra em 02/06; o `ult_data` recuou e os campos ficaram;
    - execução 3: faixa 01/06 → 02/06, 29 vídeos, sem limite; `ult_data` = `topo` = 01/07, campos limpos, `'C'`, e o termo saiu da lista.
  - Nenhuma busca fora de junho, ou seja, nada de histórico recoletado.

## 1.3 Tamanho máximo da faixa — `MAX_DIAS_FAIXA` (Decisão 11, Pendência 9)
- [x] M1. Constante `MAX_DIAS_FAIXA = 7` e `cortar_faixa` em `custom/youtube_vtracker.py`: para frente fora do `'I'`, de trás para frente no `'I'`; pedaço `'I'` completo com trecho faltando vai como `limite = true` com `dt_final` = início do pedaço
  - Feito (04/12): verificação com mocks com 85 checagens OK, incluindo `None` e a constante ausente (faixa inteira).
- [x] M2. Teste local: medir a perda comparando uma semana já coletada por faixa longa, e percorrer um `'I'` de trás para frente até `'C'`
  - Feito (04/12), Deworming:
    - **Perda:** a semana de 01/04 a 08/04/2025 tinha 45 vídeos, vindos da faixa longa 01/04 → 01/06. A busca de 7 dias trouxe 92, e a semana ficou com 93. O trecho de 08/04 a 22/04 passou de 125 para 229. A faixa longa perdia cerca de metade dos vídeos.
    - **Modo `'I'` de trás para frente** (`inicio_pendente` = 08/04, `ult_data` = 22/04, `topo` = 01/07):
      - 1ª execução: buscou 15/04 → 22/04 (116 vídeos, sem estouro) e mandou `limite = true` com `dt_final` = 15/04; a Capitu só recuou o `ult_data`.
      - 2ª execução: buscou 08/04 → 15/04 (120 vídeos) e mandou `limite = false`; o `ult_data` foi para o `topo` (01/07), os campos foram limpos e o termo ficou `'C'`.

## 1.4 Revisão do autor (06/12) — log por bloco e cota por chamada
- [x] A1. Log de cada bloco de 7 dias: faixa pendente, bloco da execução e direção, chamadas com a cota e resultado do bloco (`descrever_bloco` em `custom/youtube_vtracker.py`)
- [x] A2. Cota por chamada, com ou sem resultado: `CUSTO_SEARCH = 100` e `CUSTO_VIDEOS = 1` em `utils/youtube.py` (`APIKeyRotator._contar`); `cota_gasta` nos totais (Pendência 1)
  - Verificação com mocks (06/12): busca vazia desconta 100; termo com 2 páginas gasta 202; troca de chave com o custo real. Script no scratchpad da sessão, fora do repositório.
- [x] A3. Mantido um bloco por termo em cada execução (Decisão 11); o autor sugeriu vários blocos por execução
- [x] A5. Blocos sempre do mais recente para o mais antigo, em qualquer status (`cortar_faixa` sem o parâmetro `status`); bloco completo com trecho faltando vai como `limite = true` e `dt_final` = início do bloco também fora do `'I'` (Decisão 11)
  - Verificação com mocks (06/12): faixa de 61 dias em `'A'` → bloco 25/05 → 01/06, `limite = true`, `dt_final` = 25/05, `busca_fim` = 01/06; faixa de 3 dias → inteira, `limite = false`; `'I'` como antes. A Capitu não muda.
- [x] A4. Verificação local com a API real: conferir o log, a cota em `youtube_account_limits` e um termo atrasado indo de `'A'` a `'I'` e voltando, com o `topo`, até `'C'`
  - Feito (06/12), Deworming (92089) reaberto com `ult_data` = 10/06/2025 e `'A'` (21 dias, 3 blocos até o `dtfinal` de 01/07), Capitu local e OpenSearch local:
    - execução 1: bloco 24/06 → 01/07, 92 vídeos, 2 buscas (202 de cota); `'A'` → `'I'`, `inicio_pendente` = 10/06, `topo` = 01/07, `ult_data` = 24/06;
    - execução 2: bloco 17/06 → 24/06, 93 vídeos; continua `'I'`, `ult_data` = 17/06; a cota continuou do valor gravado (302 → 404);
    - execução 3: bloco 10/06 → 17/06, 46 vídeos, 1 busca (101); `ult_data` = `topo` = 01/07, campos limpos, `'C'`;
    - estouro com `max_por_termo=50` (reaberto em 10/06): bloco 24/06 → 01/07, `limite = true` com `dt_final` = 26/06 16:19 (vídeo mais antigo gravado), `'I'` com `topo` = 01/07. Depois, o termo foi devolvido a `'C'` à mão.
  - O bloco foi rodado direto no container (`docker exec ... python`, com `MAGE_REPO_PATH=/workspace/default_repo`), sem trigger.
  - Repetido pelo próprio Mage (06/12), com os logs na interface: trigger `@once` "Teste revisao autor - Deworming" (renomeado com 2 e 3 a cada execução, com reinício do container) e as mesmas três execuções: `'A'` → `'I'` (24/06) → `'I'` (17/06) → `'C'` (01/07), com 202, 202 e 101 de cota.
  - Para rodar de novo, o trigger `@once` precisa de um nome novo e de um reinício do Mage: o Mage só lê o `triggers.yaml` ao subir, e um `@once` com nome já usado não roda de novo. O trigger de teste sai do `triggers.yaml` antes do commit.

## 2. Primeira execução em produção
- [ ] 10. Rodar `youtube_to_vtrack` com `termo_ids` de 1 ou 2 termos (ex.: projeto 91: `92060,92076,92089`) e acompanhar a cota no índice `youtube_account_limits`
- [ ] 11. Aumentar aos poucos com `max_termos`; só então criar o trigger do `youtube_to_vtrack` (hoje ele não tem `triggers.yaml`)

## Pendências (fora desta entrega — ver requirements.md)
- [ ] P1. Ajustar a contagem de cota do `APIKeyRotator` ao modelo real (Pendência 1)
- [ ] P2. Acompanhar termos que alternam entre `'A'` e `'I'` (Pendência 6) e termos cortados que voltam a `dtinicio` (Pendência 7); se acontecer, avaliar o segundo marcador no `TermoStatus`
- [ ] P3. Confirmar com o autor se o bruto continua fora do datalake (Pendência 8)
