# Design — Link "Resultado" pelo índice do projeto (modo `idx`)

## Visão geral
```
Capitu                                         Gestão
Projeto.prefix = 'capitu' (válido)
  hash = HMAC("projeto:101:*:capitu")
  /dashboard?hash=101-…&idx=capitu    ───────►  sem ds → modo idx
                                                valida_hash(token, '*', 'capitu')
                                                conexão = DataSource '*'
                                                índice  = 'capitu-*'
                                                filtro  = monitoramento_id 101

Projeto.prefix = ''  →  url_resultado = None  (painel "—", sem botão "Gestão")
```

O `*` faz o papel do `ds` dentro do hash, mas não vai na URL. Por isso o modo `idx` reaproveita `hash_projeto(id, ds, indice)` sem mudar a fórmula: a mensagem `projeto:{id}:*:{idx}` não coincide com `projeto:{id}:{ds}` nem com `projeto:{id}:{ds}:{idx}`, porque nenhum slug de `DataSource` pode ser `*`, e o Gestão recusa `ds=*` na URL.

## Componentes

| Arquivo | Alteração |
|---|---|
| `core/hash_projeto.py` | Nova constante `DS_PADRAO = '*'` (comentário: slug do `DataSource` padrão do Gestão; entra só no hash). `hash_projeto`, `token_projeto` e `indice_valido` não mudam |
| `core/models.py` | `url_resultado` reescrito (abaixo). Sai o import de `DS_TELEGRAM` |
| `telegram/models.py` | Remove `DS_TELEGRAM` e o comentário dele. Mantém `PREFIXO_TELEGRAM` |
| `core/admin.py` | Atualizar o comentário de `get_queryset` (`link_resultado` não consulta mais as redes). O `prefetch_related('redes')` pode ficar se outra coluna usar as redes; se não usar, sai |
| `core/views.py` (`painel`) | Sem mudança. Conferir se o `prefetch_related('redes')` ainda é usado pelo template; o teste de 4 consultas continua valendo |
| `templates/painel.html` | Sem mudança: já mostra "—" quando `url_resultado` é `None` |
| `core/tests.py`, `telegram/tests.py`, `core/tests_admin_botao_gestao.py` | Ajustes da seção "Testes" |
| `doc/local.py` | Comentário de `GESTAO_URL`: o ambiente precisa do `DataSource` `*` |
| Specs antigas | Nota "Alterado pela spec `resultado-por-indice`" nos requisitos citados no fim de `requirements.md` |

```python
# core/models.py — Projeto
@property
def url_resultado(self):
    # modo idx do Gestão: a conexão vem do DataSource padrão ('*'), o índice é '{prefix}-*'.
    # Vale para qualquer rede; sem prefixo válido não há link
    gestao_url = getattr(settings, 'GESTAO_URL', '')
    if not (gestao_url and getattr(settings, 'PROJETO_HASH_KEY', '')):
        return None
    if not indice_valido(self.prefix):
        return None
    params = urlencode({'hash': token_projeto(self.pk, DS_PADRAO, self.prefix), 'idx': self.prefix})
    return f'{gestao_url.rstrip("/")}/dashboard?{params}'
```

- `url_resultado` deixa de ler `self.redes`. O painel e o admin deixam de depender do `prefetch` para esta coluna.
- `ProjetoAdmin.get_buttons` (botão "Gestão") não muda: ele já aparece só quando `url_resultado` existe.

## Decisões
- **`*` dentro do hash, fora da URL.** O Capitu não precisa saber o nome de nenhum `DataSource`, e o Gestão sabe que, sem `ds`, a conexão é a do `*`. Colocar `ds=*` na URL só abriria espaço para combinações inválidas.
- **Sem link para projeto sem prefixo.** O modo `ds` continua no Gestão, mas o Capitu não o usa mais. Assim, cada projeto tem um só formato de link.
- **Ordem de deploy: Gestão antes do Capitu.** Com o Capitu primeiro, os links novos (sem `ds`) dariam 403 no Gestão antigo, e o modo `idx` precisa do `DataSource` `*` já cadastrado.

## Testes

### `core/tests.py` (hash e `url_resultado`)
- `hash_projeto(100, DS_PADRAO, 'capitu') == self.esperado('projeto:100:*:capitu')`, no padrão de `test_formula_com_indice`. É a mesma mensagem que o Gestão fixa em `test_formula_do_modo_idx`.
- Para o projeto 100, `token_projeto(100, 'telegram')`, `token_projeto(100, '*', 'telegram')` e `token_projeto(100, 'telegram', 'telegram')` são diferentes.
- Projeto com `prefix='capitu'` → `url_resultado == f'{GESTAO}/dashboard?hash={token_projeto(pk, "*", "capitu")}&idx=capitu'`, sem `ds=`.
- Projeto Twitter com `prefix='twitter'` → link com `idx=twitter`. Substitui `assertIsNone(... rede=self.twitter, prefix='twitter' ...)`.
- Projeto sem prefixo (qualquer rede, inclusive Telegram) → `None`. Substitui o teste que esperava `ds=telegram`.
- Prefixo fora da regra (`Capitu`, `-abc`, `a*`, `1abc`) → `None`. Substitui `test_prefixo_fora_da_regra_usa_o_link_sem_idx`.
- Trocar o prefixo muda o link (teste atual, sem `ds`).
- Sem `GESTAO_URL` ou sem `PROJETO_HASH_KEY` → `None` (testes atuais).
- Remover a asserção `DS_TELEGRAM == 'telegram'`.

### `telegram/tests.py`
- Criação por `/telegram/projetos/novo/`: o projeto nasce com `prefix = PREFIXO_TELEGRAM` e o link termina em `?…&idx=telegram`, sem `ds=` (linha ~91 hoje: `endswith('&ds=telegram&idx=telegram')`).
- Linha ~507 hoje: `endswith('&ds=…&idx=vtrack-telegram-test')` passa a `endswith('&idx=vtrack-telegram-test')` e `'ds=' not in url`.

### `core/tests_admin_botao_gestao.py`
- "Projeto sem a rede Telegram: sem botão" passa a "Projeto Twitter com prefixo válido: com botão" e "Projeto sem prefixo: sem botão".
- `test_projeto_com_prefixo_leva_o_idx` continua e confere que não há `ds=`.

### Painel
- Projeto Twitter com prefixo → "Ver resultado". Projeto Telegram sem prefixo → "—". Com a coluna ligada, o painel continua com 4 consultas (ou menos, se o `prefetch` das redes sair).
