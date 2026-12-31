# ServMat e Omie em modo de observação

## O que o painel mostra

Em Acompanhamento do Pedido (`/pedido`), qualquer usuário do painel pode filtrar as linhas locais por OS ou número do pedido. Uma linha salva aparece mesmo sem itens. Se houver vários números para uma rota, o primeiro permanece no campo legado e os demais ficam em `pedido_numeros`. A rota sem itens ou com vários números não permite solicitar nem cobrar pelo painel. Para evitar reaproveitar aceite ou NF, alterações comerciais em uma rota com vários pedidos exigem conciliação fora deste fluxo. Não existe divisão de cobrança por pedido neste piloto.

Administradores podem buscar um número completo de OS Auvo, SOULMV, pedido ou documento no espelho local. A busca também aceita ID externo Auvo e código de integração Omie. A tela separa as OS locais dos documentos observados. O limite da consulta é 100 resultados por lista. Verifique o tipo, a empresa, o parceiro, a janela e a evidência antes de confirmar ou rejeitar cada sugestão. A decisão é versionada e auditada no ServMat. Ela não altera os campos comerciais, liberações, cobranças ou mensagens.

- `POST /api/omie/buscar` recebe `{"termo":"0001"}`. Pesquisa somente o SQLite. Termo vazio retorna o estado das consultas.
- `POST /api/omie/vinculos/{id}` recebe `{"versao":1,"decisao":"confirmado"}` ou a decisão `rejeitado`. Retorna 409 se desatualizada, indisponível ou já decidida. Ambas as rotas exigem sessão de administrador e o cabeçalho do painel.
- `POST /api/integracao/{fonte}` continua restrito ao token de integração. Confira sempre o corpo da resposta. HTTP 200 indica lote integralmente válido, 207 indica parte inválida, 422 indica lote vazio ou totalmente inválido. O lote parcial preserva as linhas válidas. Os contadores separam gravações, repetições e erros. O último sucesso exige pelo menos uma linha válida e nenhum erro. Os carimbos legados não são considerados prova de sucesso.

## Compras com OS exata e conferência manual

O número exibido como **Pedido observado** é `omie_documentos.numero`, associado por `omie_vinculos`. A OS pode existir sem itens, o mesmo pedido pode atender várias OS e cada OS pode ter vários pedidos. O espelho não escreve em `pedidos`, `pedido_numeros`, `itens` ou `envios`. Não há autorização de execução, faturamento, cobrança, envio ou fechamento.

### Como identificar o campo antes de ligar

