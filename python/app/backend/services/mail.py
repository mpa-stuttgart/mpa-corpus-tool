"""Mail to the people who look after accounts (2026-11-15).

There is no default group (2026-11-13): an account that appears on its own —
a directory person at their first sign-in, a local person who registered —
belongs to no group, reads nowhere and sees only a page saying so, until a
group's admin adds them. Nobody is told that somebody is waiting. This module
tells them: one mail to the configured addresses, naming the new accounts and
where to add them.

Everything about the mail is configuration (`MPA_MAIL_*`): the relay, how the
connection is protected, the sender, the recipients, which ways in count,
how long to collect before sending, and the language. The tool keeps no
mailbox and reads no mail; it only hands a message to a relay in the house.

Rules that are not configuration:

* Sending never happens on the request: a sign-in puts the account on a list
  and returns; a worker thread sends. A relay that hangs or refuses costs a
  log line, never a sign-in.
* A relay login never travels in the clear: `none` (no TLS) is accepted only
  without a login, and is meant for a relay on port 25 inside the house.
* The mail names an account (login, display name, the way in, when) and
  nothing else: no project, no file, nothing from the holdings.
* Only an account that is in no group after its first sign-in is announced.
  One whose directory group is already a member somewhere needs nobody, and
  a global admin can add themselves.
"""
from __future__ import annotations

import logging
import os
import smtplib
import ssl
import threading
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from typing import Callable

from backend.i18n import t

_log = logging.getLogger("backend.mail")


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip() == "1"


