# Requisitos — Revisão da coleta do YouTube (issue #49)

## Introdução
Funcionalidade que cruza dois sistemas:

- **Capitu** (este repositório, `twitsearch`): cadastra projetos e termos e controla o andamento de cada termo por rede (`TermoStatus`).
- **Mage** (repositório irmão `vtrack-consumidor`): o pipeline `youtube_to_vtrack` (bloco único `custom/youtube_vtracker.py`) busca os vídeos na YouTube Data API v3 e os grava no OpenSearch.

> **Revisão de 03/12/2026.** A issue foi atualizada pelo autor em 30/11/2026. A coleta deixa de usar janelas de tempo e passa a usar o controle por status `'I'` descrito na issue (Decisão 1). Esta spec segue esse desenho.

### Como funcionava antes desta issue
- O Mage chamava `GET /api/termos/3` (3 = YouTube) e buscava **todos** os termos na mesma janela: as **últimas 4 horas** (`get_date_range`), ou `dt_inicio`/`dt_fim` passados à mão. A data de início de cada termo e o andamento da coleta não eram considerados.
- Não havia limite por termo, só o `max_registros`, que valia para a execução inteira.
- O bloco gravava o JSON bruto no datalake (Postgres: `processo`, `youtube_video`, `fila_youtube`).
- O índice era fixo: `'vtrack-teste'`.
- O `search.list` era chamado **sem `order`**, então a API ordenava por **relevância**.
- O id do documento era `yt:{video_id}` (continua assim, Decisão 8).
- A Capitu não ficava sabendo o que foi coletado: não havia checkpoint nem `Processamento` para o YouTube.
- O campo `TermoStatus.ult_data` existia no model (commit `f6bf2a5`), mas **sem migração**.

### Como a API do YouTube ordena (documentação oficial do `search.list`)
- `order=date`: "Resources are sorted in **reverse chronological order**". Ou seja, do mais novo para o mais antigo.
- O padrão é `relevance`, e **não existe ordem crescente por data**.
- `publishedAfter` e `publishedBefore` usam RFC 3339 (`1970-01-01T00:00:00Z`) e incluem as duas pontas.
- A própria documentação avisa que, com ordem diferente de `relevance` e com filtro de data, o resultado pode vir menor ou incompleto.

### O desenho da issue (versão de 30/11/2026)
Como a API devolve do mais novo para o mais antigo, quando a busca de um termo estoura o limite de 500, tudo entre o último vídeo gravado e o fim da busca já foi coletado. Falta só o trecho mais antigo. A issue usa o status `'I'` do `TermoStatus` para isso:

| Situação do `TermoStatus` (YouTube) | Faixa devolvida pela Capitu |
|---|---|
| não existe | `termo.dtinicio` → fim |
| status `'I'` (a última busca estourou o limite) | `termo.dtinicio` → `ult_data` (o vídeo mais antigo gravado) |
| outro status | `ult_data` → fim |

O fim é `termo.dtfinal` quando ela já passou; senão, agora.

Exemplo, termo de 28/11 a 30/11:
1. A 1ª execução busca 28/11 → 30/11 e estoura em 29/11 10:00. A Capitu grava `ult_data = 29/11 10:00` e status `'I'`.
2. A 2ª execução busca 28/11 → 29/11 10:00 e termina sem estourar. A Capitu grava `ult_data = 29/11 10:00` (o fim da faixa) e status `'C'` ou `'A'`.

Os riscos desse desenho estão nas Pendências 6 e 7. O teste local de 04/12 confirmou os dois, e a **Decisão 10** os corrige com dois campos no `TermoStatus`:

| Situação do `TermoStatus` (YouTube) | Faixa devolvida pela Capitu (com a correção) |
|---|---|
| não existe | `termo.dtinicio` → fim |
| status `'I'` | `inicio_pendente` (ou `termo.dtinicio`, se vazio) → `ult_data` |
| outro status | `ult_data` → fim |

