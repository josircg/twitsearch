# Requisitos — Link "Resultado" pelo índice do projeto (modo `idx`)

## Introdução
O link "Resultado" (painel, coluna do admin e botão "Gestão" do formulário) abre o resultado de um projeto no Gestão sem login (spec `projeto-resultado-gestao`). A spec `telegram-lista-canais-ajustes` (issue #40) acrescentou o índice do projeto ao link:

```
https://capitu2.minerva.ibict.br/dashboard?hash=101-…&ds=telegram&idx=capitu
```

O link mistura dois mecanismos que não combinam:

- **`ds`** escolhe um `DataSource` do Gestão, que traz a conexão (host, porta, credenciais), o índice e os grupos com acesso. Cada índice novo exige um `DataSource` novo.
- **`idx`** é o índice do projeto (`Projeto.prefix`). Ele só faz sentido se a conexão vier de outro lugar.

Hoje o `idx` depende do `ds=telegram`. Por isso o ambiente do Gestão precisa de um `DataSource` `telegram`, e o link só existe para projetos Telegram. O suporte a `idx` entrou no `origin/master` do Gestão com o merge de `feature/indice-projeto` (`c44fd65`); ambientes publicados antes dele recusam links como o do projeto 101 (403).

Esta spec separa os dois modos. O link tem **ou** `ds` **ou** `idx`, nunca os dois:

| Modo | Link | Conexão no Gestão | Índice consultado |
|---|---|---|---|
| `ds` (já existe) | `?hash=…&ds=<slug>` | `DataSource` `<slug>` | `conexao['index']` do `DataSource` |
| `idx` (novo) | `?hash=…&idx=<prefixo>` | `DataSource` padrão, de slug `*` | `{prefixo}-*` |

O Capitu passa a gerar só links no modo `idx`. O modo `ds` continua no Gestão para os links já distribuídos sem `idx`. A parte do Gestão está na spec `gestao-minerva/.spec/resultado-por-indice/`.

## Glossário
- **Prefixo válido:** `Projeto.prefix` que casa com `^[a-z][a-z0-9-]{0,19}$` (`indice_valido`, `core/hash_projeto.py`), a mesma regra do Gestão.
- **`DS_PADRAO`:** constante `'*'`, o slug do `DataSource` padrão no Gestão. Entra no hash do modo `idx`, mas não vai na URL.

## Requisitos

### 1. Link no modo `idx`
**User story:** Como admin, quero criar um índice novo para um projeto e ver o resultado no Gestão sem cadastrar um `DataSource` para ele.

Critérios de aceite:
1. WHEN o projeto tem prefixo válido THEN `Projeto.url_resultado` SHALL retornar `{GESTAO_URL}/dashboard?hash={token}&idx={prefix}`, com os parâmetros codificados (`urlencode`) e **sem** o parâmetro `ds`.
2. O token SHALL ser `{projeto.id}-{hash}`, com `hash` = HMAC-SHA256 de `"projeto:{id}:*:{prefix}"` (`hash_projeto(id, DS_PADRAO, prefix)`), com a chave `PROJETO_HASH_KEY`, em hexadecimal, truncado em 32 caracteres.
3. A mensagem do modo `idx` SHALL ser diferente das mensagens do modo `ds` (`"projeto:{id}:{ds}"`) e do modo combinado da issue #40 (`"projeto:{id}:{ds}:{idx}"`), inclusive quando o prefixo e o `ds` têm o mesmo valor (ex.: `telegram`). Assim, um token de um modo nunca vale no outro.
4. WHEN o prefixo está vazio ou fora da regra THEN `url_resultado` SHALL retornar `None`.
5. `url_resultado` SHALL continuar retornando `None` WHEN `GESTAO_URL` ou `PROJETO_HASH_KEY` estiver vazio.
6. WHEN o admin troca o prefixo THEN o link SHALL mudar junto. O link anterior continua válido para o índice que ele carrega.

### 2. Projetos de qualquer rede
**User story:** Como usuário do Capitu, quero ver o resultado de qualquer projeto meu que tenha um índice, não só os do Telegram.

Critérios de aceite:
1. O link SHALL depender só do prefixo válido (req. 1.1), sem checar a rede do projeto. Projetos Twitter, YouTube e Telegram com prefixo válido ganham o link.
2. Isso SHALL valer nos três lugares que usam `url_resultado`:
   - a coluna "Resultado" de `/painel/` ("Ver resultado");
   - a coluna "Resultado" da lista de monitoramentos no admin (`link_resultado`);
   - o botão "Gestão" do formulário do monitoramento (`ProjetoAdmin.get_buttons`).
3. Projetos sem prefixo válido SHALL exibir "—" no painel e no admin, e o formulário SHALL NOT exibir o botão "Gestão". Isso inclui projetos Telegram antigos sem prefixo, que hoje têm o link `ds=telegram` (ver Decisão 3).
4. As demais regras do painel e do botão não mudam: coluna exibida só com `GESTAO_URL` e `PROJETO_HASH_KEY`, nova aba (`target="_blank"`, `rel="noopener"`), botão ausente na tela de inclusão.

### 3. Fim do modo combinado e do `ds` no Capitu
Critérios de aceite:
1. O Capitu SHALL NOT gerar links com `ds`, nem com `ds` e `idx` juntos.
2. A constante `DS_TELEGRAM` SHALL ser removida de `telegram/models.py` e dos testes, porque nada mais a usa. `PREFIXO_TELEGRAM = 'telegram'` continua sendo gravado na criação de projetos Telegram (req. 3.6 de `telegram-lista-canais-ajustes`).
3. Os links combinados (`ds=telegram&idx=…`) já distribuídos deixam de valer: o Gestão responde 403 (Decisão 1). Para reenviar o resultado, é preciso copiar o link novo do painel ou do botão "Gestão".

### 4. Compatibilidade do hash com o Gestão
Critérios de aceite:
1. `hash_projeto` SHALL continuar com a assinatura `hash_projeto(projeto_id, ds, indice='')`. O modo `idx` é a chamada com `ds = DS_PADRAO`.
2. Um teste SHALL fixar a fórmula: `hash_projeto(100, '*', 'capitu')` é o HMAC da mensagem `projeto:100:*:capitu`. O teste do Gestão (`test_formula_do_modo_idx`) fixa a mesma mensagem.
3. Um teste SHALL garantir que, para o projeto 100, os tokens de `(telegram)`, `(*, telegram)` e `(telegram, telegram)` são diferentes entre si.

## Fora de escopo
- Mudanças no Gestão: estão na spec `gestao-minerva/.spec/resultado-por-indice/`.
- Gerar links no modo `ds` pelo Capitu.
- Preencher o prefixo dos projetos antigos que não o têm (ver tarefa 0.2).
- Revogar o link de um projeto específico (Decisão 4 de `projeto-resultado-gestao`).
- Mudar a regra de nome do índice ou o `clean_prefix` do admin.

## Pendências
1. **Onde estão os documentos de cada rede.** Telegram e Twitter gravam em `{prefixo}-{ano}-{mês}-{nível}` com `monitoramento_id = Projeto.id` (`vtrack-consumidor`: `telegram_vtracker.py:102,174`, `twitter_vtracker.py:275,363`). O YouTube ainda não foi conferido. Se alguma rede gravar fora desse padrão ou sem `monitoramento_id`, o link abre um dashboard vazio.
2. **Mesmo cluster.** O modo `idx` consulta o OpenSearch do `DataSource` `*`. Um prefixo gravado em outro cluster não aparece.

## Decisões
1. **Links combinados `ds`+`idx` passam a dar 403 (decidido em 06/12/2026).** Ambientes do Gestão publicados a partir do `origin/master` atual aceitam esses links e passam a recusá-los com a nova entrega do Gestão; por isso o Capitu é publicado logo depois. Manter os dois formatos só preservaria um formato que não se quer mais.
2. **Conexão do modo `idx`: um `DataSource` de slug `*` em cada ambiente do Gestão (decidido em 06/12/2026).** O Gestão usa essa conexão quando o link não traz `ds`.
3. **Link para todo projeto com prefixo válido, de qualquer rede; sem prefixo, sem link (decidido em 06/12/2026).** Vale no painel e no botão "Gestão". Projetos Telegram antigos sem prefixo perdem o link `ds=telegram`. Para recuperá-lo, basta preencher o prefixo no admin.
4. **Modo `idx` só para o link com hash.** Usuários logados no Gestão continuam escolhendo o dataset por `?ds=`.

> Esta spec altera: `projeto-resultado-gestao` (req. 2 e 3), `telegram-lista-canais-ajustes` (req. 3.1 a 3.3) e `projeto-botao-gestao` (req. 1.3).