def _text(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _list(name: str, default: str = "") -> list[str]:
    return [v.strip() for v in _text(name, default).split(",") if v.strip()]


# --- Configuration -------------------------------------------------------------

#: The relay: host and port.
HOST = _text("MPA_MAIL_HOST")
PORT = int(_text("MPA_MAIL_PORT", "587") or "587")
#: How the connection is protected: `starttls` (upgrade, port 587 or 25),
#: `tls` (TLS from the first byte, port 465) or `none` (a relay in the house
#: that speaks neither; refused together with a login).
SECURITY = _text("MPA_MAIL_SECURITY", "starttls").lower()
#: A login at the relay; empty = the relay takes mail without one.
USER = _text("MPA_MAIL_USER")
PASSWORD = os.environ.get("MPA_MAIL_PASSWORD", "")
#: The CA certificate (PEM file) the relay's certificate is checked against;
#: empty = the system's CAs.
CA_FILE = _text("MPA_MAIL_CA_FILE")
#: Check the relay's certificate. Off only for a test relay.
TLS_VERIFY = _flag("MPA_MAIL_TLS_VERIFY", "1")
#: Connect and answer timeout, seconds.
TIMEOUT_S = float(_text("MPA_MAIL_TIMEOUT_S", "10") or "10")
#: The sender: an address the relay accepts, and the name shown with it.
FROM = _text("MPA_MAIL_FROM")
FROM_NAME = _text("MPA_MAIL_FROM_NAME", "MPA-Corpus")
#: The language of every mail ("de" or "en-US").
LANG = _text("MPA_MAIL_LANG", "de")
#: The address the browser opens, base path included
#: ("https://host.example.loc/mpa"); the mail links to the page where groups
#: get their members. Empty = the mail names the page instead of linking it.
PUBLIC_URL = _text("MPA_PUBLIC_URL").rstrip("/")

#: Announce new accounts that belong to no group.
NEW_ACCOUNTS = _flag("MPA_MAIL_NEW_ACCOUNTS", "0")
#: Who is told (comma-separated addresses).
NEW_ACCOUNTS_TO = _list("MPA_MAIL_NEW_ACCOUNTS_TO")
#: Which ways in count: `directory` (a directory person's first sign-in) and
#: `register` (self-registration of a local account). An account the global
#: admin creates never counts: its maker already knows.
DIRECTORY, REGISTER = "directory", "register"
NEW_ACCOUNTS_ON = {w.lower() for w in _list("MPA_MAIL_NEW_ACCOUNTS_ON",
                                            f"{DIRECTORY},{REGISTER}")}
#: How long to collect after the first new account before the mail goes:
#: on the day a directory is switched on, eighty people sign in within an
#: hour, and eighty mails help nobody. 0 = right away.
DIGEST_S = float(_text("MPA_MAIL_NEW_ACCOUNTS_DIGEST_S", "60") or "0")

#: After a failed delivery: wait this long, and give up on an account after
#: this many attempts (its login goes to the log).
RETRY_S = 300.0
MAX_ATTEMPTS = 5

_SECURITIES = ("starttls", "tls", "none")


def problems() -> list[str]:
    """What keeps the announcement of new accounts from working, in words for
    the log; empty = it works, or it is switched off."""
    if not NEW_ACCOUNTS:
        return []
    found = []
    if not HOST:
        found.append("MPA_MAIL_HOST is empty")
    if not FROM:
        found.append("MPA_MAIL_FROM is empty")
    if not NEW_ACCOUNTS_TO:
        found.append("MPA_MAIL_NEW_ACCOUNTS_TO names nobody")
    if SECURITY not in _SECURITIES:
        found.append(f"MPA_MAIL_SECURITY {SECURITY!r} is none of {', '.join(_SECURITIES)}")
    elif SECURITY == "none" and USER:
        found.append("MPA_MAIL_SECURITY=none with a login would send the"
                     " password in the clear")
    unknown = NEW_ACCOUNTS_ON - {DIRECTORY, REGISTER}
    if not NEW_ACCOUNTS_ON:
        found.append("MPA_MAIL_NEW_ACCOUNTS_ON names no way in")
    elif unknown:
        found.append(f"MPA_MAIL_NEW_ACCOUNTS_ON names unknown ways in: {sorted(unknown)}")
    return found


def configured() -> bool:
    return NEW_ACCOUNTS and not problems()


def report_configuration() -> None:
    """One line at the start: whether new accounts are announced, and if not
    although asked to, why."""
    if not NEW_ACCOUNTS:
        return
    found = problems()
    if found:
        _log.warning("new accounts are NOT announced by mail: %s", "; ".join(found))
    else:
        _log.info("new accounts in no group are announced to %d address(es) via"
                  " %s:%d (%s), collected for %ss", len(NEW_ACCOUNTS_TO), HOST,
                  PORT, SECURITY, DIGEST_S)


# --- The message -----------------------------------------------------------------

@dataclass(frozen=True)
class NewAccount:
    login: str
    display_name: str
    way: str            # DIRECTORY | REGISTER
    at: float           # epoch seconds
    attempts: int = field(default=0, compare=False)


def _when(at: float, lang: str) -> str:
    stamp = time.gmtime(at)
    if lang == "de":
        return time.strftime("%d.%m.%Y, %H:%M UTC", stamp)
    return time.strftime("%Y-%m-%d %H:%M UTC", stamp)


def _named(account: NewAccount) -> str:
    if account.display_name and account.display_name != account.login:
        return f"{account.display_name} ({account.login})"
    return account.login


def compose(accounts: list[NewAccount], lang: str | None = None) -> EmailMessage:
    """The mail announcing `accounts` (at least one)."""
    lang = lang or LANG
    if len(accounts) == 1:
        subject = t("mail.new_accounts.subject_one", lang, name=_named(accounts[0]))
        intro = t("mail.new_accounts.intro_one", lang)
    else:
        subject = t("mail.new_accounts.subject_many", lang, n=len(accounts))
        intro = t("mail.new_accounts.intro_many", lang, n=len(accounts))
    lines = [t("mail.new_accounts.line", lang, name=_named(a),
               way=t(f"mail.new_accounts.way.{a.way}", lang),
               when=_when(a.at, lang))
             for a in sorted(accounts, key=lambda a: a.at)]
    where = (t("mail.new_accounts.link", lang, url=f"{PUBLIC_URL}/admin/groups")
             if PUBLIC_URL else t("mail.new_accounts.no_link", lang))
    body = "\n".join([intro, "", *lines, "", where, "", "-- ",
                      t("mail.new_accounts.footer", lang), ""])

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((FROM_NAME, FROM)) if FROM_NAME else FROM
    msg["To"] = ", ".join(NEW_ACCOUNTS_TO)
    msg["Date"] = formatdate(localtime=False)
    msg["Message-ID"] = make_msgid(domain=FROM.rpartition("@")[2] or None)
    # Out-of-office replies and mailing-list robots leave it alone (RFC 3834).
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(body)
    return msg


# --- Delivery --------------------------------------------------------------------

def _tls_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=CA_FILE or None)
    if not TLS_VERIFY:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


