# Design — Botão "Gestão" no formulário do monitoramento

| Arquivo | Alteração |
|---|---|
| `core/admin.py` | Em `ProjetoAdmin.get_buttons`, com `object_id`, acrescenta o `PowerButton` "Gestão" quando `url_resultado` existe |
| `core/admin.py` | Em `ProjetoAdmin.get_form`, ajusta o widget de `objetivo` só se o campo estiver no form (como já era com `stopwords`), para o formulário só de leitura abrir (req. 1.6) |
| `core/tests_admin_botao_gestao.py` (novo) | Testes abaixo |

```python
# core/admin.py — ProjetoAdmin.get_buttons, depois de "Adicionar termo"
url_gestao = object.url_resultado
if url_gestao:
    buttons.append(
        PowerButton(url=url_gestao, label='Gestão',
                    attrs={'class': 'historylink', 'target': '_blank', 'rel': 'noopener'})
    )
```

- `attrs` segue o padrão que o próprio poweradmin usa para links externos (`class` `historylink` + `target`/`rel`). O template junta os atributos no `<a>`.
- `url_resultado` consulta as redes do projeto: uma consulta a mais, só no formulário de um projeto.
- Nenhuma checagem de usuário: `get_buttons` só é chamado para quem já abriu o formulário.

## Testes
- Projeto Telegram, com `GESTAO_URL` e `PROJETO_HASH_KEY`: o formulário tem o botão "Gestão" com o `href` de `url_resultado` (com `&amp;` no HTML) e `target="_blank"`.
- Projeto sem a rede Telegram: sem botão.
- Sem `GESTAO_URL` ou sem `PROJETO_HASH_KEY`: sem botão.
- Projeto com prefixo válido: o `href` leva `idx=<prefixo>`.
- Usuário staff que não é dono do projeto, com permissão de ver monitoramentos: vê o botão, tanto do grupo do projeto quanto fora dele (formulário só de leitura).
- Tela de inclusão: sem botão.
