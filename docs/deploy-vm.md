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
	reverse_proxy 127.0.0.1:5000 {
		header_up -Cf-Connecting-Ip
		header_up -Cf-Ray
	}
}
```

**Visitor address (sign-in limits).** Behind Caddy the program takes the visitor's address from the right-most
`X-Forwarded-For` entry, for a host listed in `PORTAL_HOSTS` (compared without port, trailing dot or case). A
`Cf-Connecting-Ip`/`Cf-Ray` sent by a browser is never believed on the gateway: only Стаф Мениджмънт believes them,
from the gateway's relay on this machine. Only if a Cloudflare tunnel (cloudflared) is put in front of the gateway,
set `Environment=DOCAUTOMATE_TRUST_CF=1` in `docautomate.service` (and then do not expose port 5000 to anything
else). The two `header_up -…` lines above are defence in depth: Caddy drops the browser's copies before they reach
the program (`sudo systemctl reload caddy` after the edit).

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
sudo systemctl status docautomate docautomate-stafconsult
sudo journalctl -u docautomate -n 50
sudo journalctl -u docautomate-stafconsult -n 50
sudo systemctl restart docautomate
sudo systemctl restart docautomate-stafconsult
```

Docautomate is two services: `docautomate` (Staff Consulting and the gateway) and `docautomate-stafconsult`
(Стаф Мениджмънт, leasing and the employer portal `/naem/`). They run the same code folder, so they are always
checked and restarted together. `docautomate-synchro` is looked at only when Synchro itself is the subject, and
`synchro.service` (the other, older Synchro) is never touched from here.

## Updating the code

The steps the recorded deploys follow (CHANGELOG, 11.12 and 13.12.2026), on the VM as user `docautomate` in
`/opt/docautomate/app` (`<tag>` = a short name of the change plus the time, e.g. `hint-20261213-232247`):

1. **Compare first.** Check that the server's copies of the files to be replaced are the ones the change was made
   from (`sha256sum` on the VM against the same files of the base commit on the PC). A difference means someone
   changed the server: stop and ask.
2. **Back up** into `data/code-backups/`: the files to be replaced (`code-before-<tag>.tgz`) and both databases
   (`docautomate-before-<tag>.db`, `stafconsult-before-<tag>.db`); each database copy must pass
   `PRAGMA integrity_check` (answer `ok`). The CHANGELOG records the names and the check, not the copy command;
   SQLite's online backup (`.backup` of the `sqlite3` tool, or `Connection.backup` in Python) is safe while the
   services run, a plain file copy of a database in use is not. Whether the `sqlite3` tool is installed on the VM
   is not verified here.
3. **Copy** only the changed files (never `data/`, `data-stafconsult/`, `.env`, `.venv`, `node_modules`) and check
   that their fingerprints (`sha256sum`) on the VM equal the ones on the PC.
4. **Packages** only when `requirements.txt` changed: `.venv/bin/pip install -r requirements.txt`. The lock
   `requirements-lock.txt` records the versions the tests passed with on the development PC (Windows); the server's
   own versions have not been compared with it yet (`.venv/bin/pip freeze`), so it is not used on the server until
   that comparison is done and the operator agrees.
5. **Restart both Docautomate services**, the gateway first, then Стаф Мениджмънт:

   ```
   sudo systemctl restart docautomate
   sudo systemctl restart docautomate-stafconsult
   ```

   Restart `docautomate-synchro` only when `synchro/` itself changed (after `npm ci --omit=dev` in `synchro/` when
   its packages changed). Never `synchro.service`.
6. **Check**: `systemctl is-active docautomate docautomate-stafconsult`; `curl -s -o /dev/null -w '%{http_code}'
   http://127.0.0.1:5000/login` and the same for port 5001 give `200`; `journalctl -u docautomate -u
   docautomate-stafconsult --since "5 min ago"` shows no error or traceback.

**Rollback**: unpack the code copy over the folder
(`tar xzf data/code-backups/code-before-<tag>.tgz`) and restart the two services as in step 5. The database copies
are put back only when the change also changed data, and only with the operator's agreement (they hide everything
the office typed since the copy).

The gateway goes first because since the front-door rule (below) it tells Стаф Мениджмънт which address the
browser used; a new Стаф Мениджмънт behind an old gateway would refuse posts from browsers that send no
`Sec-Fetch-Site` until the gateway is restarted too.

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
