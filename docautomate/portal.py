"""One web address for two programs: Docautomate and Synchro (the office ERP: orders, contracts, accounting).

Opened from the internet (a web server on this machine for the PORTAL_HOSTS addresses, e.g. Caddy, or a Cloudflare
tunnel declared with DOCAUTOMATE_TRUST_CF=1), the start page asks where to go. The choice is kept in a cookie. In
Synchro mode every request is passed to the local Synchro server (SYNCHRO_URL, default http://127.0.0.1:4810), so one
public address serves both. /portal is always the chooser, from either program.
"""
from __future__ import annotations

import http.client
import os
import urllib.error
import urllib.parse
import urllib.request

from flask import Response, current_app, make_response, redirect, render_template, request

COOKIE = "portal"
# headers that belong to one connection and are never passed on
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding",
       "upgrade", "host", "content-length", "accept-encoding"}


# What each side may see of the other on the shared address
SYNCHRO_COOKIES = {"erp_sid", "portal"}  # sent to Synchro; Docautomate's own session cookie never is
SYNCHRO_SETS = {"erp_sid"}  # the only cookie Synchro may set here
# a3: the employer portal of the Staff Management instance (lease_portal.py): its path prefix and its cookie
LEASE_PREFIX = "/naem"
LEASE_COOKIE = "naem_sid"
# Candidate self-intake form on the Staff Management instance (lease_intake.py): public token link, no cookies
INTAKE_PREFIX = "/intake"
# never taken from the browser: the proxy sets the trusted ones itself
UNTRUSTED = {"authorization", "forwarded", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host", "x-real-ip",
             "cf-connecting-ip", "cf-ray", "cf-ipcountry", "cdn-loop", "true-client-ip", "cookie", "x-docautomate-host"}
# files Synchro may show in the browser; anything else (HTML, SVG, XML...) is downloaded, so an uploaded
# file cannot run script on the address Docautomate shares
INLINE_OK = ("application/json", "application/pdf", "text/plain", "text/csv", "image/png", "image/jpeg", "image/gif",
             "image/webp")


def _cookie_name(set_cookie: str) -> str:
    return set_cookie.split("=", 1)[0].strip()


def _host_only(set_cookie: str) -> str:
    """An upstream cookie as this address may set it: without a Domain attribute, so it stays with this host and
    can never be widened to a parent domain shared with other sites."""
    first, *attrs = set_cookie.split(";")
    return ";".join([first] + [a for a in attrs if a.split("=", 1)[0].strip().lower() != "domain"])


def _drop(values: list[str]) -> set[str]:
    """The fixed hop-by-hop headers plus any header the Connection header names (RFC 9110, 7.6.1)."""
    return HOP | {t.strip().lower() for v in values for t in v.split(",") if t.strip()}


def synchro_url() -> str:
    return os.environ.get("SYNCHRO_URL", "http://127.0.0.1:4810").rstrip("/")


def stafconsult_url() -> str:
    """Optional second, completely separate Docautomate instance (e.g. http://127.0.0.1:5001)."""
    return os.environ.get("STAFCONSULT_URL", "").strip().rstrip("/")


def stafconsult_cookie() -> str:
    return os.environ.get("STAFCONSULT_SESSION_COOKIE", "stafconsult_session").strip() or "stafconsult_session"


def instance_key() -> str:
    return os.environ.get("DOCAUTOMATE_PORTAL_KEY", "docautomate").strip() or "docautomate"


LOOPBACK = ("127.", "::1", "::ffff:127.")
# a3: the "this browser signed in here before" cookie (auth._known_browser) is named after the session cookie
KNOWN_SUFFIX = "_known"


def host_name(value: str | None) -> str:
    """A Host value reduced to the bare name it addresses: lowercase, no port, no trailing dot ("A.example.:443" and
    "a.example" are one address). The one rule for every Host comparison here."""
    h = (value or "").strip().lower()
    if h.startswith("["):  # IPv6 literal: [::1]:5000
        h = h[1:].split("]", 1)[0]
    else:
        h = h.split(":", 1)[0]
    return h.rstrip(".")