No mesmo exemplo, com a correção:
1. A 1ª execução busca 28/11 → 30/11 e estoura em 29/11 10:00. A Capitu grava `ult_data = 29/11 10:00`, `inicio_pendente = 28/11`, `topo = 30/11` e status `'I'`.
2. A 2ª execução busca 28/11 → 29/11 10:00 e termina sem estourar. A Capitu grava `ult_data = topo = 30/11`, limpa os dois campos e põe o status `'C'` ou `'A'`.
3. A 3ª execução busca só 30/11 → agora.

### Produção (`GET /api/termos/3`, 28/11/2026)
- **81 termos em 12 projetos**, todos de projetos ativos.
- **Status** (vinha de `termo.status`, o do Twitter): 40 `'E'`, 40 `'C'` e 1 `'A'`. O Mage antigo não filtrava por status (há um comentário em `utils/capitu.py` explicando o motivo), então coletava os 81.
- **Datas:**
  - 77 termos sem `dtfinal`;
  - `dtinicio`: 72 termos em 2025, 7 entre 2023 e 2026, e **2 em 2010-01-01**;
  - há outros termos com início em 2010 nos projetos 74 e 78;
  - 78 dos 81 termos têm mais de um ano a coletar, com mediana de 515 dias (cerca de 55 mil dias somados).
- **Prefixo:**
  - 61 termos (8 projetos) **sem `prefix`**;
  - os demais usam `vtrack-bolsa` (11), `vtrack-ciencia` (4), `capitu` (3) e `vtrack-prod` (2);
  - todos os prefixos preenchidos passam em `indice_valido`.
- **Buscas:** 7 têm mais de 500 caracteres (até 771), e 12 têm `busca_complementar`, que o Mage junta com `AND`.
- **`ult_processo`:** nulo em todos os termos. Não há como saber, pela API, até onde a coleta antiga chegou.

### Premissas
- `Rede.id = 3` é o YouTube, conforme `/api/redes/` em produção. Constante `REDE_YOUTUBE`.
- `projeto_index` = `Projeto.prefix`. Nos documentos, `monitoramento_id` = `Projeto.id` e `busca_id` = `Termo.id`.
- O pipeline alvo é o `youtube_to_vtrack`. O `youtube_consumer` (o pipeline antigo) já foi removido do repositório.
- A Capitu trabalha com `USE_TZ = True` e `TIME_ZONE = 'America/Sao_Paulo'`. As datas trocadas entre os sistemas são sempre em UTC.

## Requisitos — Capitu

### 1. Migração de `TermoStatus.ult_data`
Critérios de aceite:
1. Uma migração em `core/migrations` SHALL criar a coluna `ult_data` (`DateTimeField`, `null=True`, `blank=True`) em `core_termostatus`.
2. Uma segunda migração SHALL criar `inicio_pendente` e `topo` (`DateTimeField`, `null=True`, `blank=True`) em `core_termostatus` (Decisão 10).
3. O admin do `TermoStatus` (`/admin/core/termostatus/`) SHALL listar as duas redes, com filtro por rede e status, e mostrar `rede`, `ult_data`, `inicio_pendente`, `topo` e `ult_processo`, só para leitura. Antes ele ficava em `telegram/admin.py` e filtrava fixo `rede_id=4`, então os registros do YouTube não apareciam (corrigido em 05/12/2026; o admin passou para `core/admin.py`).

### 2. Faixa de busca no `GET /api/termos/3`
**User story:** Como Mage, quero receber de cada termo do YouTube a faixa de datas que falta coletar.

