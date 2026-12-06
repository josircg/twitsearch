Assunto: Issue #49 — coleta do YouTube: log por bloco, cota por chamada e blocos do mais recente para o mais antigo

Olá,

Ajustamos a rotina do YouTube conforme os seus pontos e testamos no Mage. Segue o resumo e o histórico das chamadas.

## O que mudou

1. **Log por bloco.** Para cada termo, o log mostra:
   - a faixa pendente, com quantos dias e quantos blocos de 7 dias faltam;
   - o bloco desta execução e a direção;
   - cada chamada à API com a cota da chave depois dela;
   - o resultado do bloco: vídeos, enviados, `limite`, `dt_final` enviado à Capitu e cota.

2. **Cota por chamada.** Toda chamada desconta a cota, mesmo sem nenhum registro: 100 por `search.list` e 1 por `videos.list`. Antes eram 50 por busca e 1 por vídeo. O total gasto na execução sai em `cota_gasta`.
   - Com o limite de 9.500 por chave, cada chave faz umas 95 buscas por dia.
   - Cada termo gasta pelo menos uma busca por execução, mesmo sem vídeos.
   - Ainda falta conferir no Google Cloud a cota real de cada chave.

3. **Blocos do mais recente para o mais antigo**, como você pediu. Cada execução busca um bloco de 7 dias por termo.
   - Se o termo está atrasado, o Mage avisa a Capitu de que ainda falta o trecho mais antigo (`limite = true`) e manda a data de onde parou: o início do bloco ou, se estourou os 500, o vídeo mais antigo gravado.
   - A Capitu põe o termo em `'I'` e guarda o início do trecho que falta (`inicio_pendente`) e o topo já coletado (`topo`). As execuções seguintes continuam para trás até fechar o trecho, e então o termo pula para o `topo`.
   - A data gravada é sempre uma só. A Capitu não precisou mudar.
   - Efeito colateral: enquanto o termo está em `'I'`, os vídeos novos esperam o atraso terminar, porque o `topo` fica fixo.

4. **Link do Gestão (`ds` e `idx`).** Não é uma incompatibilidade entre os dois, e não é preciso criar um DataSource para cada índice.
   - O `ds` escolhe só a conexão (host e credenciais do DataSource), e o `idx` escolhe o índice consultado (`capitu-*`).
   - O que falta é levar para produção a parte do Gestão que lê o `idx`, que está na branch `feature/indice-projeto`. O capitu2 roda o `master`, que não lê o `idx`.
   - Testamos localmente com essa branch: o link do projeto 91 (`ds=telegram&idx=capitu`) abre o dashboard com os vídeos do YouTube.

## Teste

- **Ambiente:** Mage e Capitu locais e OpenSearch local, com a API real do YouTube.
- **Termo:** Deworming (92089), reaberto com status `'A'` e `ult_data` = 10/06/2025.
- **Faixa:** até a data final do termo, 01/07/2025. São 21 dias, ou seja, 3 blocos de 7 dias.

| Execução | Bloco | Vídeos | Cota gasta | Estado na Capitu depois |
|---|---|---|---|---|
| 1 | 24/06 → 01/07 | 92 | 202 (2 buscas) | `'I'`, `ult_data` 24/06, `inicio_pendente` 10/06, `topo` 01/07 |
| 2 | 17/06 → 24/06 | 93 | 202 (2 buscas) | `'I'`, `ult_data` 17/06 (recuou) |
| 3 | 10/06 → 17/06 | 46 | 101 (1 busca) | `'C'`, `ult_data` 01/07 (pulou para o `topo`), campos limpos |

Num teste à parte, com o limite de vídeos baixado para 50, o bloco 24/06 → 01/07 estourou. O Mage mandou `limite = true` com o vídeo mais antigo gravado (26/06 16:19), e a Capitu pôs o termo em `'I'` com `topo` = 01/07.

## Histórico das chamadas (logs do Mage)

Horários em UTC. A conta da chave foi trocada por "chave 1".

### Execução 1

