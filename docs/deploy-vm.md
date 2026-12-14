# Docautomate on the server (tenderops VM)

Since 2026-11-29 the working copy of Docautomate runs on the VM, at **https://staffconsult.tenderops.io**.
The office PC copy is stopped; the database, attachments, generated documents and `.env` were moved.

## What runs

| Service | What | Listens on |
|---|---|---|
| `docautomate.service` | Docautomate – Staff Consulting (Flask + waitress) & portal gateway, folder `/opt/docautomate/app`, data `app/data`, user `docautomate` | 127.0.0.1:5000 |
| `docautomate-stafconsult.service` | **Docautomate – Стаф Мениджмънт** (separate unrelated DB `app/data-stafconsult`, Airtable disabled, isolated session cookie), proxied via `/portal` | 127.0.0.1:5001 |
| `docautomate-synchro.service` | **Docautomate's own Synchro** (`app/synchro`, "docautomate-erp"), data `app/data/erp`, reads `app/data/docautomate.db` | 127.0.0.1:4810 |
| `synchro.service` | the other, older Synchro (synchro.tenderops.io, user `devops`) – separate, not touched | 0.0.0.0:4800 |
| `caddy` | HTTPS (Let's Encrypt) for all tenderops.io sites | :80, :443 |

DNS: `staffconsult.tenderops.io` A → the VM, Cloudflare "DNS only" (grey cloud): Caddy holds the certificate,
like the other tenderops.io sites.

## Address and portal

`staffconsult.tenderops.io` opens the "Къде отивате?" page (Docautomate or Synchro). The portal knows the request
came from the internet because Caddy runs on the same machine and the host name is listed in `PORTAL_HOSTS`
(environment of `docautomate.service`). `SYNCHRO_URL=http://127.0.0.1:4810` points the portal at Docautomate's
own Synchro.

Caddy site (in `/etc/caddy/Caddyfile`; backups `Caddyfile.bak_*`):

```
staffconsult.tenderops.io {
	request_body {
		max_size 60MB
	}
	reverse_proxy 127.0.0.1:5000
}
```

## Units

`/etc/systemd/system/docautomate.service`:

```
[Service]
User=docautomate
WorkingDirectory=/opt/docautomate/app
Environment=HOME=/opt/docautomate
Environment=PORTAL_HOSTS=staffconsult.tenderops.io
Environment=SYNCHRO_URL=http://127.0.0.1:4810
Environment=STAFCONSULT_URL=http://127.0.0.1:5001
Environment=TZ=Europe/Sofia
ExecStart=/opt/docautomate/app/.venv/bin/python -m docautomate --no-browser --host 127.0.0.1 --port 5000
Restart=on-failure
```

`/etc/systemd/system/docautomate-stafconsult.service`:

```
[Service]
User=docautomate
WorkingDirectory=/opt/docautomate/app
Environment=HOME=/opt/docautomate
Environment=DOCAUTOMATE_DATA=/opt/docautomate/app/data-stafconsult
Environment=DOCAUTOMATE_SESSION_COOKIE=stafconsult_session
Environment=DOCAUTOMATE_PORTAL_KEY=stafconsult
Environment="DOCAUTOMATE_APP_NAME=Docautomate – Стаф Мениджмънт"
Environment="DOCAUTOMATE_APP_SUBTITLE=Отделна база (Стаф Мениджмънт)"
Environment=DOCAUTOMATE_APP_MARK=СМ
Environment=DOCAUTOMATE_NO_AIRTABLE=1
Environment=DOCAUTOMATE_NO_MAILER=1
Environment=TZ=Europe/Sofia
ExecStart=/opt/docautomate/app/.venv/bin/python -m docautomate --no-browser --host 127.0.0.1 --port 5001
Restart=on-failure
```

`TZ=Europe/Sofia`: the server clock is UTC, but the program counts days, delays, „today“ and the e-mail send
hour in Bulgarian time, and SQLite's `localtime` stamps (history, status history) follow `TZ` too. A command run
by hand (`python -m docautomate.set_workplace`, `sm_import`, `sm_seed` …) gets the same zone: importing the
package sets `TZ=Europe/Sofia` when it is unset (`docautomate/__init__.py`); a `TZ` that is set wins.

The program's logo (sidebar, browser tab, its card at `/portal`) is the file `docautomate/static/brand/<DOCAUTOMATE_PORTAL_KEY>.svg` when it exists: `stafconsult.svg` for Стаф
Мениджмънт. Without such a file the program shows the letters in `DOCAUTOMATE_APP_MARK` (Docautomate: „D“). A new
logo is one file; no setting changes.

`/etc/systemd/system/docautomate-synchro.service`:

```
[Service]
User=docautomate
WorkingDirectory=/opt/docautomate/app/synchro
Environment=NODE_ENV=production ERP_HOST=127.0.0.1 ERP_PORT=4810
Environment=ERP_DATA=/opt/docautomate/app/data/erp
Environment=DOCAUTOMATE_DB=/opt/docautomate/app/data/docautomate.db
ExecStart=/usr/bin/node server/index.js
Restart=on-failure
```

PDF: LibreOffice (headless, `libreoffice-writer-nogui`) with `fonts-liberation` (metric-compatible with Times New
Roman and Arial). Passport OCR: `requirements-ocr.txt` is installed.

## Everyday commands (on the VM)

```
sudo systemctl status docautomate docautomate-synchro
sudo journalctl -u docautomate -n 50
sudo systemctl restart docautomate
```

## Updating the code

Pack the changed code on a development PC (never `data/`, `.env`, `.venv`, `node_modules`), copy it to the VM,
unpack it over `/opt/docautomate/app` as user `docautomate`, run `.venv/bin/pip install -r requirements.txt`
(and `npm ci --omit=dev` in `synchro/` when its packages changed), then restart both Docautomate services
together, the gateway first, then Стаф Мениджмънт (and Synchro):

```
sudo systemctl restart docautomate
sudo systemctl restart docautomate-stafconsult docautomate-synchro
```

Back up `data/` and `data-stafconsult/` first. The gateway goes first because since the front-door rule (below) it
tells Стаф Мениджмънт which address the browser used; a new Стаф Мениджмънт behind an old gateway would refuse
posts from browsers that send no `Sec-Fetch-Site` until the gateway is restarted too.

## Front-door rule (forged requests)

Every request that is not `GET`, `HEAD` or `OPTIONS` is judged by the marks the browser adds (`Sec-Fetch-Site`,
`Origin`, `Referer`) before any page sees it (`docautomate/crossorigin.py`); a post caused by another site's page
gets status 403. It needs, on the server:

- **Caddy passes the `Host` header unchanged** (its `reverse_proxy` does by default). The rule compares the
  address in `Origin`/`Referer` with `Host`. A front server that rewrites `Host` makes every post from a browser
  that sends no `Sec-Fetch-Site` look foreign.
- **Стаф Мениджмънт runs on the same machine as the gateway.** The gateway's relay sends the browser's address in
  `X-Docautomate-Host`; Стаф Мениджмънт believes that header only from a loopback peer (127.x, ::1).
- **waitress serves both programs** (`requirements.txt`). The guarantees about headers a browser cannot smuggle
  in hold for waitress; the fallback to Flask's own server in `__main__.py` does not filter headers.

Each refusal writes one WARNING line through the logger `docautomate.crossorigin` (reason, method, path, the
marks' host parts, the compared host, the browser name, the user id; never cookies or the form). It goes to the
service's standard error, so `sudo journalctl -u docautomate | grep refused` (or `-u docautomate-stafconsult`)
shows them (not measured on the server).

Live check after a deploy: sign in to Стаф Мениджмънт and look at the `Set-Cookie` of the sign-in answer (browser
developer tools, Network): `stafconsult_session=…; …; SameSite=Lax`.

## Airtable

The Airtable sync runs on the VM now (token in `.env`) and **only reads** – writing is locked in the code
(`airtable_sync.AIRTABLE_WRITES_ALLOWED = False`).