1. Obtenha autorização explícita de consulta e uma aplicação Omie com acesso adequado. Em homologação use a operação [PesquisarPedCompra](https://app.omie.com.br/api/v1/produtos/pedidocompra/). Confira empresa, cliente local, código do cliente Omie e IDs de cliente Auvo com um responsável. O fornecedor do pedido não identifica o cliente do serviço.
2. Compare no Omie dois pedidos conhecidos e um controle negativo com o objeto `pedidos_pesquisa[].cabecalho_consulta`, sem copiar a resposta para logs ou para o agente. `nCodPed` é o ID interno e `cNumero` é o número do pedido. `nCodFor` é o fornecedor. Verifique se o número da OS Auvo aparece, rotulado, em **um** destes campos homologáveis, `cObs`, `cObsInt`, `cCodIntPed` ou `cNumPedido`. O nome do campo sozinho não prova que ele contenha uma OS. Se estiver nos itens ou em outro campo, mantenha a associação manual.
3. Valide o mapeamento de `cContrato` (contrato de compra) para o cliente e o contrato local. Use uma configuração por escopo. Não reutilize o mesmo contrato de compra para clientes diferentes. Se o contrato não discrimina inequivocamente esse escopo, deixe o campo de OS desabilitado. Em compras não há confirmação direta do cliente final pelo código do fornecedor.
4. Sem configurar `SERVMAT_OMIE_CAMPO_OS`, o leitor permanece em conferência. Para habilitar o modo exato, informe esse campo e `SERVMAT_OMIE_CONTRATO_COMPRA` além do contrato local e demais variáveis. A lista de fornecedores e o contrato de compra são filtrados localmente. Outro contrato explícito é descartado. Ausência de contrato no pedido impede correspondência automática.

O leitor aceita apenas fragmentos inteiros como `OS 001234`, `O.S. Auvo: 001234` ou `OS 001234; OS 001235`. Cada OS precisa do próprio rótulo, separada por vírgula, ponto e vírgula ou quebra de linha. Compara de 4 a 20 dígitos como texto, preservando zeros à esquerda. Um número solto, uma NF, outro tipo de documento, sufixos, SOULMV isolado, trechos livres, conflitos e referências incompletas não confirmam OS automaticamente. Apenas pedidos de compra podem gerar a origem **automático por OS exata**. Cada OS precisa existir com cliente e ID Auvo aceitos.

Em **Acompanhamento do Pedido → Omie → Conferir pendências**, o administrador localiza os pedidos sem associação ou que exigem nova conferência. Pode também pesquisar o número completo, confirmar ou rejeitar sugestões e informar a OS para um pedido sem referência. Para corrigir uma associação rejeite a incorreta e vincule a correta. A API exige a versão da associação ou o ID da leitura para inclusão manual. Após conflito HTTP 409, repita a busca. O vínculo é observacional inclusive quando confirmado por uma pessoa.

O histórico em `eventos` registra a transição, o responsável, a origem, a referência, o ID da leitura e a evidência. Mudanças relevantes revalidam a associação automática. Decisões humanas permanecem no campo `decisao` e no histórico, mesmo se a linha passar a desatualizada. A próxima leitura nunca decide novamente pelo operador. Repetir a mesma leitura não duplica associações nem eventos de decisão. Consultas fora da janela atual ficam no banco, fora da lista ativa.

### Rotina periódica e OpenClaw

A rotina é um processo Python separado. O OpenClaw só monitora o resumo. Não instale agenda, serviço ou credenciais no workspace do agente. Para homologação isolada, além das variáveis do leitor, configure os parâmetros abaixo no processo da rotina.

| Variável | Valor |
| --- | --- |
| `SERVMAT_OMIE_ROTINA` | Ativa apenas com 1 e com `SERVMAT_OMIE_OBSERVAR=1` |
| `SERVMAT_OMIE_CAMPO_OS` | Um dos quatro campos homologados |
| `SERVMAT_OMIE_CONTRATO_COMPRA` | Código textual exato de `cContrato`, até 20 caracteres |
| `SERVMAT_OMIE_DIAS` | De 1 a 31 dias incluindo hoje em São Paulo. Padrão 7 |
| `SERVMAT_OMIE_INTERVALO_MIN` | De 15 a 1440 minutos após cada ciclo. Padrão 60 |
| `SERVMAT_OMIE_STATUS_DIR` | Diretório absoluto, privado, gravável e separado dos dados |

Use `python -m servmat.rotina_omie --uma-vez` em uma cópia migrada sem saídas comerciais. Confira o resumo e a tela com os documentos de controle. Repita para comprovar idempotência. Uma mudança de número deve invalidar uma tela antiga. A rejeição humana deve sobreviver à releitura. Para retomar períodos fora da janela, rode a consulta manual com as datas desejadas e depois recarregue a janela atual.

Após autorização de implantação, use uma única instância de `python -m servmat.rotina_omie` por escopo, sem outro agendador concorrente. A primeira consulta começa ao iniciar o processo. Falhas de autenticação, permissão ou banco interrompem o processo. Demais falhas mantêm o último espelho e aguardam o intervalo. A saída JSON e `omie-status.json` trazem contagens, horário e estado. Pendências contam documentos, automáticos e manuais contam vínculos. Os totais refletem o último ciclo.

Para a [skill servmat-omie](../openclaw/skills/servmat-omie/SKILL.md), disponibilize **apenas o diretório de resumo** em leitura em `/run/servmat-omie` com permissão de leitura para o monitor. Monte o diretório, pois o arquivo é substituído atomicamente. Não dê acesso a banco ou cofre. O monitor aponta atraso após o intervalo mais 15 minutos. Sem arquivo válido, reporta indisponibilidade. Nenhum componente envia alertas externos.

### Migração e reversão desta etapa

Use o procedimento de backup abaixo antes da atualização. A migração acrescenta a lista de IDs autorizados por leitura e campos de origem, decisão e data aos vínculos. Confirmações e rejeições anteriores ficam manuais, sem inventar data. Faça nova leitura autorizada antes de revisar dados legados. Para reversão pare primeiro o processo periódico. A versão anterior não conhece a precedência das decisões manuais. Não rode o leitor antigo sobre a base nova. Preserve as decisões e restaure a cópia verificada conforme o procedimento abaixo.

## Leitura manual, desligada por padrão

Nenhum agendador foi habilitado. A execução manual dispensa o processo periódico. A API web não chama o Omie. Somente o processo de consulta precisa das credenciais. Injete as variáveis por cofre em um processo separado, sem registrá-las no histórico ou em arquivos versionados. Use acesso previamente autorizado para leitura. Não compartilhe sessão web, token da central ou chaves com o painel.

| Variável | Finalidade |
| --- | --- |
| `SERVMAT_BANCO` | Caminho absoluto do SQLite já migrado |
| `SERVMAT_OMIE_OBSERVAR` | Exatamente 1 para habilitar o leitor |
| `SERVMAT_OMIE_APP_KEY`, `SERVMAT_OMIE_APP_SECRET` | Par da aplicação autorizada |
| `SERVMAT_OMIE_EMPRESA` | Identificador estável da empresa Omie |
| `SERVMAT_OMIE_CLIENTE`, `SERVMAT_OMIE_COD_CLIENTE` | Nome canônico local e código numérico Omie conferidos |
| `SERVMAT_OMIE_AUVO_CLIENTES` | IDs Auvo conferidos, separados por vírgula |
| `SERVMAT_OMIE_CONTRATO` | Referência do escopo configurado, se conhecida. Não comprova o contrato do documento |
| `SERVMAT_OMIE_FORNECEDORES` | Lista numérica obrigatória para compras. A filtragem é local após leitura da página |

Somente após autorização, com a pasta `servmat/` como diretório de trabalho, use `python -m servmat.consultar_omie venda 2026-01-01 2026-01-07` com o período desejado. Execute uma consulta por vez. Cada opção usa um POST de leitura fixo, sem seguir redirecionamentos.

| Opção | Referência oficial | Escopo |
| --- | --- | --- |
| venda | [ListarPedidos](https://app.omie.com.br/api/v1/produtos/pedido/) | Pedidos de venda do cliente |
| compra | [PesquisarPedCompra](https://app.omie.com.br/api/v1/produtos/pedidocompra/) | Fornecedores permitidos. Não atribuir uma compra ao cliente só pelo fornecedor |
| os | [ListarOS](https://app.omie.com.br/api/v1/servicos/os/) | OS Omie distintas das OS Auvo |
| nfe | [ListarNF](https://app.omie.com.br/api/v1/produtos/nfconsultar/) | NF-e de saída e ID do pedido pai, quando disponível. Não inclui NFS-e |

Cada janela cobre até 31 dias, 100 páginas de 50 registros. As datas têm a semântica do filtro de cada serviço. Páginas incompletas, repetidas, divergência de cliente, erro de autenticação e erro de transporte impedem publicar a janela. Falhas retornam código de saída diferente de zero. A última janela completa por empresa, cliente, contrato e tipo substitui a anterior no painel, inclusive quando vazia. Os registros locais permanecem preservados. A tela identifica a última leitura completa e bloqueia decisões se a tentativa seguinte falhou ou foi interrompida. Uma ausência no espelho não comprova ausência no ERP.

As sugestões exigem cliente local e ID Auvo permitidos, além de referência rotulada de OS ou SOULMV. Dígitos soltos não bastam. Várias OS podem apontar para o mesmo documento e vice-versa. Mudanças nas referências invalidam decisões anteriores. A NF-e pode ser pesquisada pelo ID de seu pedido de venda, sem herdar aprovação. A coleta usa `customerId`, `externalId`, `orientation` e o relato. O texto da orientação não é copiado para o espelho. Validar esses campos na central antes de liberar o piloto. OS anteriores precisam de recoleta para recuperar as chaves. Depois, repetir a leitura da janela correspondente.

## Testes e implantação controlada

1. Na pasta `servmat/` rode `python -m pytest -q`. Em `web/` rode `npm ci` e `npm run build`. Na raiz, em Linux, rode `python -m unittest discover -s deploy/servmat -p test_backup_sqlite.py`.
2. Exija revisão e autorização específica de implantação. Registre a versão, o digest da imagem ativa e o volume utilizado. Pause escritores e rotinas. Mantenha envio e leitura externa desligados no ensaio. Não execute o leitor em produção durante a instalação.
3. Antes da migração use `python3 deploy/servmat/backup_sqlite.py --source <banco> --output <destino-inédito>` com Python em Linux. Preserve também os arquivos do volume, configuração e permissões em local restrito. Verifique a cópia com `PRAGMA integrity_check` e `PRAGMA foreign_key_check`. Registre contagens de OS, itens, pedidos e envios. Restaure primeiro em diretório de teste isolado.
4. Teste a nova imagem sobre a cópia sem saídas externas. O início da aplicação executa `banco.criar`. A migração cria tabelas adicionais e copia os números antigos com `INSERT OR IGNORE`. Repetir a inicialização não deve duplicar registros. Compare contagens e chaves, verifique `/health`, login, `/pedido`, busca, bloqueios e trilha. Promova apenas a imagem revisada depois desses testes.
5. Para reverter, interrompa a versão nova e os escritores. Preserve um snapshot do estado pós-migração. Se houve dados novos, reconcilie-os antes de qualquer restauração. Restaure a cópia verificada em diretório limpo, sem reaproveitar WAL ou SHM, e retome a imagem e configuração anteriores. Valide integridade, contagens e painel antes de reabrir o acesso.
6. Em homologação autorizada, comparar uma janela pequena com a tela do ERP, incluindo um documento conhecido de cada tipo, uma ausência conhecida e um caso de várias OS. Conferir IDs e permissões. Repetir sem duplicação. Confirmar que nenhuma decisão de observação cria pedidos, confirma aceite ou envia mensagens. Fixtures sintéticas não validam credenciais nem a resposta real do provedor.
