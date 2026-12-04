# Design — Revisão da coleta do YouTube (issue #49)

## Visão geral
```
Capitu                                             Mage (youtube_to_vtrack)
GET /api/termos/3  ──────────────────────────────▶ para cada termo (até max_termos / termo_ids):
  fim = dtfinal se já passou, senão agora (UTC)      search.list(order=date,
  TermoStatus 'I':  inicio_pendente (ou dtinicio) → ult_data                         publishedAfter=busca_inicio,
  outro status:     ult_data  → fim                              publishedBefore=busca_fim)
  sem TermoStatus:  dtinicio  → fim                  até 500 vídeos (10 páginas) → videos.list → OpenSearch
  sem faixa vazia, só projetos ativos               {prefix válido or 'vtrack-prod'}-{ano}-{mes}-1, id yt:{video}
POST /api/youtube_proc/{termo_id}  ◀─────────────── só depois do bulk sem erro:
  1º estouro: inicio_pendente = início da faixa,       limite=True  → dt_final = publishedAt do mais antigo gravado
              topo = busca_fim, ult_data = dt_final, 'I'
  em 'I' com limite: ult_data = dt_final (recua)
  em 'I' sem limite: ult_data = topo, limpa os campos
  senão: ult_data = dt_final
  status = 'I' se limite                               limite=False → dt_final = busca_fim
                                                       sempre: busca_fim (vira o topo no 1º estouro)
           senão 'C' se ult_data >= dtfinal, senão 'A'
  Processamento(tipo=Y, CONCLUIDO)
```

A API devolve do mais novo para o mais antigo. Quando estoura o limite, tudo entre o vídeo mais antigo gravado e o fim da busca já foi coletado, e o status `'I'` faz a próxima busca cobrir só o que falta, de `termo.dtinicio` até esse vídeo (requirements, Decisão 1). Os campos `inicio_pendente` e `topo` (Decisão 10) corrigem as Pendências 6 e 7: a faixa `'I'` começa onde a coleta tinha parado, e, quando termina, o termo pula para o topo já coletado.

## Capitu (`twitsearch`)

| Arquivo | Alteração |
|---|---|
| `core/migrations/0060_termostatus_ult_data.py` (nova) | `AddField` de `ult_data` (gerada por `makemigrations core`) |
| `core/models.py` | Constante `REDE_YOUTUBE = 3`; campos `TermoStatus.inicio_pendente` e `TermoStatus.topo` (Decisão 10) |
| `core/migrations/0061_termostatus_inicio_pendente_topo.py` (nova) | `AddField` dos dois campos |
| `core/api.py` | Ramo YouTube em `termos` (`termos_youtube`); `datas_busca_youtube(termo, status, agora)` com o modo `'I'`, `iso_utc(dt)` e a view `youtube_proc` com `limite` |
| `core/urls.py` | `path('api/youtube_proc/<int:termo_id>', youtube_proc, name='youtube_proc')` |
| `core/tests.py` (ou `core/tests_api_youtube.py`) | Testes abaixo |

### `termos` — ramo do YouTube
```python
# core/api.py
from datetime import timezone as dt_timezone
from django.db.models import Max, Q
from django.utils import timezone

def iso_utc(dt):
    return dt.astimezone(dt_timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

def datas_busca_youtube(termo, status_record, agora):
    # fim: dtfinal se já passou; senão (inclusive dtfinal vazia) agora
    fim = termo.dtfinal if termo.dtfinal and termo.dtfinal < agora else agora
    if status_record and status_record.ult_data:
        if status_record.status == 'I':
            # a última busca estourou o limite: falta do início pendente até o vídeo mais antigo gravado
            return status_record.inicio_pendente or termo.dtinicio, status_record.ult_data
        return status_record.ult_data, fim
    return termo.dtinicio, fim
```

No laço de `termos`, quando `rede_id == REDE_YOUTUBE`:
- `status_record = TermoStatus.objects.filter(termo=termo, rede_id=REDE_YOUTUBE).first()`;
- descarta o termo WHEN `inicio >= fim` ou `termo.projeto.status != 'A'` (Decisão 5);
- `status = status_record.status if status_record else 'A'`, trocando um `'C'` antigo por `'A'` (o termo só está na lista se tem faixa). O `'I'` passa como está;
- inclui `busca_inicio = iso_utc(inicio)` e `busca_fim = iso_utc(fim)` no dicionário, além das chaves atuais.

Para evitar uma consulta por termo, os status do YouTube podem ser lidos de uma vez: `{s.termo_id: s for s in TermoStatus.objects.filter(rede_id=REDE_YOUTUBE)}`.

