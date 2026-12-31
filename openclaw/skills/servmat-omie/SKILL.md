---
name: servmat-omie
description: Consultar a saúde da leitura de pedidos de compra e os totais de vínculos por OS no ServMat. Usar sob solicitação para verificar a última execução ou pendências de conferência.
---

# Monitor de compras

Execute apenas `python3 {baseDir}/scripts/estado.py`. Leia o resumo agregado produzido pelo processo determinístico. Não acesse o ERP, banco, cofre, Docker, arquivos de ambiente ou mensagens. Não inicie rotinas nem confirme vínculos.

Informe a hora da última execução, a última leitura completa disponível, a janela em dias e os totais retornados. Os totais de automáticos e manuais contam vínculos confirmados. Pendências contam documentos. Indique Acompanhamento do Pedido → Conferir pendências para análise humana.

Em falha, atraso ou arquivo indisponível, sinalize que a atualização não está comprovada. Um resultado vazio vale somente para o escopo e período consultados. Nunca declare ausência geral no ERP nem trate a conferência como aprovação comercial. Não envie notificações externas.
