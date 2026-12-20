# Plano de migração

1. Desenvolver e testar em PostgreSQL separado.
2. Criar migrations Django e validar constraints.
3. Preparar importador independente, somente leitura no banco antigo.
4. Fazer backup e validar amostras em ambiente isolado.
5. Solicitar autorização expressa antes de qualquer migração real.
6. Executar migração controlada e revisar permissões.

Nenhuma etapa deste plano autoriza alteração no Supabase de produção. Pagamentos e reembolsos antigos permanecem como legado e não participam do novo fluxo.
