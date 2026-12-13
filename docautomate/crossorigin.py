"""Front-door rule: a change that a page of another site causes in a signed-in browser is refused.

Every change in the program arrives as a post, and the staff forms carry no token. A browser marks each request
with where it came from (Sec-Fetch-Site, Origin, Referer). One check, registered before everything else, judges by
those marks every request whose method is not GET, HEAD or OPTIONS. It runs before the gateway relays a request
(Staff Management, /naem, Synchro), so on the gateway it sees the Host header the browser sent.

The steps, the first decision wins:
  A  Sec-Fetch-Site is same-origin                         accept
  B  Sec-Fetch-Site present and not "none"                 refuse (cross-site, same-site, empty, unknown, joined)
  C  Origin present                                        accept only when it names this address ("null" never)
  D  no Origin, Referer present                            accept only when it names this address
  E  neither                                               refuse when the request carries cookies, else accept
"none" alone is no statement: Safari and every iPhone browser from 16.4 to 17.x sent it on any navigation without
a Referer (WebKit bug 256472), so a neighbouring site could post with it.

The employer portal (/naem) sends no Referer on purpose (its posts carry Origin: null) and checks its own
per-session form token (lease_portal._gate). Where that check will run, steps A and B hold, an Origin that is not
"null" must name this address, and the portal decides the rest.
"""
from __future__ import annotations

import logging
from urllib.parse import urlsplit

from flask import jsonify, make_response, render_template, request, session

from . import portal

log = logging.getLogger("docautomate.crossorigin")

SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
# set by the gateway's relay (portal.proxy): the Host header the browser sent to the gateway
RELAY_HOST = "X-Docautomate-Host"
# the peer is this machine: the same test as portal.via_tunnel and portal.proxy
LOOPBACK = ("127.", "::1", "::ffff:127.")
TEXT = "Заявката не беше приета. Върнете се назад, презаредете страницата и опитайте отново от самата страница."
CAP = 200   # longest value written to the log line


def _browser_host(gateway: bool) -> str:
    """The address the browser used. Behind the gateway the relay connects from this machine and passes the
    browser's Host on; the gateway drops a copy sent by a browser, and from any other peer the header is ignored."""
    if not gateway and (request.remote_addr or "").startswith(LOOPBACK):
        relayed = request.headers.get(RELAY_HOST)
        if relayed is not None and relayed.strip():
            return relayed.strip().lower()
    return (request.headers.get("Host") or "").strip().lower()


def _match(value: str, host: str) -> bool:
    """value names this address: http or https, the whole netloc (port included) equal to host, no user part."""
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    netloc = parts.netloc
    return (parts.scheme in ("http", "https") and netloc != "" and "@" not in netloc and host != ""
            and netloc.lower() == host)


def _portal_judges(gateway: bool) -> bool:
    """The employer portal's own token check will run for this request: here, or after the gateway's relay
    (the same test as the /naem branch of portal._portal)."""
    if request.blueprint == "lease_portal":
        return True
    path = request.path
    return gateway and bool(portal.stafconsult_url()) and (
        path == portal.LEASE_PREFIX or path.startswith(portal.LEASE_PREFIX + "/"))


def judge(gateway: bool) -> str | None:
    """None when the request may go on, else the reason it is refused."""
    raw = request.headers.get("Sec-Fetch-Site")
    sfs = (raw or "").strip().lower()
    if sfs == "same-origin":                                       # A
        return None
    if raw is not None and sfs != "none":                          # B
        return "sec-fetch-site"
    host = _browser_host(gateway)
    origin = request.headers.get("Origin")
    if _portal_judges(gateway):
        if origin is not None and origin.strip() != "null" and not _match(origin, host):
            return "portal-origin"
        return None
    if origin is not None:                                         # C
        return None if _match(origin, host) else "origin"
    referer = request.headers.get("Referer")
    if referer is not None:                                        # D
        return None if _match(referer, host) else "referer"
    if (request.headers.get("Cookie") or "").strip():              # E
        return "no-marks-with-cookies"
    return None


def _cap(value: str | None) -> str | None:
    return value if value is None or len(value) <= CAP else value[:CAP] + "..."


def _host_of(value: str | None) -> str | None:
    """The host part of an Origin or Referer for the log; never its path or query."""
    if value is None:
        return None
    try:
        netloc = urlsplit(value).netloc
    except ValueError:
        return "<unparsable>"
    return _cap(netloc or value.strip().split("/", 1)[0])


def _user_id():
    try:
        return session.get("uid")
    except Exception:  # noqa: BLE001  (an unreadable session cookie: no user to name)
        return None


def _refuse(reason: str, gateway: bool):
    log.warning("refused %s: method=%s path=%r sec-fetch-site=%r origin-host=%r referer-host=%r compared-with=%r "
                "user-agent=%r uid=%r", reason, _cap(request.method), _cap(request.path),
                _cap(request.headers.get("Sec-Fetch-Site")), _host_of(request.headers.get("Origin")),
                _host_of(request.headers.get("Referer")), _cap(_browser_host(gateway)),
                _cap(request.headers.get("User-Agent")), _user_id())
    # built here and returned, never abort(403): the app's 403 handler shows the super-user page
    if "text/html" in (request.headers.get("Accept") or ""):
        return make_response(render_template("refused.html", text=TEXT), 403)
    resp = jsonify(ok=False, error=TEXT, errors={"": TEXT})
    resp.status_code = 403
    return resp


def register(app) -> None:
    """Must run before portal.register, so requests are judged before the gateway relays them. The role (gateway
    or not) is fixed here, the way portal.register decides it; the environment is never read per request."""
    gateway = portal.instance_key() == "docautomate"

    @app.before_request
    def _front_door():
        if request.method in SAFE:
            return None
        reason = judge(gateway)
        return None if reason is None else _refuse(reason, gateway)