Critérios de aceite:
1. Para `rede_id == REDE_YOUTUBE`, cada termo SHALL trazer duas chaves novas, em RFC 3339 UTC (`YYYY-MM-DDTHH:MM:SSZ`), calculadas assim:
   - `fim` = `termo.dtfinal` WHEN ela existe e já passou; senão, agora (`timezone.now()`). Isso inclui `dtfinal` vazia: o pseudocódigo da issue deixaria `None` nesse caso;
   - WHEN existe `TermoStatus(termo, rede=YouTube)` com status `'I'` e `ult_data` preenchido: `busca_inicio = inicio_pendente` (ou `termo.dtinicio`, se `inicio_pendente` estiver vazio) e `busca_fim = ult_data`;
   - WHEN existe `TermoStatus` com outro status: `busca_inicio = ult_data` (ou `termo.dtinicio`, se `ult_data` estiver vazio) e `busca_fim = fim`;
   - WHEN não existe `TermoStatus`: `busca_inicio = termo.dtinicio` e `busca_fim = fim`.
2. As chaves atuais `dtinicio` e `dtfinal` (no formato `%Y-%m-%d`) SHALL continuar como estão, para não quebrar outros consumidores.
3. O `status` do termo no YouTube SHALL vir do `TermoStatus` (como no Telegram), e não de `termo.status`, que é o status do Twitter. Sem `TermoStatus`, o status é `'A'`. Assim, os 40 termos com `'C'` e os 40 com `'E'` no Twitter continuam sendo coletados no YouTube (Decisão 6).
4. O termo SHALL ficar fora da lista WHEN `busca_inicio >= busca_fim`. Isso já cobre os termos concluídos, sem consultar o status gravado. WHEN o termo volta a ter faixa (ex.: `dtfinal` aumentada depois de concluído) THEN ele SHALL voltar à lista com status `'A'`, mesmo que o `TermoStatus` ainda diga `'C'`; o próximo `youtube_proc` acerta o status (req. 3.7).
5. Para o YouTube, SHALL ficar fora da lista os termos de projetos que não estão ativos (`projeto.status != 'A'`: concluídos e interrompidos), para não gastar cota (Decisão 5, a confirmar). As outras redes continuam excluindo só `'C'`, como hoje.
6. A ordem dos termos do YouTube SHALL seguir a **Decisão 3**.
7. As outras redes (Twitter, Telegram) SHALL ter a resposta inalterada.

### 3. Novo endpoint `POST /api/youtube_proc/{termo_id}`
**User story:** Como Mage, ao terminar um termo, quero registrar na Capitu até onde a coleta chegou, quantos registros vieram e se o limite estourou.

Critérios de aceite:
1. A rota SHALL aceitar só `POST` (outro método → 405) e ser `csrf_exempt`.
2. O header `auth` SHALL ser validado contra `settings.AUTH_KEYS`, como nos outros endpoints. Sem chave válida → 403.
3. O corpo SHALL ser JSON: `{"tot_registros": <int >= 0>, "dt_final": "<RFC 3339>", "limite": <bool, opcional, padrão false>, "busca_fim": "<RFC 3339, opcional>"}`. `busca_fim` é o fim da faixa que o Mage buscou. JSON inválido, campo ausente, `tot_registros` negativo ou não inteiro, `dt_final` ou `busca_fim` sem fuso, ou `limite` que não seja booleano → 400.
4. Termo inexistente → 404.
5. O sistema SHALL fazer `TermoStatus.objects.get_or_create(termo=termo, rede_id=REDE_YOUTUBE)`. A issue esquece que `get_or_create` devolve uma tupla.
6. O `TermoStatus` SHALL ser atualizado conforme o status atual e o `limite` (Decisão 10):
   - **status diferente de `'I'` e `limite`:** `inicio_pendente` = início da faixa que foi buscada (o `ult_data` atual ou, sem ele, `termo.dtinicio`); `topo` = `busca_fim` do payload (sem ele, `termo.dtfinal` se já passou, senão agora); `ult_data = dt_final`; status `'I'`;
   - **status `'I'` e `limite`:** `ult_data = dt_final` (recua até a nova quebra); `inicio_pendente` e `topo` não mudam; continua `'I'`;
   - **status `'I'` e sem `limite`** (o atraso terminou): `ult_data = topo` (ou `dt_final`, se `topo` estiver vazio, para registros antigos); `inicio_pendente` e `topo` são limpos;
   - **status diferente de `'I'` e sem `limite`:** `ult_data = dt_final`, como antes.
