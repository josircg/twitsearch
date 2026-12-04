# Tarefas — Botão "Gestão" no formulário do monitoramento

- [x] 0. Decisão: mesma regra do link "Resultado" (requirements, Decisão 1)
- [x] 1. `PowerButton` "Gestão" em `ProjetoAdmin.get_buttons` (req. 1.1–1.5)
- [x] 1.1 `get_form` sem `KeyError: 'objetivo'` no formulário só de leitura (req. 1.6)
- [x] 2. Testes conforme o design
  - Feito (05/12): `core/tests_admin_botao_gestao.py` com 8 testes OK. A suíte `core telegram utils` roda 309 testes, e o único erro é o antigo do prefixo.
- [ ] 3. Conferir no navegador: o botão aparece ao lado de "Adicionar termo" e abre o dashboard do projeto no Gestão em nova aba
