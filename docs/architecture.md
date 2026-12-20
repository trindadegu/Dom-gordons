# Arquitetura inicial

A nova aplicação será um Django tradicional com templates no servidor, CSS próprio e JavaScript puro. O banco de desenvolvimento será PostgreSQL, configurado por variáveis de ambiente. O banco Supabase de produção permanece fora do fluxo de desenvolvimento.

## Apps

- `site`: páginas públicas e identidade.
- `accounts`: autenticação, perfil e papéis.
- `catalog`: serviços, categorias, profissionais e habilitações.
- `scheduling`: expediente, pausas, ausências, disponibilidade e agendamentos.
- `dashboard`: operações de barbeiro e administração.

A regra de disponibilidade ficará em serviços Python reutilizáveis e será revalidada no backend durante a confirmação. A proteção final contra sobreposição será feita no PostgreSQL por constraint, transação e lock apropriados.
