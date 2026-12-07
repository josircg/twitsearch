# Tarefas — Link "Resultado" pelo índice do projeto (modo `idx`)

A parte do Gestão está em `gestao-minerva/.spec/resultado-por-indice/tasks.md` (implementada em 06/12/2026 na branch `feature/indice-projeto`, ainda sem commit). Esta parte foi implementada na branch `feat/resultado-por-indice`, também sem commit e vai para produção **antes** desta.

## 0. Antes de começar
- [x] 0.1 Decisões confirmadas (requirements.md, "Decisões"): combinado → 403; conexão pelo `DataSource` `*`; link para qualquer rede com prefixo; modo `idx` só no link com hash
- [ ] 0.2 Listar em produção os projetos que **perdem** o link (sem prefixo válido, hoje com `ds=telegram`) e os que **ganham** (outras redes com prefixo válido). Decidir com o admin se algum projeto antigo recebe prefixo
- [ ] 0.3 Conferir se o YouTube grava em `{prefixo}-*` e com `monitoramento_id = Projeto.id` (Pendência 1)

## Capitu (`twitsearch`)
- [x] 1. `DS_PADRAO = '*'` em `core/hash_projeto.py` (req. 1.2, 4.1)
- [x] 2. Reescrever `Projeto.url_resultado`: só `idx`, qualquer rede, `None` sem prefixo válido (req. 1, 2.1)
- [x] 3. Remover `DS_TELEGRAM` de `telegram/models.py`, `core/models.py` e dos testes (req. 3.2)
- [x] 4. Revisar os comentários e o `prefetch_related('redes')` em `core/admin.py` e `core/views.py` (só tirar o `prefetch` se nada mais usar as redes)
  - Feito: o `get_queryset` do admin, que só servia ao `link_resultado`, saiu. O painel mantém o `prefetch`, que o `editavel` usa
- [x] 5. Ajustar os testes conforme o design: `core/tests.py`, `telegram/tests.py` (~91 e ~507), `core/tests_admin_botao_gestao.py`, painel (req. 2.2–2.4, 4.2, 4.3)
- [x] 6. `doc/local.py`: o ambiente de `GESTAO_URL` precisa do `DataSource` `*`
- [x] 7. Notas "Alterado pela spec `resultado-por-indice`" em `projeto-resultado-gestao` (req. 2, 3), `telegram-lista-canais-ajustes` (req. 3.1–3.3) e `projeto-botao-gestao` (req. 1.3)
- [x] 8. Rodar a suíte `core telegram utils`
  - Feito (06/12): 319 testes OK (eram 314). O `manage.py test` do projeto é encoberto por `core/management/commands/test.py`; a suíte rodou pelo runner do Django, com SQLite em memória

## Deploy e verificação
- [ ] 9. Confirmar que o Gestão do `GESTAO_URL` já está com o modo `idx` e com o `DataSource` `*`
- [ ] 10. Publicar o Capitu
- [ ] 11. Conferir no navegador: projeto 101 → botão "Gestão" → link sem `ds`, com `idx=capitu` → dashboard do projeto. Projeto Twitter com prefixo → "Ver resultado" no painel. Projeto sem prefixo → "—" e sem botão