Ordem (Decisão 3), só para o YouTube:
```python
.annotate(ult_proc=Max('processamento__dt', filter=Q(processamento__tipo=PROC_YOUTUBE)))
.order_by(F('ult_proc').asc(nulls_first=True), 'id')
```

### `youtube_proc`
```python
@csrf_exempt
@require_POST
def youtube_proc(request, termo_id):
    if not settings.AUTH_KEYS.get(request.headers.get('auth', '')):
        return HttpResponseForbidden()
    termo = get_object_or_404(Termo, id=termo_id)
    try:
        payload = json.loads(request.body)
        tot = payload['tot_registros']
        dt_final = parse_datetime(payload['dt_final'])
        limite = payload.get('limite', False)
        busca_fim = parse_datetime(payload['busca_fim']) if payload.get('busca_fim') else None
        if (not isinstance(tot, int) or isinstance(tot, bool) or tot < 0 or dt_final is None
                or timezone.is_naive(dt_final) or not isinstance(limite, bool)
                or (payload.get('busca_fim') and (busca_fim is None or timezone.is_naive(busca_fim)))):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return HttpResponseBadRequest('payload inválido')

    with transaction.atomic():
        status, _ = TermoStatus.objects.select_for_update().get_or_create(termo=termo, rede_id=REDE_YOUTUBE)
        em_atraso = status.status == 'I'
        if limite and not em_atraso:          # 1º estouro: guarda o trecho que falta e o topo
            status.inicio_pendente = status.ult_data or termo.dtinicio
            status.topo = busca_fim or fim_padrao(termo)          # dtfinal se já passou, senão agora
            status.ult_data = dt_final
        elif limite:                          # novo estouro dentro do atraso: só recua
            status.ult_data = dt_final
        elif em_atraso:                       # atraso terminou: pula para o topo
            status.ult_data = status.topo or dt_final
            status.inicio_pendente = status.topo = None
        else:
            status.ult_data = dt_final
        if limite:
            status.status = 'I'
        else:
            status.status = 'C' if termo.dtfinal and status.ult_data >= termo.dtfinal else 'A'
        status.save()
        Processamento.objects.create(dt=timezone.now(), tipo=PROC_YOUTUBE, termo=termo,
                                     status=Processamento.Status.CONCLUIDO, tot_registros=tot)
    if limite:
        logger.warning('youtube_proc: termo %s estourou o limite; falta até %s (%s registros)', termo_id, payload['dt_final'], tot)
    return JsonResponse({'status': status.status, 'ult_data': iso_utc(status.ult_data)})
```

Observações:
- `require_POST` já responde 405 aos outros métodos. A ordem dos decorators garante o 405 antes da checagem de `auth`.
- O `parse_datetime` do Django 4.2 aceita o sufixo `Z`. Um `dt_final` sem fuso é recusado.
- Um `dt_final` depois de `termo.dtfinal` (relógio do Mage adiantado) leva a `'C'`, o que está correto. Um `dt_final` muito no futuro não é validado nesta entrega.
- Como a data pode recuar, o endpoint não protege mais contra um reenvio atrasado: o último POST recebido vale.
- Atenção à ordem: no 1º estouro, `inicio_pendente` recebe o `ult_data` **anterior** ao POST, por isso é gravado antes de `ult_data = dt_final`.

## Mage (`vtrack-consumidor`)

| Arquivo | Alteração |
|---|---|
| `utils/capitu.py` | `fetch_capitu_queries` repassa `busca_inicio`, `busca_fim` e `status`; nova `registrar_youtube_proc(termo_id, tot_registros, dt_final, limite, busca_fim, config_profile)` |
| `utils/youtube.py` — `APIKeyRotator` | `search_videos_id` recebe `order='date'` e passa ao `search.list`; `execute_with_rotation` só rotaciona em erro de cota (req. 10) |
| `utils/youtube.py` — coleta | Trocar `_iter_youtube_rows` (um fluxo só, todos os termos) por `_coletar_termo(rotator, termo, after, before, max_por_termo, coleta_datetime, index_override)`, que devolve `(rows, limite)` de **um** termo |
| `utils/youtube.py` — `YoutubeApi` | `YoutubeApi.coletar_termo(...)` no lugar de `listar_videos` |
| `custom/youtube_vtracker.py` | Laço por termo na faixa da Capitu (sem janela); `dt_final` conforme a Decisão 9; sem Postgres; validação do prefixo (o `or 'vtrack-prod'` já está feito); id `yt:{video}` (um por vídeo); checkpoint; kwargs de teste; notificação XMPP |
| `data_loaders/__pycache__/youtube_consumidor_api.cpython-310.pyc` | Apagar (sobra do pipeline removido) |
| `io_config.yaml` | Perfil `opensearch-local` ativo (hoje comentado), para teste local sem gravar em produção |