7. Sem `limite`, o status SHALL ser `'C'` WHEN `termo.dtfinal` existe e `ult_data >= termo.dtfinal`; senão, `'A'`. Com `dtfinal` vazia, o status fica `'A'`.
8. O sistema SHALL criar `Processamento(dt=agora, tipo=PROC_YOUTUBE, termo=termo, status=CONCLUIDO, tot_registros=tot_registros)`.
9. A resposta SHALL ser `200` com `{"status": <status>, "ult_data": "<RFC 3339>"}`.
10. WHEN `limite` é verdadeiro, o fato SHALL ficar registrado no log da Capitu (termo, `dt_final` e `tot_registros`).

## Requisitos — Mage (`vtrack-consumidor`)

### 4. Faixa de busca por termo
1. `fetch_capitu_queries` SHALL repassar `busca_inicio`, `busca_fim` e `status` de cada termo.
2. Cada termo SHALL ser buscado na faixa devolvida pela Capitu: `publishedAfter = busca_inicio` e `publishedBefore = busca_fim`, limitada a `MAX_DIAS_FAIXA` dias (Decisão 11).
3. As últimas 4 horas (`get_date_range`) SHALL deixar de ser usadas. `dt_inicio`/`dt_fim` à mão ficam só como override de teste.
4. O `search.list` SHALL ser chamado com `order='date'`.

### 5. Limite de 500 registros por termo
1. Cada termo SHALL trazer no máximo `max_por_termo` vídeos por execução (kwarg, padrão 500), ou seja, no máximo 10 páginas de 50.
2. Ao atingir o limite, a busca do termo SHALL parar e passar ao próximo. O termo fica com `limite = True` WHEN atingiu o limite e ainda havia vídeos (ids cortados na página ou `nextPageToken`).
3. O kwarg global `max_registros` SHALL ser removido. O teto da execução é `max_termos × max_por_termo`.

### 6. Sem gravação do bruto no datalake
1. O bloco SHALL deixar de chamar `create_processo` e `save_datalake_batch`, e de abrir conexão com o Postgres.
2. A issue atualizada não fala mais no datalake. Esta spec mantém a regra da versão anterior (não gravar), até o autor dizer o contrário (Pendência 8).

### 7. Índice de destino por projeto
1. O índice SHALL ser `{prefixo}-{ano}-{mes}-1`, com `prefixo = termo['index']` (`Projeto.prefix`) WHEN ele segue a regra de `indice_valido` da Capitu (`^[a-z][a-z0-9-]{0,19}$`); senão, `'vtrack-prod'`, como no Telegram.
2. O kwarg `index_override` SHALL continuar forçando um prefixo único (uso em teste).
3. O valor fixo `'vtrack-teste'` SHALL ser removido.
4. O id do documento SHALL continuar `yt:{video_id}`: um documento por vídeo, sem duplicar no índice. O projeto do documento é o `monitoramento_id` gravado na última coleta (Decisão 8).

### 8. Checkpoint na Capitu ao final de cada termo
1. Os vídeos de um termo SHALL ser enviados ao OpenSearch **antes** do `POST /api/youtube_proc/{termo_id}`. O checkpoint nunca pode passar à frente do dado gravado.
2. `dt_final` SHALL ser (Decisão 9):
   - WHEN `limite`: o `publishedAt` do vídeo **mais antigo gravado** na busca;
   - senão: o fim da faixa buscada (`busca_fim`). Isso vale também quando a faixa não tem vídeos; senão, o termo nunca avança.
   - O POST SHALL levar também `busca_fim` (o fim da faixa buscada), que a Capitu usa como `topo` no primeiro estouro (req. 3.6).
