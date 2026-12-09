"""Deyli Nails - servidor de agendamentos (stdlib only).

Backend da agenda publica da Deyli Nails. A pagina estatica (link
publico) chama este servidor para criar e listar agendamentos; sem
ele, nenhum agendamento e confirmado.

A senha da dona (PIN) NAO esta neste arquivo: ela vem SOMENTE da
variavel de ambiente OWNER_PASSWORD (segredo no Render). Os
endpoints da dona (listar, confirmar, concluir, cancelar e apagar
agendamentos) exigem o header X-Owner-Password igual a essa senha;
sem ela configurada, ninguem entra (falhe fechado). A senha nunca
e registrada em log. A chave Pix (124.947.653-40) e exibida apenas
pela pagina, nunca passa por este servidor. Este servidor guarda
somente os agendamentos (servicos, data, horario, nome e WhatsApp
da cliente, status).

Cada servico dura 60 minutos. Um agendamento pode ter VARIOS
servicos: preco e duracao somam, o sinal e sempre 50% do total, e o
horario fica bloqueado pela duracao somada (ex.: manicure pe e mao +
SPA = R$ 100,00, sinal R$ 50,00, 120 min).

Endpoints:
    GET  /                          -> pagina de status (HTML)
    GET  /health                   -> {"status": "ok"}
    GET  /api/slots?date=YYYY-MM-DD&services=nome1,nome2
                                    -> {"date": ..., "slots": [{"time": "09:00",
                                       "available": true}, ...]} (seg-sab,
                                       de hora em hora, 09:00-18:00). Um
                                       horario so aparece livre se o
                                       atendimento inteiro (duracao somada
                                       dos servicos) couber ate as 18:00 e
                                       nao bater com outro agendamento.
                                       Sem services, assume 60 min.
    POST /api/bookings             -> cria um agendamento
           body: {"services": ["<nome exato>", ...],
                  "date": "YYYY-MM-DD", "time": "HH:MM",
                  "client_name": "<nome>", "client_phone": "<whatsapp>"}
           (aceita tambem o formato antigo {"service": "<nome>"}).
           resposta 201: booking completo (id, services, service com o
           nome combinado, price total, deposit 50%, duration_minutes,
           date, time, client_name, client_phone, status "pendente")
           erros 400: servico/data/horario invalidos, domingo, passado,
           ou horario ja ocupado (409).
    GET  /api/bookings?date=YYYY-MM-DD   (exige senha da dona)
                                    -> {"date": ..., "bookings": [...]}
           sem date: lista todos os agendamentos.
    POST /api/bookings/<id>/confirm   -> status "confirmado" (senha)
    POST /api/bookings/<id>/complete  -> status "concluido" (senha)
    POST /api/bookings/<id>/cancel    -> status "cancelado" (senha)
    DELETE /api/bookings/<id>         -> apaga o agendamento (senha)

Armazenamento: arquivo JSON (bookings.json) ao lado deste arquivo.
ATENCAO: no plano gratuito do Render o disco e efemero — os
agendamentos podem ser perdidos num redeploy ou reinicio do servico.
Para producao de verdade, trocar por um banco persistente.

Run: python3 server.py   (port 8080 by default, override with PORT)
"""
import hmac
import json
import os
import re
import sys
import threading
import uuid
from datetime import date as date_cls
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("America/Fortaleza")
except Exception:
    LOCAL_TZ = None

PORT = int(os.environ.get("PORT", "8080"))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "bookings.json")

# Senha da dona (PIN) — SOMENTE via variavel de ambiente OWNER_PASSWORD
# (segredo no Render). Nunca coloque a senha neste arquivo, no GitHub,
# na pagina ou nos logs. Sem ela configurada, os endpoints da dona
# negam tudo (falhe fechado).
OWNER_PASSWORD = os.environ.get("OWNER_PASSWORD", "")

# Catalogo real da Deyli Nails (precos confirmados pela Ronaldy).
SERVICES = {
    "manicure pé e mão": 40.00,
    "pé ou mão": 25.00,
    "molde f1": 120.00,
    "alongamento": 80.00,
    "spa": 60.00,
}

# Cada servico dura 60 minutos (mesmo padrao da agenda dentro do app,
# onde a duracao por servico tambem e 60 min). A duracao de um
# agendamento com varios servicos e a soma: 2 servicos = 120 min.
DURATION_MINUTES_PER_SERVICE = 60