def portal_hosts() -> set[str]:
    """Public addresses served by a web server on this machine (e.g. Caddy): PORTAL_HOSTS=a.example,b.example"""
    return {host_name(h) for h in os.environ.get("PORTAL_HOSTS", "").split(",") if host_name(h)}


def _from_this_machine() -> bool:
    return (request.remote_addr or "").startswith(LOOPBACK)


def _on_portal_host() -> bool:
    return host_name(request.host) in portal_hosts()


def _cloudflare_marks_trusted() -> bool:
    """Cf-Connecting-Ip / Cf-Ray are believed only from a peer on this machine that sets them itself and drops a
    browser's copy: the gateway of the Docautomate instance in front (proxy() below; this instance is then not the
    gateway), or a Cloudflare tunnel the operator declares with DOCAUTOMATE_TRUST_CF=1. Never just because the peer
    is on this machine: a web server there (Caddy) passes a browser's headers on unchanged."""
    if not _from_this_machine():
        return False
    return instance_key() != "docautomate" or os.environ.get("DOCAUTOMATE_TRUST_CF", "").strip() == "1"


def via_tunnel() -> bool:
    """Opened from the internet: through a web server on this machine for one of the public addresses in
    PORTAL_HOSTS, or with the Cloudflare marks where they are trusted (_cloudflare_marks_trusted: the gateway in
    front, or a declared Cloudflare tunnel). A browser on the network cannot fake either."""
    if not _from_this_machine():
        return False
    if _on_portal_host():
        return True
    return _cloudflare_marks_trusted() and bool(request.headers.get("Cf-Connecting-Ip") or request.headers.get("Cf-Ray"))


def https_visitor() -> bool:
    """The browser reached this address over https, so a cookie set now may be Secure (a browser drops a Secure
    cookie set over plain http). Direct https, or a trusted relay on this machine (via_tunnel: the web server for a
    PORTAL_HOSTS address, the gateway in front, a declared Cloudflare tunnel) that did not say X-Forwarded-Proto:
    http. The gateway relays an office browser on plain http with Cf-Connecting-Ip (so via_tunnel is True behind
    it) and X-Forwarded-Proto: http; that browser must get a cookie without Secure. A browser's own
    X-Forwarded-Proto is never believed: the peer must be a trusted relay first."""
    if request.is_secure:
        return True
    if not via_tunnel():
        return False
    proto = (request.headers.get("X-Forwarded-Proto") or "").split(",")[-1].strip().lower()
    return proto != "http"


_cf_warned = False


def _warn_untrusted_cloudflare() -> None:
    """One WARNING per process when the gateway gets a request from this machine carrying Cf-Ray while
    DOCAUTOMATE_TRUST_CF is unset (and not for a PORTAL_HOSTS address): most likely a Cloudflare tunnel nobody
    declared. Then every internet visitor counts as 127.0.0.1 (one shared sign-in limit, no Secure cookies, the
    instance behind sees local requests). Only a warning: the marks stay untrusted until the operator says so."""
    global _cf_warned
    if _cf_warned or not request.headers.get("Cf-Ray") or not _from_this_machine() or _on_portal_host():
        return
    if os.environ.get("DOCAUTOMATE_TRUST_CF", "").strip() == "1":
        return
    _cf_warned = True
    current_app.logger.warning("portal: a request from this machine carries Cf-Ray but DOCAUTOMATE_TRUST_CF is not"
                               " set; if a Cloudflare tunnel (cloudflared) serves this gateway, set"
                               " DOCAUTOMATE_TRUST_CF=1, else every internet visitor counts as 127.0.0.1")


def visitor_ip() -> str:
    """The visitor's address, as far as it can be trusted.
    - Through the web server on this machine (a PORTAL_HOSTS address, e.g. Caddy): the right-most X-Forwarded-For
      entry, the one that server adds itself. A Cf-Connecting-Ip there came from the browser and is ignored.
    - From the gateway of the Docautomate instance in front (proxy() below), or through a declared Cloudflare tunnel
      (DOCAUTOMATE_TRUST_CF=1): Cf-Connecting-Ip, which they set and a browser cannot (proxy() drops its copy).
    - Anything else: the address of the connection itself."""
    remote = request.remote_addr or ""
    if not _from_this_machine():
        return remote
    if _on_portal_host():
        hops = [h.strip() for v in request.headers.getlist("X-Forwarded-For") for h in v.split(",") if h.strip()]
        return hops[-1] if hops else remote
    if _cloudflare_marks_trusted():
        return (request.headers.get("Cf-Connecting-Ip") or "").strip() or remote
    return remote