def deliver(msg: EmailMessage) -> None:
    """Hand `msg` to the relay. Raises on any failure."""
    if SECURITY == "tls":
        client = smtplib.SMTP_SSL(HOST, PORT, timeout=TIMEOUT_S, context=_tls_context())
    else:
        client = smtplib.SMTP(HOST, PORT, timeout=TIMEOUT_S)
    with client:
        if SECURITY == "starttls":
            client.starttls(context=_tls_context())
        if USER:
            if SECURITY == "none":
                raise RuntimeError("refusing to send a relay login in the clear")
            client.login(USER, PASSWORD)
        client.send_message(msg)


# --- The list and its worker -------------------------------------------------------

_lock = threading.Lock()
_pending: list[NewAccount] = []
_wake = threading.Event()
_worker: threading.Thread | None = None


def new_account(login: str, display_name: str | None, way: str) -> None:
    """Put a new account in no group on the list for the next mail. Returns at
    once; never raises."""
    try:
        if not configured() or way not in NEW_ACCOUNTS_ON:
            return
        with _lock:
            _pending.append(NewAccount(login, display_name or login, way, time.time()))
        _start()
        _wake.set()
    except Exception:   # noqa: BLE001 -- a mail is never worth a failed sign-in
        _log.exception("could not put new account %r on the mail list", login)


def flush(send: Callable[[EmailMessage], None] | None = None) -> bool:
    """Send one mail for everything on the list now. True when the list was
    empty or the mail went; False when it failed (the accounts stay on the
    list, those out of attempts are logged and dropped)."""
    with _lock:
        batch = list(_pending)
        _pending.clear()
    if not batch:
        return True
    try:
        (send or deliver)(compose(batch))
    except Exception as exc:   # noqa: BLE001
        again = [NewAccount(a.login, a.display_name, a.way, a.at, a.attempts + 1)
                 for a in batch]
        dropped = [a.login for a in again if a.attempts >= MAX_ATTEMPTS]
        kept = [a for a in again if a.attempts < MAX_ATTEMPTS]
        _log.warning("mail about %d new account(s) not sent via %s:%d: %s",
                     len(batch), HOST, PORT, exc)
        if dropped:
            _log.error("gave up announcing new account(s) %s after %d attempts",
                       ", ".join(dropped), MAX_ATTEMPTS)
        with _lock:
            _pending[:0] = kept
        return False
    _log.info("mail about %d new account(s) sent to %d address(es)",
              len(batch), len(NEW_ACCOUNTS_TO))
    return True


def _run() -> None:
    while True:
        _wake.wait()
        _wake.clear()
        if DIGEST_S > 0:
            time.sleep(DIGEST_S)
        if not flush():
            time.sleep(RETRY_S)
            _wake.set()


def _start() -> None:
    global _worker
    with _lock:
        if _worker is not None and _worker.is_alive():
            return
        _worker = threading.Thread(target=_run, name="mail", daemon=True)
        _worker.start()