# Nomes de exibicao (as chaves de SERVICES sao minusculas).
DISPLAY_NAMES = {
    "manicure pé e mão": "Manicure pé e mão",
    "pé ou mão": "Pé ou mão",
    "molde f1": "Molde F1",
    "alongamento": "Alongamento",
    "spa": "SPA",
}

# Horarios: seg-sab, de hora em hora, 09:00-18:00 (inicio do atendimento).
SLOT_HOURS = list(range(9, 19))  # 09:00 ... 18:00
OPEN_WEEKDAYS = {0, 1, 2, 3, 4, 5}  # seg=0 ... sab=5; domingo fechado

ALLOWED_ORIGINS = ["*"]

ROOT_HTML = """<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Deyli Nails - Servidor de agendamentos online</title>
<style>body{margin:0;background:#f6efe6;color:#2b2118;font-family:Georgia,serif;display:flex;min-height:100vh;align-items:center;justify-content:center;padding:24px;box-sizing:border-box}.card{max-width:520px;text-align:center}h1{font-size:26px;margin:0 0 8px}.ok{display:inline-block;background:#1e7a4c;color:#fff;border-radius:999px;padding:6px 14px;font-size:14px;margin-bottom:16px;font-family:Arial,sans-serif}p{color:#6b5a48;line-height:1.6;font-size:16px}code{background:#efe4d2;border:1px solid #d8c6ac;border-radius:6px;padding:2px 8px;font-size:14px}a{color:#8a2f3c}</style>
</head><body><div class="card">
<span class="ok">&#9679; online</span>
<h1>DEYLI NAILS &mdash; Servidor de agendamentos</h1>
<p>Este servidor est&aacute; no ar e pronto para receber os agendamentos
da Deyli Nails.</p>
<p>Este endere&ccedil;o <strong>n&atilde;o &eacute; o site</strong> &mdash;
&eacute; s&oacute; o servidor da agenda.</p>
<p>Status: <code><a href="/health">/health</a></code></p>
</div></body></html>"""

DATA_LOCK = threading.Lock()


def _today():
    if LOCAL_TZ is not None:
        return datetime.now(LOCAL_TZ).date()
    return datetime.utcnow().date()


def _load():
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (ValueError, OSError):
        return []


def _save(bookings):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(bookings, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


def _parse_date(value):
    try:
        return date_cls.fromisoformat(str(value).strip())
    except ValueError:
        return None


def _valid_time(value):
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(value or "").strip())
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if minute != 0 or hour not in SLOT_HOURS:
        return None
    return "%02d:00" % hour


def _booking_window(b):
    """Janela ocupada por um agendamento: (hora_inicio, hora_fim).

    Agendamentos antigos (antes do multi-servico) nao tem
    duration_minutes: valem 60 min.
    """
    start = b.get("time", "09:00")
    try:
        start_hour = int(str(start).split(":")[0])
    except (ValueError, IndexError):
        start_hour = 9
    duration = b.get("duration_minutes")
    if not isinstance(duration, (int, float)) or duration <= 0:
        duration = DURATION_MINUTES_PER_SERVICE
    return start_hour, start_hour + duration / 60.0


def _slots_for(day, duration_minutes=DURATION_MINUTES_PER_SERVICE):
    """Lista de horarios com disponibilidade para um dia.

    Um horario so esta livre se o atendimento inteiro (duracao
    somada) couber ate o fechamento (18:00) e nao sobrepor a janela
    de nenhum agendamento ativo naquele dia.
    """
    with DATA_LOCK:
        bookings = _load()
    windows = [
        _booking_window(b)
        for b in bookings
        if b.get("date") == day.isoformat() and b.get("status") != "cancelado"
    ]
    today = _today()
    now_hhmm = None
    if day == today:
        now = datetime.now(LOCAL_TZ) if LOCAL_TZ is not None else datetime.utcnow()
        now_hhmm = "%02d:%02d" % (now.hour, now.minute)
    slots = []
    for hour in SLOT_HOURS:
        t = "%02d:00" % hour
        available = True
        if day.weekday() not in OPEN_WEEKDAYS:
            available = False
        elif day < today:
            available = False
        elif now_hhmm is not None and t <= now_hhmm:
            available = False
        elif hour + duration_minutes / 60.0 > SLOT_HOURS[-1] + 1:
            # O atendimento passaria do fechamento (18:00).
            available = False
        else:
            end = hour + duration_minutes / 60.0
            for w_start, w_end in windows:
                if hour < w_end and w_start < end:
                    available = False
                    break
        slots.append({"time": t, "available": available})
    return slots