```
=== Termo 92089 (Deworming) [1/1]
  Faixa pendente (status A): 2025-06-10T03:00:00Z -> 2025-07-01T02:59:00Z (21.0 dias, 3 bloco(s) de 7 dias)
  Bloco desta execucao, do mais recente para o mais antigo: 2025-06-24T02:59:00Z -> 2025-07-01T02:59:00Z (depois dele faltam 2 bloco(s))
  Busca: "dióxido de cloro" OR "chlorine dioxide" OR deworming OR desparasit (max 500 videos)
  search.list: 50 ids, ha proxima pagina | +100 de cota, chave 1/2 em 706/9500
  videos.list: 50 de 50 videos | +1 de cota, chave 1/2 em 707/9500
  Pagina 1: 50 videos, 50 no bloco
  search.list: 42 ids | +100 de cota, chave 1/2 em 807/9500
  videos.list: 42 de 42 videos | +1 de cota, chave 1/2 em 808/9500
  Pagina 2: 42 videos, 92 no bloco
  OpenSearch capitu-2026-12-1: 92 enviados, 0 erros
Capitu atualizada: termo 92089 -> 92 registros ate 2025-06-24T02:59:00Z (limite)
  Resultado do bloco: 92 videos, 92 enviados, limite False; checkpoint na Capitu: dt_final 2025-06-24T02:59:00Z, limite True (ainda faltam blocos do trecho pendente); cota chave 1/2 em 808/9500
Conta API chave 1: 808
{'termos_processados': 1, 'coletados': 92, 'enviados': 92, 'arquivados': 5, 'erros_opensearch': 0, 'cota_gasta': 202}
```

### Execução 2

```
=== Termo 92089 (Deworming) [1/1]
  Faixa pendente (status I: do inicio pendente ate a quebra): 2025-06-10T03:00:00Z -> 2025-06-24T02:59:00Z (14.0 dias, 2 bloco(s) de 7 dias)
  Bloco desta execucao, do mais recente para o mais antigo: 2025-06-17T02:59:00Z -> 2025-06-24T02:59:00Z (depois dele faltam 1 bloco(s))
  Busca: "dióxido de cloro" OR "chlorine dioxide" OR deworming OR desparasit (max 500 videos)
  search.list: 50 ids, ha proxima pagina | +100 de cota, chave 1/2 em 908/9500
  videos.list: 50 de 50 videos | +1 de cota, chave 1/2 em 909/9500
  Pagina 1: 50 videos, 50 no bloco
  search.list: 43 ids | +100 de cota, chave 1/2 em 1009/9500
  videos.list: 43 de 43 videos | +1 de cota, chave 1/2 em 1010/9500
  Pagina 2: 43 videos, 93 no bloco
  OpenSearch capitu-2026-12-1: 93 enviados, 0 erros
Capitu atualizada: termo 92089 -> 93 registros ate 2025-06-17T02:59:00Z (limite)
  Resultado do bloco: 93 videos, 93 enviados, limite False; checkpoint na Capitu: dt_final 2025-06-17T02:59:00Z, limite True (ainda faltam blocos do trecho pendente); cota chave 1/2 em 1010/9500
Conta API chave 1: 1010
{'termos_processados': 1, 'coletados': 93, 'enviados': 93, 'arquivados': 1, 'erros_opensearch': 0, 'cota_gasta': 202}
```

### Execução 3

```
=== Termo 92089 (Deworming) [1/1]
  Faixa pendente (status I: do inicio pendente ate a quebra): 2025-06-10T03:00:00Z -> 2025-06-17T02:59:00Z (7.0 dias, 1 bloco(s) de 7 dias)
  Bloco desta execucao, do mais recente para o mais antigo: 2025-06-10T03:00:00Z -> 2025-06-17T02:59:00Z (depois dele faltam 0 bloco(s))
  Busca: "dióxido de cloro" OR "chlorine dioxide" OR deworming OR desparasit (max 500 videos)
  search.list: 46 ids | +100 de cota, chave 1/2 em 1110/9500
  videos.list: 46 de 46 videos | +1 de cota, chave 1/2 em 1111/9500
  Pagina 1: 46 videos, 46 no bloco
  OpenSearch capitu-2026-12-1: 46 enviados, 0 erros
Capitu atualizada: termo 92089 -> 46 registros ate 2025-06-17T02:59:00Z
  Resultado do bloco: 46 videos, 46 enviados, limite False; checkpoint na Capitu: dt_final 2025-06-17T02:59:00Z, limite False; cota chave 1/2 em 1111/9500
Conta API chave 1: 1111
{'termos_processados': 1, 'coletados': 46, 'enviados': 46, 'arquivados': 2, 'erros_opensearch': 0, 'cota_gasta': 101}
```

Na execução 3, o Mage mandou `dt_final` = 17/06 sem `limite`. Como o termo estava em `'I'`, a Capitu ignorou essa data e pulou o `ult_data` para o `topo` (01/07). Como o `topo` é a data final do termo, o termo ficou `'C'` e saiu da lista do YouTube.

Abraço,
