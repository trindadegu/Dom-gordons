# Banco de dados

O alvo da aplicação nova é PostgreSQL separado. Django ORM e migrations serão a fonte da estrutura. O uso de SQLite nesta primeira validação é apenas um fallback local, não a decisão de produção.

Entidades previstas: usuário/perfil, serviço, categoria, profissional, habilitação, expediente, pausa, ausência, agendamento, serviços do agendamento, observação interna, histórico e configurações do negócio.

O preço e a duração do catálogo terão snapshots no agendamento. A constraint de não sobreposição será específica para PostgreSQL e deverá ser testada em banco de desenvolvimento antes da produção.