def _parse_services(body, query=None):
    """Normaliza a lista de servicos do corpo (POST) ou da query (GET).

    Aceita {"services": ["a", "b"]} e o formato antigo
    {"service": "a"} / ?service=a. Retorna (lista_de_chaves, erro).
    """
    raw = None
    if body is not None:
        raw = body.get("services")
        if raw is None and body.get("service"):
            raw = [body.get("service")]
    if raw is None and query is not None:
        raw = query.get("services") or query.get("service")
        if isinstance(raw, list):
            raw = ",".join(raw)
        if isinstance(raw, str):
            raw = [s for s in raw.split(",")]
    if not isinstance(raw, list) or not raw:
        return None, "informe ao menos um servico"
    keys = []
    for item in raw:
        key = str(item or "").strip().lower()
        if key not in SERVICES:
            return None, "servico invalido: %s" % (item,)
        if key not in keys:
            keys.append(key)
    return keys, None


def _public_booking(b):
    services = b.get("services")
    if not services:
        services = [b.get("service")] if b.get("service") else []
    return {
        "id": b["id"],
        "services": services,
        "service": b["service"],
        "price": b["price"],
        "deposit": b["deposit"],
        "duration_minutes": b.get("duration_minutes",
                                   DURATION_MINUTES_PER_SERVICE),
        "date": b["date"],
        "time": b["time"],
        "client_name": b["client_name"],
        "client_phone": b["client_phone"],
        "status": b["status"],
        "created_at": b.get("created_at"),
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        # Nunca registrar corpos de requisicao; so metodo + caminho.
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _cors_headers(self):
        origin = self.headers.get("Origin", "")
        allowed = "*" if "*" in ALLOWED_ORIGINS else (
            origin if origin in ALLOWED_ORIGINS else ""
        )
        if allowed:
            self.send_header("Access-Control-Allow-Origin", allowed)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, X-Owner-Password")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")

    def _send_json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code, html):
        body = html.encode()
        self.send_response(code)
        self._cors_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            return json.loads(raw.decode() or "{}")
        except (ValueError, UnicodeDecodeError):
            return None

    def _owner_authorized(self):
        """True somente se o header X-Owner-Password conferir com a
        variavel de ambiente OWNER_PASSWORD. Falha fechado: sem a
        variavel configurada, ninguem entra. A senha nunca e
        registrada em log."""
        expected = OWNER_PASSWORD
        if not expected:
            return False
        provided = self.headers.get("X-Owner-Password", "") or ""
        return hmac.compare_digest(provided, expected)

    def _require_owner(self):
        """Nega o acesso quando a senha da dona nao confere.
        Retorna True se autorizado (e o chamador segue), False se
        ja respondeu 401."""
        if self._owner_authorized():
            return True
        self._send_json(401, {"error": "senha da dona necessaria"})
        return False

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        if path in ("/", ""):
            self._send_html(200, ROOT_HTML)
            return
        if path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        if path == "/api/slots":
            day = _parse_date((query.get("date") or [""])[0])
            if day is None:
                self._send_json(400, {"error": "informe date=AAAA-MM-DD"})
                return
            service_keys, err = _parse_services(None, query)
            if err is not None and (query.get("services") or query.get("service")):
                self._send_json(400, {"error": err})
                return
            duration = (len(service_keys) * DURATION_MINUTES_PER_SERVICE
                        if service_keys else DURATION_MINUTES_PER_SERVICE)
            self._send_json(200, {
                "date": day.isoformat(),
                "services": service_keys or [],
                "duration_minutes": duration,
                "open": day.weekday() in OPEN_WEEKDAYS and day >= _today(),
                "slots": _slots_for(day, duration),
            })
            return
        if path == "/api/bookings":
            if not self._require_owner():
                return
            wanted = (query.get("date") or [None])[0]
            with DATA_LOCK:
                bookings = _load()
            if wanted:
                if _parse_date(wanted) is None:
                    self._send_json(400, {"error": "date invalida, use AAAA-MM-DD"})
                    return
                bookings = [b for b in bookings if b.get("date") == wanted]
            bookings.sort(key=lambda b: (b.get("date", ""), b.get("time", "")))
            self._send_json(200, {
                "date": wanted,
                "bookings": [_public_booking(b) for b in bookings],
            })
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/bookings":
            body = self._read_json()
            if body is None:
                self._send_json(400, {"error": "JSON invalido"})
                return
            service_keys, err = _parse_services(body)
            if err is not None:
                self._send_json(400, {
                    "error": err,
                    "services": sorted(SERVICES),
                })
                return
            price = round(sum(SERVICES[k] for k in service_keys), 2)
            duration = len(service_keys) * DURATION_MINUTES_PER_SERVICE
            combined = " + ".join(DISPLAY_NAMES[k] for k in service_keys)
            day = _parse_date(body.get("date"))
            if day is None:
                self._send_json(400, {"error": "date invalida, use AAAA-MM-DD"})
                return
            if day.weekday() not in OPEN_WEEKDAYS:
                self._send_json(400, {"error": "domingo o estudio esta fechado"})
                return
            if day < _today():
                self._send_json(400, {"error": "nao e possivel agendar no passado"})
                return
            slot = _valid_time(body.get("time"))
            if slot is None:
                self._send_json(400, {
                    "error": "horario invalido; horarios de hora em hora, 09:00-18:00",
                })
                return
            if day == _today():
                now = datetime.now(LOCAL_TZ) if LOCAL_TZ is not None else datetime.utcnow()
                if slot <= "%02d:%02d" % (now.hour, now.minute):
                    self._send_json(400, {"error": "horario ja passou hoje"})
                    return
            slot_hour = int(slot.split(":")[0])
            if slot_hour + duration / 60.0 > SLOT_HOURS[-1] + 1:
                self._send_json(400, {
                    "error": "o atendimento nao cabe antes do fechamento (18:00)",
                })
                return
            name = str(body.get("client_name", "")).strip()
            if len(name) < 2:
                self._send_json(400, {"error": "informe o nome da cliente"})
                return
            phone = re.sub(r"\D", "", str(body.get("client_phone", "")))
            if len(phone) < 10 or len(phone) > 13:
                self._send_json(400, {
                    "error": "informe o WhatsApp da cliente com DDD",
                })
                return
            with DATA_LOCK:
                bookings = _load()
                new_end = slot_hour + duration / 60.0
                clash = any(
                    b.get("date") == day.isoformat()
                    and b.get("status") != "cancelado"
                    and slot_hour < _booking_window(b)[1]
                    and _booking_window(b)[0] < new_end
                    for b in bookings
                )
                if clash:
                    self._send_json(409, {"error": "horario ja ocupado"})
                    return
                booking = {
                    "id": uuid.uuid4().hex[:12],
                    "services": service_keys,
                    "service": combined,
                    "price": price,
                    "deposit": round(price * 0.5, 2),
                    "duration_minutes": duration,
                    "date": day.isoformat(),
                    "time": slot,
                    "client_name": name,
                    "client_phone": phone,
                    "status": "pendente",
                    "created_at": datetime.now(LOCAL_TZ).isoformat()
                    if LOCAL_TZ is not None else datetime.utcnow().isoformat(),
                }
                bookings.append(booking)
                _save(bookings)
            # Log so id + status. Nunca registrar telefone, Pix ou payload.
            sys.stderr.write("booking created id=%s status=pendente\n" % booking["id"])
            self._send_json(201, _public_booking(booking))
            return

        m = re.fullmatch(r"/api/bookings/([0-9a-f]+)/(confirm|complete|cancel)", path)
        if m:
            if not self._require_owner():
                return
            booking_id, action = m.group(1), m.group(2)
            new_status = {
                "confirm": "confirmado",
                "complete": "concluido",
                "cancel": "cancelado",
            }[action]
            with DATA_LOCK:
                bookings = _load()
                target = next((b for b in bookings if b.get("id") == booking_id), None)
                if target is None:
                    self._send_json(404, {"error": "agendamento nao encontrado"})
                    return
                target["status"] = new_status
                _save(bookings)
            sys.stderr.write("booking %s id=%s status=%s\n"
                             % (action, booking_id, new_status))
            self._send_json(200, _public_booking(target))
            return
        self._send_json(404, {"error": "not found"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        m = re.fullmatch(r"/api/bookings/([0-9a-f]+)", parsed.path)
        if not m:
            self._send_json(404, {"error": "not found"})
            return
        if not self._require_owner():
            return
        booking_id = m.group(1)
        with DATA_LOCK:
            bookings = _load()
            kept = [b for b in bookings if b.get("id") != booking_id]
            if len(kept) == len(bookings):
                self._send_json(404, {"error": "agendamento nao encontrado"})
                return
            _save(kept)
        sys.stderr.write("booking deleted id=%s\n" % booking_id)
        self._send_json(200, {"deleted": booking_id})


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print("Deyli Nails agenda server on port %d" % PORT, flush=True)
    server.serve_forever()
