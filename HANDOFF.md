# HANDOFF — Dom Gordons Django

## Ponto de parada

Versão de vitrine preparada a partir da cópia auditada. Projeto local em Django, sem Manus, sem credenciais e sem banco externo/Supabase; apenas SQLite local/testes e dados demonstrativos.

## Finalizado nesta rodada

1. **Senha completa**: recuperação por e-mail e alteração de senha com fluxo nativo do Django, templates próprios no visual noir/latão, links no login e na conta. Desenvolvimento usa e-mail console documentado.
2. **Perfil do cliente**: modelo `CustomerProfile` com nome de exibição e telefone opcional, migration `accounts.0001_initial`, formulário na conta, validação leve de telefone brasileiro e testes de isolamento.
3. **Antecedências configuráveis**: `BOOKING_MIN_LEAD_MINUTES`, `CANCEL_MIN_LEAD_MINUTES` e `RESCHEDULE_MIN_LEAD_MINUTES`, padrão `0` para não impor regra comercial sem confirmação; mensagens claras e testes de borda, incluindo limite exato permitido.
4. **Endurecimento de produção**: `DJANGO_ENV=production` exige `DJANGO_SECRET_KEY` forte e `DJANGO_ALLOWED_HOSTS`; DEBUG desligado por padrão em produção; CSRF trusted origins, cookies seguros, HTTPS redirect, HSTS, referrer policy e frame options configuráveis; `.env.example` completo sem valores reais; static files documentados com `collectstatic`.
5. **README de vitrine**: problema, funcionalidades, prints, stack, arquitetura, como rodar, configuração, testes, decisões técnicas, aprendizados e pendências honestas, sem bastidores internos.

## Comandos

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

Rotas: `/`, `/agendar/`, `/cadastro/`, `/entrar/`, `/esqueci-minha-senha/`, `/conta/`, `/conta/alterar-senha/`, `/painel/`, `/admin/`.

## Verificação

- `manage.py check`: sem problemas.
- `manage.py test`: **30 testes, OK**.
- HTTP local com SQLite demo fictício: `/`, `/agendar/`, `/entrar/`, `/cadastro/` e `/esqueci-minha-senha/` responderam 200; `/conta/` e `/painel/` sem login redirecionaram para autenticação.
- Prints reais locais gerados em `docs/screenshots/` (`home.png`, `agendar.png`, `conta.png`, `painel.png`) com dados demonstrativos fictícios.

## Pendências que dependem de dados reais

Confirmar horário definitivo, telefone/e-mail oficiais, logo e fotos reais; definir antecedências comerciais e política de no-show; CRUD visual fora do Admin; notificações/lembretes; PostgreSQL de desenvolvimento com constraint de não sobreposição e teste de concorrência; deploy demonstrativo com dados fictícios; chat/IA somente após arquitetura e custos aprovados.
