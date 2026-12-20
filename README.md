# Dom Gordons — agendamento para barbearia

Site e sistema de agendamento da **Dom Gordons**, reconstruído em Django tradicional. O cliente escolhe serviços e profissional, vê apenas horários realmente disponíveis, confirma, cancela ou remarca; a equipe acompanha a agenda em painel restrito.

> **Estado:** projeto de portfólio funcional em ambiente local, com catálogo e expediente demonstrativos. Horário definitivo, telefone/e-mail oficiais, logo e fotos reais ainda precisam ser confirmados pela barbearia antes de uso comercial.

## Problema que resolve

Barbearias pequenas costumam depender de mensagens soltas para marcar horário, o que gera conflito de agenda, esquecimento e retrabalho. Este sistema centraliza catálogo, expediente, folgas e reservas, calculando a disponibilidade **no servidor** e impedindo dois clientes de reservarem o mesmo horário com o mesmo profissional.

## Funcionalidades

- Home com serviços ativos agrupados por categoria, preço em R$, duração e profissionais, carregados do banco.
- Agendamento com um ou vários serviços, soma de duração/preço e slots calculados no servidor considerando expediente, pausa, folgas, reservas e horários passados.
- Revisão antes de confirmar e confirmação transacional com revalidação de conflito e snapshot de nome, preço e duração de cada serviço.
- Cadastro, login, logout, recuperação e alteração de senha com templates próprios.
- Conta do cliente com perfil (nome de exibição e telefone opcional), próximos agendamentos separados do histórico, cancelamento e remarcação apenas dos próprios horários futuros confirmados.
- Antecedências mínimas configuráveis para agendar, cancelar e remarcar (padrão `0` minuto, aguardando confirmação comercial).
- Painel da equipe em `/painel/`, restrito a staff/superuser, usuário vinculado a um profissional ou grupo `Barbeiros`; profissional vinculado vê só a própria agenda.
- Django Admin para serviços, profissionais, habilitações, expediente, folgas e agendamentos.
- APIs internas do agente n8n em `/api/agente/v1/`, autenticadas servidor-a-servidor, para serviços, barbeiros, informações, disponibilidade, agendar/listar/cancelar/remarcar e handoff humano.

## Prints

Prints gerados localmente com dados demonstrativos fictícios:

| Home | Agendamento |
| --- | --- |
| ![Home da Dom Gordons](docs/screenshots/home.png) | ![Tela de agendamento](docs/screenshots/agendar.png) |

| Conta do cliente | Painel da equipe |
| --- | --- |
| ![Conta do cliente](docs/screenshots/conta.png) | ![Painel da equipe](docs/screenshots/painel.png) |

## Stack

- Python e Django 5
- Templates HTML, CSS próprio e JavaScript puro
- SQLite para desenvolvimento e testes locais
- PostgreSQL como banco-alvo via `DATABASE_URL`
- Identidade visual editorial noir com filetes de latão

## Arquitetura

```text
config/          settings por ambiente, URLs e WSGI
apps/catalog/    serviços, profissionais, habilitações, expediente, folgas, seed_demo
apps/scheduling/ disponibilidade, confirmação, cancelamento e remarcação
apps/accounts/   cadastro, login, senha, perfil e conta do cliente
apps/dashboard/  painel restrito da equipe/barbeiro
apps/agent_api/  APIs internas autenticadas para o agente n8n
apps/site/       página pública e filtros de moeda/duração
templates/       templates Django
static/          CSS da identidade visual
docs/            arquitetura, regras de negócio, banco e design system
```

Decisões técnicas principais:

- **Disponibilidade sempre no servidor:** o navegador nunca decide horário, preço ou conflito.
- **Intervalos semiabertos:** um atendimento pode começar exatamente quando outro termina.
- **Snapshot na reserva:** mudar o catálogo depois não altera preço/duração de agendamentos antigos.
- **Transação e trava do profissional** na confirmação e na remarcação, com revalidação de conflito.
- **Isolamento por usuário:** cliente só vê e altera os próprios agendamentos; profissional vinculado só vê a própria agenda.
- **Configuração por ambiente:** segredos, hosts, cookies seguros, e-mail e antecedências vêm de variáveis de ambiente; produção exige chave e hosts explícitos.

## Como rodar localmente

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py check
python manage.py test
python manage.py runserver
```

Abra `http://127.0.0.1:8000/`. Rotas principais: `/`, `/agendar/`, `/cadastro/`, `/entrar/`, `/esqueci-minha-senha/`, `/conta/`, `/conta/alterar-senha/`, `/painel/` e `/admin/`.