3. `tot_registros` SHALL ser o número de vídeos do termo enviados com sucesso ao OpenSearch. `limite` segue o req. 5.2.
4. WHEN o bulk do termo tem erro THEN o bloco SHALL NOT chamar o `youtube_proc` para esse termo. A próxima execução refaz a faixa, e o upsert não duplica documentos.
5. WHEN as chaves da API acabam no meio de um termo (`LimiteAtingido`) THEN o bloco SHALL enviar ao OpenSearch o que já foi coletado, SHALL NOT chamar o `youtube_proc` desse termo e SHALL encerrar a execução sem erro, mas SHALL avisar por XMPP quantos termos ficaram sem vez. A cota esgotada não é o `limite` de 500: não leva o termo ao status `'I'`.
6. WHEN um termo falha por outro motivo THEN o erro é registrado, o termo fica sem checkpoint e os demais seguem. Ao final, havendo falhas, o bloco notifica por XMPP e termina com erro, como o `telegram_vtracker`.
7. Termos que chegam com status `'X'` (Interrompido) SHALL ser ignorados.

### 9. Execução controlada (há muitos termos represados)
O bloco SHALL aceitar os kwargs:
1. `termo_ids` (lista ou texto separado por vírgula): processa só esses termos.
2. `max_termos`: processa no máximo N termos.
3. `dry_run`: busca e envia ao OpenSearch, mas não chama o `youtube_proc`.
4. `opensearch_profile` (padrão `opensearch-prod`) e `capitu_profile` (padrão `capitu`), como no Telegram. O índice de cotas (`youtube_account_limits`) continua no `opensearch-prod`.
5. `max_por_termo` (padrão 500). O kwarg `janela_dias` deixa de existir.

### 10. Erros da API sem queimar a cota
O `APIKeyRotator.execute_with_rotation` (`utils/youtube.py`) tratava **qualquer** `HttpError` como fim de cota: somava 10000, gravava o uso em `youtube_account_limits` e passava para a próxima chave. Um erro que se repete em toda chave, como uma data mal formatada ou uma `busca` longa demais, esgotaria todas as chaves do dia sem aviso.

Critérios de aceite:
1. A rotação de chave SHALL acontecer só nos erros de cota (HTTP 403 com motivo `quotaExceeded`, `dailyLimitExceeded` ou `rateLimitExceeded`).
2. Qualquer outro `HttpError` SHALL falhar só o termo atual (req. 8.6), sem mexer na contagem de cota.
3. Isso vale também com `dry_run`, que consome cota real.

## Fora de escopo
- Voltar a gravar o bruto no datalake (Pendência 8).
- Comentários dos vídeos e coleta por canal (`youtube_channels`).
- Link "Resultado" do painel para projetos do YouTube (continua só Telegram).

## Pendências
1. **Cota da API.** A documentação atual do `search.list` fala em "1 unit in the Search Queries quota bucket" e em "100 calls per day".
   - **Ajustado em 06/12/2026** (revisão do autor, item 2): o `APIKeyRotator` desconta **por chamada**, com ou sem resultado: 100 por `search.list` (`CUSTO_SEARCH`) e 1 por `videos.list` (`CUSTO_VIDEOS`). Antes eram 50 por busca e 1 por vídeo. O log mostra a cota depois de cada chamada, inclusive nas buscas vazias, e o total gasto na execução sai em `cota_gasta`.
   - Com o `limit` de 9.500, cada chave faz cerca de 95 buscas por dia. Cada termo gasta ao menos 1 busca por execução (1 bloco de 7 dias, Decisão 11), mesmo sem vídeos; com 81 termos, uma execução gasta quase uma chave.
   - Falta conferir no Google Cloud a cota real de cada chave antes de ligar o trigger. Retentativas de rede (`num_retries`) e chamadas que falham com erro que não é de cota não são contadas.
