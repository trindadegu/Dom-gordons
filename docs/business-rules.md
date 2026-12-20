# Regras de negócio iniciais

- Fuso: `America/Sao_Paulo`.
- Intervalos são semiabertos: um atendimento pode começar exatamente quando outro termina.
- Um atendimento não pode ultrapassar o expediente ou atravessar uma pausa.
- Ausências e reservas bloqueiam o intervalo correspondente.
- O preço e a duração devem ser copiados para `AppointmentService` no momento da reserva.
- Dados internos não aparecem para clientes.
- A disponibilidade deve ser recalculada no servidor.

O horário de segunda a sábado, das 9h às 19h, com pausa das 12h às 13h, é somente demonstrativo e ainda precisa de confirmação.
