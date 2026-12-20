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
- Chat/agente de IA: planejado para fase posterior, com ferramentas restritas e aprovação de arquitetura e custos; não implementado.

## Segurança

Nunca comite `.env`, senhas, `DATABASE_URL` real ou dados pessoais de clientes. Para demonstração pública, use somente dados fictícios. Antes de qualquer banco externo, use ambiente de desenvolvimento separado, backup e autorização expressa.