2. **Termos represados.** Sem `ult_data`, o início é `termo.dtinicio`, com dois termos começando em 2010. Cada execução coleta até 500 vídeos por termo, recuando no histórico pelo status `'I'`. Para limitar o histórico, ajuste o `dtinicio` do termo no admin (Decisão 7). Os primeiros testes devem usar `termo_ids` e `max_termos`.
3. **Atraso de indexação do YouTube.** Com `busca_fim = agora`, um vídeo publicado pouco antes da execução e indexado depois pode ficar fora. Se aparecer na prática, a Capitu pode usar `agora - margem` no `busca_fim`.
4. **Prefixo dos projetos YouTube.**
   - Em produção, 61 dos 81 termos (8 de 12 projetos) estão sem `prefix`. Pelo req. 7.1, esses documentos vão para `vtrack-prod-*`.
   - É preciso confirmar se o Gestão lê o YouTube de `vtrack-prod-*`, ou preencher o `prefix` desses 8 projetos antes de ligar a coleta.
5. **Perfil OpenSearch local.** O `io_config.yaml` local tem os perfis `opensearch-prod` e `opensearch-local` apontando para o OpenSearch do docker. Em outra máquina, conferir antes de testar, para não gravar no cluster real.
6. **Risco (corrigido): o termo volta ao trecho que estourou depois de terminar o atraso.**
   - Quando a faixa `'I'` termina sem estourar, `ult_data` vira o fim dessa faixa (o ponto da quebra), e o termo volta para `'A'`.
   - A próxima busca vai do ponto da quebra até agora. Ela inclui de novo o trecho que a busca que estourou já tinha coletado.
   - Se esse trecho tiver mais de 500 vídeos, a busca estoura de novo, o termo volta para `'I'` e refaz o atraso a partir de `termo.dtinicio`. O termo pode alternar entre `'A'` e `'I'`, recoletando o mesmo histórico.
   - **Corrigido pela Decisão 10** (campo `topo`).
   - Pelo teste local de 04/12, isso não depende de um trecho específico: **qualquer termo com mais vídeos no período do que o `max_por_termo` nunca chega a `'C'`**. Quando a faixa `'I'` termina, o `ult_data` fica perto do início, a faixa seguinte volta a ter mais vídeos que o limite, e o ciclo recomeça. Em produção, isso atinge a maioria dos termos (o Deworming tem cerca de 1.100 vídeos em 6 meses).
   - Acompanhar nos `Processamento` do YouTube se um termo alterna `limite` com frequência.
7. **Risco (corrigido): o status `'I'` sempre volta a `termo.dtinicio`.**
   - Um termo que já estava em dia (`ult_data` recente) e estoura o limite numa execução recente refaz o histórico inteiro desde `termo.dtinicio`.
   - Teste local de 04/12 (Deworming, `max_por_termo=100`): a 1ª execução estourou em 16/06 e o termo foi para `'I'`. A 2ª buscou de 01/01, e não de 01/06, onde a coleta tinha parado: dos 100 vídeos, 48 eram novos e cerca de 52 já estavam coletados.
   - **Corrigido pela Decisão 10** (campo `inicio_pendente`).
8. **Datalake.** A versão de 30/11 da issue tirou a frase "por enquanto não vamos gravar o registro bruto no datalake". Confirmar com o autor se a regra continua.
9. **A API do YouTube perde vídeos em faixas longas.** Teste local de 04/12, Deworming, 01/06 a 16/06/2025:
   - no OpenSearch havia **48** vídeos dessa quinzena, vindos de buscas em faixas maiores (01/01 → 16/06 e 01/06 → 01/07);
   - a busca só nessa quinzena trouxe **102**;
   - nenhuma das buscas longas tinha estourado o limite. A API simplesmente terminou a paginação mais cedo, como a documentação avisa ("pode vir incompleto" com `order=date` e filtro de data).
   - Portanto, "a API terminou as páginas" não garante que a faixa foi lida inteira, e o `limite` não detecta essa perda.
   - A correção da Decisão 10 ajuda indiretamente, porque cada estouro encurta a faixa seguinte. Mas uma faixa longa que vem incompleta sem estourar é marcada como concluída.
   - Tratado pela Decisão 11 (`MAX_DIAS_FAIXA`): a perda fica limitada ao que a API deixar de devolver numa faixa de até 7 dias.