### Laço por termo (`custom/youtube_vtracker.py`)
```python
def executar(**kwargs):
    max_por_termo = int(kwargs.get('max_por_termo') or 500)
    dry_run = bool(kwargs.get('dry_run'))
    opensearch = get_client(kwargs.get('opensearch_profile') or 'opensearch-prod')
    queries = filtra(fetch_capitu_queries(REDE_YOUTUBE, config_profile=capitu_profile),
                     kwargs.get('termo_ids'), kwargs.get('max_termos'))   # e ignora status 'X'

    for termo in queries:
        after = parse_utc(kwargs.get('dt_inicio') or termo['busca_inicio'])
        before = parse_utc(kwargs.get('dt_fim') or termo['busca_fim'])     # sem janela: a faixa inteira
        try:
            rows, limite = youtube_api.coletar_termo(termo, rfc3339(after), rfc3339(before), max_por_termo, ...)
        except LimiteAtingido as erro:
            enviar(opensearch, erro.parciais)   # o que já veio; sem checkpoint
            notificar(f'Cota esgotada: {restantes} termos sem vez')
            break                               # encerra a execução sem erro
        except Exception as erro:
            falhas.append((termo['id'], erro)); continue

        resultado = enviar(opensearch, rows)                   # bulk do termo
        if resultado['errors']:
            falhas.append((termo['id'], 'erro no bulk')); continue
        if not dry_run:
            # Decisão 9: com limite, o vídeo mais antigo gravado; sem limite, o fim da faixa
            dt_final = min(parse_utc(r['data']) for r in rows) if limite else before
            registrar_youtube_proc(termo['id'], resultado['sent'], rfc3339(dt_final), limite,
                                   busca_fim=rfc3339(before), ...)
    ...
    youtube_api.save()
    if falhas: notificar_erro(...); raise RuntimeError(...)
```

Um termo traz no máximo 500 vídeos, então o lote do termo cabe na memória e o envio pode ser feito de uma vez por termo. O `batch_size` global deixa de ser necessário.

### `_coletar_termo` (`utils/youtube.py`)
- Pagina o `search.list` com `order='date'`, 50 por página, até acabar o `nextPageToken` ou somar `max_por_termo` ids.
- `limite = True` WHEN parou pelo limite e ainda havia vídeos (ids cortados na página ou `nextPageToken`).
- Chama `videos.list` por página, como hoje, e monta as linhas com `_build_youtube_row`.
- WHEN `LimiteAtingido` acontece no meio THEN relança a exceção com as linhas já montadas (`erro.parciais`), para o bloco enviar o que já veio.

### Erros da API (`utils/youtube.py`, `APIKeyRotator`)
```python
MOTIVOS_COTA = {'quotaExceeded', 'dailyLimitExceeded', 'rateLimitExceeded'}

def execute_with_rotation(self, callback, *args, **kwargs):
    while True:
        try:
            return callback(*args, **kwargs)
        except HttpError as err:
            motivos = {d.get('reason') for d in (err.error_details or []) if isinstance(d, dict)}
            if err.resp.status == 403 and motivos & MOTIVOS_COTA:
                self._increment(10000)     # esgota a chave atual e passa para a próxima
                continue
            raise                          # 400, 404 etc.: falha só o termo (req. 10.2)
```

### Índice e id do documento
```python
INDICE_VALIDO = re.compile(r'^[a-z][a-z0-9-]{0,19}$')   # mesma regra de core.hash_projeto.indice_valido

# hoje (já feito): index = data.pop('index') or 'vtrack-prod'   — falta só validar o prefixo
prefixo = index_override or (termo['index'] if INDICE_VALIDO.match(termo['index'] or '') else 'vtrack-prod')
index_name = f'{prefixo}-{hoje.year}-{hoje.month}-1'
doc_id = f"yt:{video_id}"   # um documento por vídeo; o projeto é o monitoramento_id (Decisão 8)
```
O mês continua sem zero à esquerda (`2026-11`), como no Telegram e no bloco atual.

### Por que o `dt_final` muda com o `limite`
- **Sem limite:** a faixa foi lida inteira. O fim dela é exatamente até onde se chegou, e vale também quando não veio nenhum vídeo.
- **Com limite:** com `order=date`, os vídeos gravados são os mais novos da faixa. O mais antigo deles é o ponto da quebra: entre ele e o fim, tudo foi coletado; antes dele, falta. A Capitu põe o termo em `'I'`, e a próxima faixa vai de `termo.dtinicio` até esse ponto.
- A faixa `'I'` vai de `inicio_pendente` até esse ponto. Quando termina, o termo pula para o `topo` (Decisão 10).
- Na fronteira, a busca seguinte inclui o vídeo do ponto da quebra (`publishedBefore` inclui a ponta). O upsert por `yt:{video}` não duplica.