O `seed_demo` é idempotente e cria o catálogo demonstrativo com 17 serviços, os profissionais Gustavo e Claudinho e expediente de segunda a sábado, 09:00–19:00, com pausa das 12:00 às 13:00. **Esse expediente é demonstrativo** e está sinalizado na interface.

Para criar um administrador local:

```bash
python manage.py createsuperuser
```

Em desenvolvimento, o e-mail de recuperação de senha usa o backend de console: o link aparece no terminal do `runserver`, sem enviar e-mail real.

## Configuração e produção

Copie `.env.example` para `.env` apenas no seu ambiente e preencha valores reais fora do Git. Em produção, defina no mínimo:

```bash
DJANGO_ENV=production
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<chave longa, aleatória e exclusiva>
DJANGO_ALLOWED_HOSTS=<dominio>
DJANGO_CSRF_TRUSTED_ORIGINS=https://<dominio>
DATABASE_URL=<url do PostgreSQL>
```

Com `DJANGO_ENV=production`, o projeto recusa chave ausente ou de desenvolvimento e exige `DJANGO_ALLOWED_HOSTS`. Cookies seguros, redirecionamento HTTPS e HSTS ligam por padrão em produção e podem ser ajustados por ambiente. Para arquivos estáticos em produção, rode `python manage.py collectstatic` e sirva `staticfiles/` pelo servidor web ou CDN.

Antecedências, em minutos:

```bash
BOOKING_MIN_LEAD_MINUTES=0
CANCEL_MIN_LEAD_MINUTES=0
RESCHEDULE_MIN_LEAD_MINUTES=0
```

O padrão `0` não impõe regra comercial nova. Antes de ativar valores maiores, confirmar a política real da barbearia.

## Testes

```bash
python manage.py check
python manage.py test
```

A suíte cobre disponibilidade, pausa, conflito, fluxo de agendamento, snapshot, cancelamento, remarcação, isolamento entre clientes, painel restrito, perfil, telefone, recuperação/alteração de senha e limites de antecedência. Última execução local registrada no `HANDOFF.md`.

## O que aprendi construindo

- Modelar regras de agenda é mais difícil do que montar telas: pausa, folga, duração variável e conflito precisam concordar em todos os fluxos.
- Snapshot de preço/duração protege o histórico quando o catálogo muda.
- Testes com data dinâmica evitam suíte que quebra só porque o calendário avançou.
- Segurança de conta precisa de fluxo completo: recuperação, alteração, isolamento e mensagens que não vazam dados.
- Documentar pendências honestamente deixa o projeto mais confiável do que fingir que está pronto para produção.

## Pendências honestas

- Confirmar horário definitivo, telefone/e-mail oficiais, logo, fotos reais e regras comerciais de antecedência/no-show.
- CRUD visual de catálogo, expediente e folgas fora do Django Admin.
- Notificações e lembretes, somente após definir canal, custos e consentimento.
- Constraint PostgreSQL `EXCLUDE USING gist` e teste real de concorrência em PostgreSQL de desenvolvimento.
- Deploy demonstrativo com banco separado e dados fictícios.
- Chat no site implementado com fallback local sem n8n; para usar n8n, configurar webhook/segredo e credencial do modelo.

## Segurança

Nunca comite `.env`, senhas, `DATABASE_URL` real ou dados pessoais de clientes. Para demonstração pública, use somente dados fictícios. Antes de qualquer banco externo, use ambiente de desenvolvimento separado, backup e autorização expressa.


## Agente n8n — APIs Django

As APIs que o workflow do n8n chama ficam neste projeto, em `apps/agent_api/`, sob
`/api/agente/v1/`. O navegador do cliente nunca chama essas rotas nem recebe token:
quem chama é o n8n, servidor-a-servidor, com
`Authorization: Bearer <AGENT_INTERNAL_TOKEN>` (ou header `X-Agent-Internal-Token`).

| Ferramenta no n8n | Método e rota | Observação |
|---|---|---|
| `list_services` | `GET /api/agente/v1/services/` | serviços ativos, preço e duração |
| `list_barbers` | `GET /api/agente/v1/barbers/` | barbeiros ativos e serviços de cada um |
| `get_business_info` | `GET /api/agente/v1/business-info/` | endereço/canais por env + expediente do banco; `info_confirmed=false` até confirmar |
| `get_available_slots` | `POST /api/agente/v1/available-slots/` | `{service_id ou service_ids, barber_id (0=qualquer), date}` |
| `create_booking` | `POST /api/agente/v1/bookings/` | exige cliente existente (`customer_id` = id do usuário Django), revalida conflito e aceita `idempotency_key` |
| `list_my_appointments` | `GET /api/agente/v1/my-appointments/?customer_id=<id>` | só agendamentos futuros confirmados do próprio cliente |
| `cancel_booking` | `POST /api/agente/v1/bookings/cancel/` | só do próprio cliente, respeita antecedência |
| `reschedule_booking` | `POST /api/agente/v1/bookings/reschedule/` | só do próprio cliente, revalida disponibilidade |
| `request_human_handoff` | `POST /api/agente/v1/handoff/` | grava `AgentHandoff`, visível no Django Admin |