## Decisões
1. **Controle por status `'I'`, sem janelas (issue atualizada em 30/11/2026, adotado em 03/12/2026).**
   - A Capitu devolve a faixa conforme a tabela da introdução, e o Mage busca a faixa inteira com `order=date` e no máximo 500 vídeos.
   - Quando estoura, o Mage manda `limite = true` e o vídeo mais antigo gravado. O termo fica em `'I'`, e a próxima busca vai de `termo.dtinicio` até esse vídeo.
   - Substitui a janela fixa de 7 dias da versão anterior desta spec. A janela foi testada localmente em 30/11 com o projeto 91.
   - Riscos: Pendências 6 e 7, corrigidos pela Decisão 10.
2. **Chaves novas no `termos`.** `busca_inicio` e `busca_fim` em UTC, com hora, em vez de mudar `dtinicio`/`dtfinal`. Truncar para o dia faria a coleta refazer o mesmo dia sem parar, e mudar o formato das chaves atuais afetaria outros consumidores.
3. **Ordem dos termos do YouTube (a confirmar).** Com a cota curta, os últimos termos da lista ficam sem vez quando a cota acaba. Adotado: a Capitu ordena os termos pelo último `Processamento` do YouTube, do mais antigo para o mais recente, com os nunca processados primeiro (rodízio). Alternativa: manter a ordem por projeto.
4. **Autenticação no `youtube_proc`.** Exigida (`AUTH_KEYS`). O `update_processo` do Telegram está com a checagem comentada, e isso não deve ser copiado.
5. **Projetos interrompidos (a confirmar).** Adotado: no YouTube, só termos de projetos ativos (`projeto.status = 'A'`), porque a cota é curta (req. 2.5). Alternativa: manter o comportamento do Telegram, que só exclui os concluídos. Hoje os 12 projetos com YouTube estão ativos, então a escolha não muda nada de imediato.
6. **`termo.status` do Twitter não vale no YouTube (a confirmar).** Metade dos termos está `'C'` no Twitter, mas o Mage antigo coletava todos no YouTube. A spec mantém isso (req. 2.3). Se o `'C'` do Twitter também significar "parar o termo", a regra muda para excluir `termo.status in ('C', 'X')`, e só 41 termos seguem.
7. **Até onde voltar na coleta: pelo `dtinicio` do termo (decidido em 04/12/2026).** Para não coletar anos de histórico, ajuste o `dtinicio` do termo no admin. Ele vale para a primeira faixa do termo; depois, a faixa `'I'` usa o `inicio_pendente` (Decisão 10). O comando `youtube_inicia_status`, que gravava um `ult_data` inicial, foi removido: com o desenho da issue, o corte dele se perdia no primeiro estouro (Pendência 7).
8. **Id do documento: um por vídeo (decidido em 30/11/2026).** Fica `yt:{video_id}`, e o `monitoramento_id` gravado é quem define o projeto do documento.
   - **Por quê:** no Gestão, os dados são lidos pelo prefixo do índice (ex.: `capitu*`). Com um documento por termo (`yt:{video}_{termo}`, o padrão do Telegram), um vídeo encontrado por dois termos do mesmo projeto apareceria duplicado.
   - **Consequência aceita:** um vídeo encontrado por termos de projetos diferentes que gravam no mesmo índice (ex.: os 61 termos sem prefixo, todos em `vtrack-prod`) fica com o `monitoramento_id`/`busca_id` da última coleta, e sai do resultado do projeto anterior.
   - **Projetos com prefixos diferentes** gravam em índices diferentes, então cada um tem o seu documento do vídeo.
   - **Curadoria:** o reenvio por outro termo regrava `arquivada`, `desarquivada` e `analisada` (como já acontecia).
   - **Mês da coleta:** o nome do índice leva o mês da coleta. Uma faixa refeita em outro mês grava o vídeo em outro índice.
   - **Alternativas descartadas:** `yt:{video}_{termo}` (duplica no projeto) e `yt:{video}_{projeto}` (não duplica no projeto, mas um vídeo de dois projetos no mesmo índice apareceria duas vezes).
