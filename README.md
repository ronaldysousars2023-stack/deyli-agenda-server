# Deyli Nails — servidor de agendamentos

Backend da agenda pública da Deyli Nails. A página pública chama este
servidor para criar e listar agendamentos.

## Como subir (Render, plano gratuito)

1. Crie um repositório público no GitHub (ex.: `deyli-agenda-server`)
   e suba estes arquivos: `server.py`, `render.yaml`,
   `requirements.txt`, `README.md`.
2. No Render, crie um Web Service a partir desse repositório
   (branch `main`, Python 3, plano Free).
   - Build Command: (vazio — não há dependências)
   - Start Command: `python3 server.py`
   - Health Check Path: `/health`
3. A URL pública fica `https://deyli-agenda-server.onrender.com`.

Não há nenhuma variável de ambiente ou segredo para configurar.
A chave Pix é exibida apenas pela página — nunca passa por aqui.

## Endpoints

- `GET /` — página de status
- `GET /health` — `{"status": "ok"}`
- `GET /api/slots?date=AAAA-MM-DD` — horários do dia com disponibilidade
- `POST /api/bookings` — cria agendamento
  (`service`, `date`, `time`, `client_name`, `client_phone`)
- `GET /api/bookings?date=AAAA-MM-DD` — lista agendamentos do dia
  (sem `date`, lista todos)
- `POST /api/bookings/<id>/confirm` — status `confirmado`
- `POST /api/bookings/<id>/complete` — status `concluído`
- `POST /api/bookings/<id>/cancel` — status `cancelado`
- `DELETE /api/bookings/<id>` — apaga o agendamento

## Regras

- Serviços e preços (confirmados): manicure pé e mão R$ 40,00;
  pé ou mão R$ 25,00; molde F1 R$ 120,00; alongamento R$ 80,00;
  SPA R$ 60,00. O sinal é sempre 50% do valor do serviço.
- Horários: segunda a sábado, de hora em hora, 09:00–18:00.
  Domingo fechado. Horário ocupado ou passado é recusado.
- O servidor nunca registra telefone, chave Pix ou payload completo
  nos logs — só id e status do agendamento.

## Armazenamento

Os agendamentos ficam no arquivo `bookings.json` ao lado do
`server.py`.

**Atenção:** no plano gratuito do Render o disco é efêmero — os
agendamentos podem ser perdidos num redeploy ou reinício do serviço.
Para produção de verdade, trocar por um banco persistente.

## Teste local

```bash
python3 server.py
curl http://localhost:8080/health
curl http://localhost:8080/api/slots?date=2026-12-09
```
