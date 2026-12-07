# Requisitos — Botão "Gestão" no formulário do monitoramento

## Introdução
No admin da Capitu, o formulário do monitoramento (`/admin/core/projeto/<id>/change/`) tem botões no topo (`PowerButton`): Histórico, Estatísticas, Nuvem de Palavras, Visão, Adicionar termo etc. A lista de monitoramentos já tem a coluna "Resultado", com o link para o Gestão (`Projeto.url_resultado`, spec `projeto-resultado-gestao`).

Esta feature leva o mesmo link para um botão no topo do formulário, junto dos outros.

### Premissas
- O link é o de `Projeto.url_resultado`: `{GESTAO_URL}/dashboard?hash=...&ds=telegram[&idx=prefixo]`. O hash dá acesso ao resultado do projeto no Gestão **sem login** e só àquele projeto.
- Não há perfilamento próprio: quem consegue abrir o monitoramento no admin vê o botão, e quem tem o link vê o resultado no Gestão.

## Requisitos

### 1. Botão "Gestão"
Critérios de aceite:
1. O formulário de alteração do monitoramento SHALL exibir um `PowerButton` "Gestão", no mesmo estilo dos outros botões do topo, como o "Adicionar termo".
2. O botão SHALL apontar para `Projeto.url_resultado` e abrir em nova aba (`target="_blank"`, `rel="noopener"`).
3. O botão SHALL aparecer só WHEN `url_resultado` existe. A regra é a mesma da coluna "Resultado": projeto com a rede Telegram, com `GESTAO_URL` e `PROJETO_HASH_KEY` configurados. Senão, o botão não aparece.
   > **Alterado pela spec `resultado-por-indice`:** a regra passa a ser projeto de qualquer rede com prefixo válido.
4. O botão SHALL NOT depender de permissão além do acesso ao próprio monitoramento no admin: todo usuário que abre o formulário o vê, sem checar dono ou grupo.
5. A tela de inclusão (`/add/`) SHALL NOT exibir o botão, porque o projeto ainda não existe.
6. O formulário SHALL abrir também no modo só de leitura (usuário staff fora do grupo do projeto, `projeto_readonly`). Antes, o `get_form` dava `KeyError: 'objetivo'` (erro 500) nesse caso, porque o campo não está no formulário só de leitura; sem a correção, esses usuários não chegariam ao botão.

## Fora de escopo
- Mudar a regra do `url_resultado` (por exemplo, link para projetos sem a rede Telegram).
- Login ou perfis no Gestão.

## Decisões
1. **Mesma regra do Resultado (decidido em 05/12/2026).** O botão aparece só quando `url_resultado` existe. A alternativa, mostrar para todos os projetos, exigiria mudar o `url_resultado` (o `ds` é fixo `telegram`), e projetos sem prefixo cairiam num índice sem os dados deles.