Respostas são JSON padronizado: sucesso `{"ok": true, "data": {...}}`; erro
`{"ok": false, "error": {"code": "...", "message": "..."}}`. Sem
`AGENT_INTERNAL_TOKEN` no servidor, as rotas respondem `503 agent_not_configured`;
token errado responde `401 unauthorized`. Criar/cancelar/remarcar com
`confirmed: false` é recusado — a confirmação explícita acontece na conversa e o
agente só chama a ferramenta depois dela.

Variáveis necessárias (valores reais só no ambiente, nunca no Git):

```bash
AGENT_INTERNAL_TOKEN=<token longo aleatório, igual no Django e no n8n>
AGENT_WEBHOOK_SECRET=<segredo que o Django enviará ao webhook do n8n>
BUSINESS_INFO_CONFIRMED=0
```

Para finalizar a automação ainda é preciso: hospedar este Django em URL pública
HTTPS, rodar `migrate` + catálogo real, colocar a URL em `DJANGO_BASE_URL`/Config
Django do n8n, conectar a Header Auth com o mesmo `AGENT_INTERNAL_TOKEN` nas
ferramentas HTTP, configurar a credencial do modelo de IA no n8n e testar o
webhook antes de publicar. O n8n/IA nunca acessam o banco direto.


## Chat no site, com ou sem n8n

O balão **Tirar dúvida** aparece em todas as páginas e chama `POST /chat/mensagem/`
no próprio Django (com CSRF e rate limit). Para testar **sem n8n**, deixe
`N8N_AGENT_WEBHOOK_URL` vazio: o fallback local responde serviços, preços,
profissionais, endereço/expediente e horários livres usando o banco atual.
Ele entende pt-BR como “corte mais sobrancelha no dia 23 às 9:40”: “dia 23”
é o próximo dia 23 a partir da data atual em America/Sao_Paulo, serviços
combinados preferem combo cadastrado, disponibilidade é real e o fluxo pede
confirmação antes de agendar/cancelar/remarcar. Sem login, deixa a seleção
pronta e pede entrar/criar conta, sem inventar cadastro.

Para usar o agente n8n, configure no ambiente do Django:

```bash
N8N_AGENT_WEBHOOK_URL=https://SEU-N8N/webhook/dom-gordons-agente
AGENT_WEBHOOK_SECRET=<mesmo segredo da Header Auth do webhook>
```

O Django envia `conversation_id`, `customer_id`, `channel`, `message`,
`current_datetime`, `current_date`, `timezone`, `date_interpretation` e `chat_state`
servidor-a-servidor com header `x-agent-secret`; se o n8n falhar, volta ao
fallback local. Nenhum segredo vai para o navegador.

## WhatsApp do barbeiro

Cadastre o número com DDI+DDD em **Django Admin → Barbeiros → WhatsApp** ou
defina `BUSINESS_WHATSAPP` como número geral. Sem número configurado, o botão
não aparece. Com número, a revisão/confirmação mostra botão para falar com o
barbeiro já com serviço, data e horário preenchidos.

## Painel do barbeiro e usuário genérico

Em `/painel/` a equipe vê métricas do dia, confirma/reconfirma, conclui,
cancela, marca não comparecimento e remarca agendamentos (revalidando
disponibilidade no banco), bloqueia horário/folga (some do site e do
agente; bloqueio sobre agendamento confirmado é recusado), chama o cliente
no WhatsApp quando ele cadastrou telefone e assume/resolve atendimentos
(handoffs) criados pelo agente. Profissional vinculado a um usuário vê e
mexe só na própria agenda.

Para criar o acesso genérico da equipe, defina a senha **só no ambiente**
(nunca no código/repo) e rode:

```bash
BARBER_GENERIC_PASSWORD='defina-no-ambiente' python manage.py create_generic_barber
```

Isso cria/atualiza `barbeiro@gmail.com` no grupo `Barbeiros` (sem staff).
Login em `/entrar/` com esse e-mail/usuário e a senha da variável; depois
acesse `/painel/`. Rodar de novo troca a senha para o valor atual da variável.

O chat mantém contexto entre mensagens (serviço, barbeiro ou "qualquer um",
dia e horário): trocar só o barbeiro ou só o dia não perde o resto, "dia 22"
(e até "dai 22") é o próximo dia 22, e horário ocupado é respondido como
ocupado — consultando agendamentos confirmados no banco — com os horários
livres mais próximos daquele barbeiro.