## Testes

### Capitu
- `GET /api/termos/3` com `auth`:
  - termo sem `TermoStatus` → `busca_inicio = dtinicio`, `status = 'A'`;
  - `TermoStatus` com `ult_data` (status `'A'`) → `busca_inicio = ult_data`, `busca_fim` = fim;
  - `TermoStatus` `'I'` com `ult_data` → `busca_inicio = dtinicio`, `busca_fim = ult_data`, `status = 'I'`;
  - `TermoStatus` `'I'` com `inicio_pendente` → `busca_inicio = inicio_pendente`; sem ele, `dtinicio`;
  - `TermoStatus` `'I'` com `ult_data <= dtinicio` → fora da lista;
  - `TermoStatus` sem `ult_data` (linha criada por outra rotina) → `busca_inicio = dtinicio`;
  - `dtfinal` nula → `busca_fim = agora`; `dtfinal` no futuro → agora; `dtfinal` no passado → `dtfinal`;
  - formato `YYYY-MM-DDTHH:MM:SSZ` em UTC (um `dtinicio` às 22h de Brasília vira 01h do dia seguinte);
  - termo com `ult_data >= dtfinal` fica fora;
  - termo concluído (`'C'`) cuja `dtfinal` foi aumentada volta à lista com status `'A'`;
  - projeto concluído ou interrompido fica fora (Decisão 5);
  - `dtinicio` e `dtfinal` antigos continuam no formato `%Y-%m-%d`.
- `GET /api/termos/2` e `/api/termos/4` inalterados (sem `busca_inicio`).
- `POST /api/youtube_proc/<id>`:
  - sem `auth` ou com chave inválida → 403;
  - `GET` → 405;
  - JSON inválido, campo ausente, `tot_registros` negativo ou texto, `dt_final` sem fuso, `limite` que não é booleano → 400;
  - termo inexistente → 404;
  - primeiro POST cria `TermoStatus` com `ult_data` e `status = 'A'`, e um `Processamento` `tipo='Y'`, `CONCLUIDO`, com `tot_registros`;
  - `dt_final >= dtfinal` → `'C'`; com `dtfinal` nula fica sempre `'A'`;
  - `limite = true` → `'I'`, mesmo com `dt_final >= dtfinal`;
  - um POST com `dt_final` anterior ao `ult_data` faz a data recuar;
  - 1º estouro: grava `inicio_pendente` (o `ult_data` anterior ou `dtinicio`) e `topo` (o `busca_fim` do payload; sem ele, o fim padrão);
  - estouro dentro do `'I'`: só recua `ult_data`;
  - `'I'` sem `limite`: `ult_data = topo`, limpa os campos, `'A'` ou `'C'`; `'I'` antigo sem `topo` usa `dt_final`;
  - `busca_fim` sem fuso → 400;
  - sequência da introdução (com a correção): estouro → GET `inicio_pendente → quebra` → POST sem limite → GET `topo → fim`; com `dtfinal` = topo, o termo fica `'C'` e sai da lista.
- Depois de um POST que conclui o termo, ele some do `GET /api/termos/3`.

### Mage (verificação manual, sem testes automatizados no repositório)
1. Com a Capitu local (`capitu` → `host.docker.internal:8000`), `opensearch_profile='opensearch-local'`, `termo_ids=<1 termo>`, `dry_run=True`: conferir a faixa no log (a faixa inteira da Capitu, sem janela), no máximo 500 vídeos, índice `{prefix}-{ano}-{mes}-1`, id `yt:{video}`, nenhum POST.
2. Mesmo termo sem `dry_run`: a Capitu recebe o POST, e uma segunda execução começa de onde a primeira parou.
3. Faixa sem vídeos: o POST vai com `tot_registros = 0`, `limite = false` e `dt_final = busca_fim`, e o termo avança.
4. `max_por_termo` baixo (ex.: 100) num termo com mais vídeos: o POST vai com `limite = true`, o vídeo mais antigo gravado e o `busca_fim`; o termo fica `'I'`, a execução seguinte busca de `inicio_pendente` até esse vídeo, e, ao terminar, o termo pula para o `topo` e chega a `'C'` sem recoletar.
5. Termo com `busca` inválida para a API (ex.: forçar um 400): só esse termo falha, as outras chaves não são consumidas e há aviso por XMPP.
6. Em produção, primeiro com `max_termos` baixo e acompanhando a cota (Pendência 1).
