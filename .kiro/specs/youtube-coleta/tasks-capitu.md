# Tarefas — Capitu (`twitsearch`) — Revisão da coleta do YouTube (issue #49)

Requisitos e design: `requirements.md` (req. 1 a 3) e `design.md` (seção "Capitu").
A parte do Mage está em `tasks-mage.md`. A Capitu sobe primeiro, direto em produção, como pede a issue: o Mage depende das chaves novas de `GET /api/termos/3` e do `POST /api/youtube_proc`.

## 0. Antes de começar
- [ ] 0.1 Confirmar com o Josir a Decisão 3 (ordem dos termos por último processamento do YouTube) e a Decisão 5 (YouTube só para projetos ativos)
- [ ] 0.2 Confirmar a Decisão 6 (ignorar o `termo.status` do Twitter no YouTube)
- [x] 0.4 Decisão 7: o histórico é limitado pelo `dtinicio` do termo no admin (04/12). O comando `youtube_inicia_status` foi removido
- [x] 0.3 Levantar em produção o `prefix` dos projetos com YouTube (Pendência 4)
  - Feito (28/11): 61 de 81 termos (8 de 12 projetos) estão sem prefixo. Os preenchidos são `vtrack-bolsa`, `vtrack-ciencia`, `capitu` e `vtrack-prod`, todos válidos.

## 1. Implementação
- [x] 1. Gerar a migração de `TermoStatus.ult_data` (req. 1)
  - Feito (30/11): `core/migrations/0060_termostatus_ult_data.py`. Sem ela, 28 testes do `master` quebravam com `Unknown column 'ult_data'`.
- [x] 2. Criar `REDE_YOUTUBE = 3` em `core/models.py`
- [x] 3. Ramo YouTube em `termos`: `busca_inicio`/`busca_fim` em UTC, status do `TermoStatus` (`'C'` antigo vira `'A'`), janelas vazias e projetos não ativos fora da lista (req. 2.1–2.5)
  - Feito (30/11): `termos_youtube` em `core/api.py`. Os status do YouTube são lidos de uma vez, e a lista sai com 2 consultas, qualquer que seja o número de termos. Twitter e Telegram ficaram inalterados.
- [x] 4. Ordenar os termos do YouTube conforme a Decisão 3 (req. 2.6)
  - Feito (30/11), ainda pendente da confirmação da Decisão 3 (tarefa 0.1).
- [x] 5. Criar `youtube_proc` e a rota `api/youtube_proc/<int:termo_id>` (req. 3)
- [x] 6. ~~Criar o comando `youtube_inicia_status`~~: criado em 30/11 e removido em 04/12 (Decisão 7)
  - Feito (30/11). O ponto de partida é `max(desde, termo.dtinicio)`, para que um termo que começa depois do corte não seja buscado antes do próprio início.
- [x] 7. Testes conforme o design (req. 2 e 3, e o comando da tarefa 6)
  - Feito (30/11): `core/tests_youtube_api.py` (50 testes) e `core/tests_youtube_comando.py` (14). A suíte `core telegram utils` roda 287 testes. O único erro é o antigo `UrlResultadoTests.test_prefixo_fora_da_regra_usa_o_link_sem_idx` (prefixo de 21 caracteres no MySQL estrito), que não tem relação com esta issue.
  - `python manage.py test` não funciona: o `core/management/commands/test.py` (antigo) substitui o comando do Django. Os testes foram rodados pelo runner do Django chamado direto (`get_runner(settings)`, com `twitsearch.local`).
  - O nome de rota `'termos'` está repetido em `core/urls.py` (lista e `/detail`), então os testes usam o caminho literal.

## 1.1 Revisão de 03/12 — desenho da issue atualizada (status `'I'`, Decisão 1)
As tarefas 3, 5 e 7 acima foram feitas com o desenho anterior (janela, data que só avança). Esta revisão adapta o que muda.
- [x] R1. `termos`: modo `'I'` (faixa `dtinicio → ult_data`) em `datas_busca_youtube`; status padrão `'A'` sem `TermoStatus` (req. 2.1, 2.3)
- [x] R2. `youtube_proc`: campo `limite` (bool, opcional), status `'I'` com limite, `ult_data = dt_final` mesmo recuando; o log passa de `truncado` para `limite` (req. 3.3, 3.6, 3.7, 3.10)
- [x] R3. Testes: ajustar os de status padrão, de "nunca volta" e de `truncado`; incluir o modo `'I'` e a sequência POST com limite → GET → POST sem limite → GET (design, Testes > Capitu)
  - Feito (03/12): `core/tests_youtube_api.py` com 60 testes OK. A suíte `core telegram utils` roda 297 testes, e o único erro é o antigo do prefixo de 21 caracteres.
  - Detalhes: no modo `'I'` a faixa ignora a `dtfinal` do termo; `limite: null` dá 400; um `truncado` enviado é ignorado.

## 1.2 Correção de 04/12 — `inicio_pendente` e `topo` (Decisão 10)
- [x] C1. Campos `inicio_pendente` e `topo` no `TermoStatus` e migração `0061` (req. 1.2)
- [x] C2. `termos`: a faixa `'I'` começa em `inicio_pendente` (ou `dtinicio`) (req. 2.1)
- [x] C3. `youtube_proc`: `busca_fim` opcional no payload e as quatro transições do req. 3.6
- [x] C4. Testes da correção (design, Testes > Capitu)
  - Feito (04/12): migração `0061_termostatus_inicio_pendente_topo`; `fim_busca_youtube` compartilhado entre o GET e o 1º estouro. `core/tests_youtube_api.py` com 78 testes OK; a suíte `core telegram utils` roda 301 testes, e o único erro é o antigo do prefixo.

## 1.3 Admin do `TermoStatus` (req. 1.3)
- [x] A1. Mover o admin de `telegram/admin.py` para `core/admin.py`, sem o filtro fixo do Telegram; filtro por rede e status; colunas `rede`, `ult_data`, `inicio_pendente`, `topo` e `ult_processo`; busca por termo e projeto
  - Feito (05/12): `core/tests_admin_termostatus.py` com 5 testes OK. A suíte `core telegram utils` roda 306 testes, e o único erro é o antigo do prefixo.

## 2. Produção
- [ ] 8. Deploy em produção (com `migrate`)
- [ ] 9. Ajustar no admin o `dtinicio` dos termos do YouTube até onde se quer o histórico (Decisão 7)
- [ ] 10. Conferir `GET /api/termos/3`: datas com hora e `Z`, sem termos concluídos, `busca_inicio` na data de corte e as chaves antigas (`dtinicio`, `dtfinal`) inalteradas

## Pendências (fora desta entrega — ver requirements.md)
- [ ] P1. Margem no `busca_fim` se houver perda por atraso de indexação (Pendência 3)