def synchro_alive(timeout: float = 0.8) -> bool:
    try:
        with urllib.request.urlopen(synchro_url() + "/api/auth/state", timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001  (any failure means: not reachable now)
        return False


def stafconsult_alive(timeout: float = 0.8) -> bool:
    base = stafconsult_url()
    if not base:
        return False
    try:
        with _opener.open(base + "/login", timeout=timeout) as r:
            return r.status in (200, 302)
    except urllib.error.HTTPError as e:
        return e.code in (200, 302)
    except Exception:  # noqa: BLE001
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # the browser follows redirects itself
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def proxy(
    upstream_base: str | None = None,
    *,
    req_cookies: set[str] | None = None,
    set_cookies: set[str] | None = None,
    app_label: str = "Synchro",
    safe_api_attachments: bool = True,
) -> Response:
    base = (upstream_base or synchro_url()).rstrip("/")
    allow_req = SYNCHRO_COOKIES if req_cookies is None else req_cookies
    allow_set = SYNCHRO_SETS if set_cookies is None else set_cookies
    # Werkzeug gives the decoded path; quote it back so Cyrillic and %23 reach the upstream intact
    target = urllib.parse.quote(request.path, safe="/:@!$&'()*+,;=~")
    if request.query_string:
        target += "?" + request.query_string.decode("latin-1")
    drop = _drop(request.headers.getlist("Connection")) | UNTRUSTED
    headers = {k: v for k, v in request.headers.items() if k.lower() not in drop}
    jar = "; ".join(f"{k}={v}" for k, v in request.cookies.items() if k in allow_req)
    if jar:
        headers["Cookie"] = jar
    # the address the browser used, for the front-door rule of the instance behind (crossorigin.py); the copy a
    # browser sent was dropped above (UNTRUSTED). Left out when empty: a None header value makes http.client raise.
    browser_host = (request.headers.get("Host") or "").strip()
    if browser_host:
        headers["X-Docautomate-Host"] = browser_host
    local = _from_this_machine()
    if via_tunnel():  # upstream needs the visitor's address (login limits) and that it is public (no first setup)
        headers["Cf-Connecting-Ip"] = visitor_ip()
        headers["Cf-Ray"] = request.headers.get("Cf-Ray") or "docautomate"
    elif not local:  # another computer on the network counts as public too
        headers["Cf-Connecting-Ip"] = request.remote_addr or "unknown"
    # the scheme the browser really used, as worked out here (https_visitor: a trusted relay's X-Forwarded-Proto,
    # never a browser's); the instance behind sets Secure cookies by it, and a browser on http drops those
    headers["X-Forwarded-Proto"] = "https" if https_visitor() else "http"
    body = request.get_data() if request.method not in ("GET", "HEAD") else None
    req = urllib.request.Request(base + target, data=body, headers=headers, method=request.method)
    upstream = None
    stream_body = False
    try:
        try:
            upstream = _opener.open(req, timeout=60)
        except urllib.error.HTTPError as e:  # 4xx/5xx and redirects are answers too
            upstream = e
        resp_status = upstream.status if hasattr(upstream, "status") else upstream.code
        up_ctype = (upstream.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        up_len_hdr = upstream.headers.get("Content-Length") or ""
        up_len = int(up_len_hdr) if up_len_hdr.isdigit() else 0
        stream_body = (
            request.method != "HEAD"
            and (
                resp_status == 206
                or up_ctype.startswith(("video/", "audio/"))
                or up_len > 2 * 1024 * 1024
            )
        )
        if not stream_body:
            data = upstream.read()
    except (urllib.error.URLError, http.client.HTTPException, OSError):  # incl. a cut-off body or a read timeout
        # 503, not 502: Cloudflare replaces an origin's 502 with its own "Bad gateway / Host Error" page,
        # so the visitor would never see this page or its way back to Docautomate.
        resp = make_response(render_template("portal_down.html", url=base, app_label=app_label), 503)
        resp.headers["Retry-After"] = "60"
        return resp
    finally:
        if not stream_body and upstream is not None:
            upstream.close()

    if stream_body:
        def _stream(up):
            try:
                while True:
                    chunk = up.read(65536)
                    if not chunk:
                        break
                    yield chunk
            finally:
                up.close()

        resp = Response(_stream(upstream), status=resp_status, direct_passthrough=True)
    else:
        resp = Response(data, status=resp_status)
    drop = _drop(upstream.headers.get_all("Connection") or [])
    for k, v in upstream.headers.items():
        if k.lower() not in drop and k.lower() != "set-cookie":
            if k.lower() == "location" and v.startswith(base):
                v = v[len(base):] or "/"
            resp.headers[k] = v
    for c in upstream.headers.get_all("Set-Cookie") or []:
        if _cookie_name(c) in allow_set:
            resp.headers.add("Set-Cookie", _host_only(c))
    ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if safe_api_attachments and request.path.startswith("/api/") and ctype and ctype not in INLINE_OK:
        disp = resp.headers.get("Content-Disposition", "")
        resp.headers["Content-Disposition"] = "attachment" + (disp[disp.index(";"):] if ";" in disp else "")
        resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


def register(app) -> None:
    """Must run before auth.register: proxied requests never reach this instance's login."""
    if instance_key() != "docautomate":
        return

    @app.before_request
    def _portal():
        _warn_untrusted_cloudflare()
        path = request.path
        sc_url = stafconsult_url()
        if sc_url and (path == LEASE_PREFIX or path.startswith(LEASE_PREFIX + "/")):
            # a3: an employer's personal link (leasing portal of the Staff Management instance), whatever the
            # chooser cookie says. Only the portal's own cookie goes there and only it may come back.
            return proxy(sc_url, req_cookies={LEASE_COOKIE}, set_cookies={LEASE_COOKIE},
                         app_label="Портал за работодатели", safe_api_attachments=False)
        if sc_url and (path == INTAKE_PREFIX or path.startswith(INTAKE_PREFIX + "/")):
            return proxy(sc_url, req_cookies=set(), set_cookies=set(),
                         app_label="Анкета за кандидат", safe_api_attachments=False)
        if path == "/portal":
            return render_template(
                "portal.html",
                synchro_ok=synchro_alive(),
                stafconsult_enabled=bool(sc_url),
                stafconsult_ok=stafconsult_alive() if sc_url else False,
                current=request.cookies.get(COOKIE),
            )
        if path.startswith("/portal/go/"):
            target = path.rsplit("/", 1)[-1]
            if target == "staffmanagement":
                target = "stafconsult"
            allowed = {"docautomate", "synchro"} | ({"stafconsult"} if sc_url else set())
            # the switch changes state, so only a post does it (judged by crossorigin.py); a plain link or a
            # bookmark lands on the chooser
            if target not in allowed or request.method != "POST":
                return redirect("/portal")
            resp = redirect("/")
            # readable by Synchro's page, so it can show the way back; not a secret
            resp.set_cookie(COOKIE, target, max_age=180 * 86400, samesite="Lax", secure=https_visitor())
            return resp
        mode = request.cookies.get(COOKIE)
        # /static/ is Docautomate's own (the chooser's styles); Synchro serves its files from /assets/
        if mode == "synchro" and not path.startswith("/static/"):
            return proxy()
        if mode == "stafconsult" and sc_url and not path.startswith("/static/"):
            sc_cookie = stafconsult_cookie()
            sc_known = sc_cookie + KNOWN_SUFFIX  # its "signed in here before" mark (auth._known_browser)
            return proxy(
                sc_url,
                req_cookies={sc_cookie, sc_known, COOKIE},
                set_cookies={sc_cookie, sc_known},
                app_label="Docautomate – Стаф Мениджмънт",
                safe_api_attachments=False,
            )
        if mode is None and path == "/" and request.method == "GET" and via_tunnel():
            return redirect("/portal")
        return None