9. **O que vai em `dt_final` (interpretação desta spec).** A issue diz `'dt_final': publishedAt`.
   - **Com `limite`:** o `publishedAt` do vídeo mais antigo gravado. É o ponto da quebra, e a faixa `'I'` termina nele.
   - **Sem `limite`:** o fim da faixa buscada. Ele cobre a faixa sem vídeos, que não tem `publishedAt`, e evita refazer o trecho entre o vídeo mais novo e o fim da busca.
10. **Correção do controle por status `'I'` (decidido em 04/12/2026).** Dois campos novos no `TermoStatus` corrigem as Pendências 6 e 7, sem mudar o contrato do status `'I'`:
    - **`inicio_pendente`:** onde começa o trecho que ficou faltando. Gravado no primeiro estouro com o início da faixa buscada. A faixa `'I'` começa nele, e não em `termo.dtinicio`. Evita recoletar o histórico que já existia antes do estouro.
    - **`topo`:** até onde a busca que estourou chegou (o `busca_fim` que o Mage manda). Quando a faixa `'I'` termina, `ult_data` pula para ele, e o termo segue para frente sem recoletar o trecho já gravado.
    - Os dois são limpos quando o atraso termina.
    - Registros `'I'` antigos, sem os campos, continuam funcionando como no desenho da issue (fallback para `termo.dtinicio` e `dt_final`).
11. **Tamanho máximo da faixa: `MAX_DIAS_FAIXA = 7` (decidido em 04/12/2026, Pendência 9).** Constante em `custom/youtube_vtracker.py`, só no Mage; a Capitu não muda.
    - **Sempre do mais recente para o mais antigo (revisão do autor, 06/12/2026).** Em qualquer status, o bloco é `busca_fim − 7 dias → busca_fim`. Antes, fora do `'I'`, o bloco ia para frente (`busca_inicio → busca_inicio + 7 dias`).
      - **Faixa de até 7 dias** (termo em dia): busca a faixa inteira. Sem estouro, manda `limite = false` com `dt_final = busca_fim`, como antes.
      - **Faixa maior, bloco lido inteiro:** ainda falta o trecho mais antigo, então manda `limite = true` com `dt_final` = início do bloco e `busca_fim` = fim da faixa. Fora do `'I'`, a Capitu põe o termo em `'I'`, com `inicio_pendente` = início da faixa e `topo` = `busca_fim`. No `'I'`, ela só recua o `ult_data`. No último bloco, manda `limite = false`, e o termo pula para o `topo`.
      - **Estouro de 500 dentro do bloco:** vale a regra de sempre, `limite = true` com o vídeo mais antigo gravado.
      - **Por quê (autor):** a API devolve do mais novo para o mais antigo. Andando para trás, o que já foi coletado vai sempre do ponto de parada até o topo, e o que falta fica num trecho só, o mais antigo. Uma data basta para registrar onde parou, e é o status `'I'` que já existe. A Capitu não muda.
      - **Consequência:** um termo atrasado mostra primeiro os vídeos mais recentes. Os vídeos publicados enquanto ele está em `'I'` só entram quando o atraso termina, porque o `topo` fica fixo. Exemplo: com 515 dias de atraso (a mediana em produção), são cerca de 74 execuções.
    - `MAX_DIAS_FAIXA = None`, ou sem a constante: busca a faixa inteira, como na Decisão 1.
    - Custo: um termo atrasado anda no máximo 7 dias por execução, e um bloco sem vídeos também gasta uma busca.
    - **Um bloco por execução (confirmado em 06/12/2026).** O autor sugeriu percorrer vários blocos por execução até somar 500. Fica um bloco por termo em cada execução.
    - **Log por bloco (06/12/2026, item 1 do autor):** para cada termo, o log mostra a faixa pendente (dias e quantidade de blocos de 7 dias), o bloco desta execução e a direção, as chamadas com a cota, e o resultado do bloco (vídeos, enviados, `limite`, `dt_final` e `limite` do checkpoint, cota).
