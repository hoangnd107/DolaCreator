"""
Domain Email Service for Hostinger, GoDaddy, and Custom Domain Email Providers.
Supports:
1. Hostinger Mail API (https://api.mail.hostinger.com) + Hostinger IMAP (imap.hostinger.com:993)
2. GoDaddy Custom Domain Email (Microsoft 365 outlook.office365.com / imap.secureserver.net) + GoDaddy API verification
3. Universal Custom Domain IMAP (any domain registrar or hosting server)
4. Catch-All domain generation (dola_xxxx@yourdomain.com) for unlimited parallel accounts
"""
import os
import sys
import time
import re
import random
import string
import threading
import imaplib
import email
from email.header import decode_header, make_header
import requests


def _safe_imap_cleanup(mail):
    if not mail:
        return
    try:
        mail.close()
    except Exception:
        pass
    try:
        mail.logout()
    except Exception:
        pass


def _rand_name(n=8):
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=n))


def extract_verification_otp(text):
    """
    Robust extraction of 6-character Google / Dola verification code.
    Handles numeric (123456) and alphanumeric (TV6TK3) codes.
    """
    if not text:
        return None
    clean = re.sub(r"<[^>]+>", " ", text)
    clean = re.sub(r"&nbsp;", " ", clean)
    clean = re.sub(r"\s+", " ", clean)

    m = re.search(r"(?:one-time\s*)?verification\s*code\s*is:?\s*([A-Za-z0-9]{6})\b", clean, re.IGNORECASE)
    if m:
        return m.group(1).upper()

    m = re.search(r"(?:verification\s*code|verify|your\s*code|enter\s*code|security\s*code)[^\w]{1,40}([A-Za-z0-9]{6})\b", clean, re.IGNORECASE)
    if m:
        return m.group(1).upper()

    m = re.search(r"G-(\d{6})\b", clean, re.IGNORECASE)
    if m:
        return m.group(1)

    m = re.search(r"(?:code|verify|verification)[^\d]{1,25}(\d{3})\s+(\d{3})\b", clean, re.IGNORECASE)
    if m:
        return m.group(1) + m.group(2)

    clean_filtered = re.sub(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", " ", clean)
    clean_filtered = re.sub(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}", " ", clean_filtered, flags=re.IGNORECASE)
    candidates = re.findall(r"\b([A-Z0-9]{6})\b", clean_filtered)
    ignore_words = {"ACCESS", "CLOUDS", "PLEASE", "HOSTIN", "SIGNUP", "VERIFY", "DOMAIN", "SIGNIN", "GOOGLE"}
    for c in candidates:
        if c in ignore_words:
            continue
        if c.startswith(("202", "201", "203")):
            continue
        return c
    return None


def _extract_body_from_email_msg(msg):
    body = ""
    try:
        if msg.is_multipart():
            for part in msg.walk():
                ctype = part.get_content_type()
                cdispo = str(part.get("Content-Disposition"))
                if ctype in ("text/plain", "text/html") and "attachment" not in cdispo:
                    payload = part.get_payload(decode=True)
                    if payload and isinstance(payload, (bytes, bytearray)):
                        charset = part.get_content_charset() or "utf-8"
                        try:
                            body += payload.decode(charset, errors="ignore") + "\n"
                        except Exception:
                            body += payload.decode("utf-8", errors="ignore") + "\n"
                    elif isinstance(payload, str):
                        body += payload + "\n"
        else:
            payload = msg.get_payload(decode=True)
            if payload and isinstance(payload, (bytes, bytearray)):
                charset = msg.get_content_charset() or "utf-8"
                try:
                    body = payload.decode(charset, errors="ignore")
                except Exception:
                    body = payload.decode("utf-8", errors="ignore")
            elif isinstance(payload, str):
                body = payload
    except Exception:
        pass
    return body


class HostingerMailService:
    """
    Hostinger Mail Service:
    - Primary: Hostinger Mail API (https://api.mail.hostinger.com)
    - Fallback: Hostinger IMAP (imap.hostinger.com:993)
    Supports Catch-all on user's domain (e.g. dola_abc123@yourdomain.com)
    """
    API_BASE = "https://api.mail.hostinger.com"
    IMAP_HOST = "imap.hostinger.com"
    IMAP_PORT = 993

    def __init__(self, api_token="", domain="", email_user="", password="", catch_all=True, log_callback=None):
        self.api_token = (api_token or "").strip()
        self.domain = (domain or "").strip().lower()
        self.domain = re.sub(r"^https?://", "", self.domain)
        self.domain = re.sub(r"^www\.", "", self.domain).strip().strip("/")
        self.email_user = (email_user or "").strip().lower()
        self.password = (password or "").strip()
        self.catch_all = bool(catch_all)
        self.log_callback = log_callback
        self.current_email = None
        self.session = requests.Session()
        if self.api_token:
            self.session.headers.update({
                "Authorization": f"Bearer {self.api_token}",
                "Accept": "application/json",
                "User-Agent": "HostingerMailClient/1.0",
            })
        self._cached_mailbox_id = None

    def _log(self, msg):
        if self.log_callback:
            self.log_callback(f"[Hostinger] {msg}")
        else:
            print(f"[Hostinger] {msg}")

    def test_connection(self):
        if self.api_token:
            try:
                r = self.session.get(f"{self.API_BASE}/api/v1/me", timeout=10)
                if r.status_code == 200:
                    data = r.json()
                    user_info = data.get("email") or data.get("name") or "Connected"
                    self._discover_mailbox_id()
                    mb_text = f" (Mailbox: {self._cached_mailbox_id})" if self._cached_mailbox_id else ""
                    return (True, f"Hostinger API Connected successfully! User: {user_info}{mb_text}")
                if r.status_code in (401, 403):
                    return (False, f"Hostinger API Token invalid or expired (HTTP {r.status_code}).")
                r2 = self.session.get(f"{self.API_BASE}/api/v1/mailboxes", timeout=10)
                if r2.status_code == 200:
                    return (True, "Hostinger Mail API Connected successfully!")
                return (False, f"Hostinger API returned HTTP {r.status_code}: {r.text[:120]}")
            except Exception as e:
                if not (self.email_user and self.password):
                    return (False, f"Hostinger API connection failed: {e}")

        if self.email_user and self.password:
            mail = None
            try:
                mail = imaplib.IMAP4_SSL(self.IMAP_HOST, self.IMAP_PORT)
                mail.login(self.email_user, self.password)
                status, msgs = mail.select("INBOX", readonly=True)
                if status == "OK":
                    count = msgs[0].decode() if hasattr(msgs[0], "decode") else str(msgs[0])
                    return (True, f"Hostinger IMAP Connected successfully! ({count} emails in INBOX)")
                return (False, f"Hostinger IMAP INBOX select failed: {status}")
            except Exception as e:
                return (False, f"Hostinger IMAP Login failed: {e}")
            finally:
                _safe_imap_cleanup(mail)

        return (False, "Please enter either a Hostinger API Token or Mailbox Email & Password.")

    def _discover_mailbox_id(self):
        if not self.api_token:
            return None
        if self._cached_mailbox_id:
            return self._cached_mailbox_id
        try:
            r = self.session.get(f"{self.API_BASE}/api/v1/me", timeout=8)
            if r.status_code == 200:
                data = r.json()
                mailboxes = data.get("mailboxes") or data.get("data", {}).get("mailboxes") or []
                for mb in mailboxes:
                    mb_id = mb.get("id") or mb.get("mailboxResourceId") or mb.get("resourceId")
                    mb_email = (mb.get("email") or "").lower()
                    if self.domain and self.domain in mb_email:
                        self._cached_mailbox_id = str(mb_id)
                        return self._cached_mailbox_id
                    if self.email_user and self.email_user == mb_email:
                        self._cached_mailbox_id = str(mb_id)
                        return self._cached_mailbox_id
                    if not self._cached_mailbox_id and mb_id:
                        self._cached_mailbox_id = str(mb_id)

            r2 = self.session.get(f"{self.API_BASE}/api/v1/mailboxes", timeout=8)
            if r2.status_code == 200:
                data2 = r2.json()
                items = data2 if isinstance(data2, list) else (data2.get("data") or data2.get("mailboxes") or [])
                for mb in items:
                    mb_id = mb.get("id") or mb.get("mailboxResourceId")
                    mb_email = (mb.get("email") or "").lower()
                    if self.domain and self.domain in mb_email:
                        self._cached_mailbox_id = str(mb_id)
                        return self._cached_mailbox_id
                    if not self._cached_mailbox_id and mb_id:
                        self._cached_mailbox_id = str(mb_id)
        except Exception as e:
            self._log(f"Error discovering mailbox ID: {e}")
        return self._cached_mailbox_id

    def get_email(self):
        """
        Generates or selects the email to use for signup.
        If catch_all is enabled and domain is set: returns dola_{rand}@{domain}
        Otherwise returns configured email address.
        """
        target_domain = self.domain
        if not target_domain and self.email_user and "@" in self.email_user:
            target_domain = self.email_user.split("@")[-1]

        if self.catch_all and target_domain:
            self.current_email = f"dola_{_rand_name(8)}@{target_domain}"
            self._log(f"Generated catch-all email: {self.current_email}")
            return self.current_email

        if self.email_user:
            self.current_email = self.email_user
            self._log(f"Using mailbox email: {self.current_email}")
            return self.current_email

        if target_domain:
            self.current_email = f"user_{_rand_name(6)}@{target_domain}"
            return self.current_email

        raise ValueError("Hostinger domain or email address is not configured!")

    def _poll_api_inbox(self, target_email, seen_ids):
        mb_id = self._discover_mailbox_id()
        if not mb_id:
            return None
        url = f"{self.API_BASE}/api/v1/mailboxes/{mb_id}/folders/INBOX/messages"
        r = self.session.get(url, timeout=10)
        if r.status_code != 200:
            return None
        data = r.json()
        messages = data if isinstance(data, list) else (data.get("data") or data.get("messages") or [])
        for m in messages:
            msg_id = str(m.get("uid") or m.get("id") or "")
            if not msg_id or msg_id in seen_ids:
                continue
            seen_ids.add(msg_id)
            detail_url = f"{self.API_BASE}/api/v1/mailboxes/{mb_id}/folders/INBOX/messages/{msg_id}"
            dr = self.session.get(detail_url, timeout=10)
            if dr.status_code == 200:
                ddata = dr.json()
                content = str(ddata.get("body") or ddata.get("text") or ddata.get("html") or ddata)
                subject = str(ddata.get("subject") or m.get("subject") or "")
                to_addr = str(ddata.get("to") or m.get("to") or "")
                from_addr = str(ddata.get("from") or m.get("from") or "")
                full_text = f"Subject: {subject}\nFrom: {from_addr}\nTo: {to_addr}\n{content}"
                if target_email and target_email.lower() not in full_text.lower():
                    continue
                if not any(k in full_text.lower() for k in ("google", "verification", "verify", "code", "cloud", "dola")):
                    continue
                otp = extract_verification_otp(full_text)
                if otp:
                    return (otp, full_text)
        return None

    def _poll_imap_inbox(self, target_email, seen_ids):
        if not self.email_user or not self.password:
            return None
        mail = None
        try:
            mail = imaplib.IMAP4_SSL(self.IMAP_HOST, self.IMAP_PORT)
            mail.login(self.email_user, self.password)
            mail.select("INBOX")
            status, data = mail.search(None, "ALL")
            if status != "OK" or not data or not data[0]:
                return None

            all_ids = data[0].split()
            candidates = all_ids[-10:] if len(all_ids) > 10 else all_ids
            for msg_id_bytes in reversed(candidates):
                msg_id_str = msg_id_bytes.decode() if hasattr(msg_id_bytes, "decode") else str(msg_id_bytes)
                if msg_id_str in seen_ids:
                    continue
                res, msg_data = mail.fetch(msg_id_bytes, "(RFC822)")
                if res != "OK" or not msg_data:
                    continue
                raw_email = None
                for item in msg_data:
                    if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], (bytes, bytearray)):
                        raw_email = item[1]
                        break
                if not raw_email:
                    continue
                msg = email.message_from_bytes(raw_email)
                try:
                    raw_sub = msg.get("Subject", "")
                    subject = str(make_header(decode_header(raw_sub)))
                except Exception:
                    subject = str(msg.get("Subject", ""))

                from_ = str(msg.get("From", ""))
                to_ = str(msg.get("To", ""))
                body = _extract_body_from_email_msg(msg)
                full_content = f"Subject: {subject}\nFrom: {from_}\nTo: {to_}\n{body}"

                search_str = full_content.lower()
                if target_email and target_email.lower() not in search_str:
                    if not any(k in search_str for k in ("google", "verification", "verify", "code", "cloud")):
                        continue

                otp = extract_verification_otp(full_content)
                if otp:
                    seen_ids.add(msg_id_str)
                    return (otp, full_content)
        except Exception as e:
            self._log(f"Hostinger IMAP poll error: {e}")
        finally:
            if mail:
                try:
                    mail.logout()
                except Exception:
                    pass
        return None

    def wait_for_otp(self, timeout=120, poll_interval=4, callback=None):
        target = self.current_email
        self._log(f"Waiting for verification OTP for '{target}'...")
        start_time = time.time()
        seen_ids = set()

        if self.email_user and self.password:
            try:
                mail = imaplib.IMAP4_SSL(self.IMAP_HOST, self.IMAP_PORT)
                mail.login(self.email_user, self.password)
                mail.select("INBOX", readonly=True)
                s, d = mail.search(None, "ALL")
                if s == "OK" and d and d[0]:
                    for mid in d[0].split():
                        seen_ids.add(mid.decode() if hasattr(mid, "decode") else str(mid))
                mail.logout()
            except Exception:
                pass

        last_body = None
        while time.time() - start_time < timeout:
            elapsed = int(time.time() - start_time)
            if callback:
                callback(f"Checking Hostinger Inbox... ({elapsed}s / {timeout}s)")

            if self.api_token:
                try:
                    res = self._poll_api_inbox(target, seen_ids)
                    if res:
                        otp, content = res
                        self._log(f"✅ Hostinger API Extracted OTP: {otp}")
                        return (otp, content)
                except Exception as e:
                    self._log(f"Hostinger API poll attempt failed: {e}")

            if self.email_user and self.password:
                try:
                    res = self._poll_imap_inbox(target, seen_ids)
                    if res:
                        otp, content = res
                        self._log(f"✅ Hostinger IMAP Extracted OTP: {otp}")
                        return (otp, content)
                except Exception as e:
                    self._log(f"Hostinger IMAP poll attempt failed: {e}")

            time.sleep(poll_interval)
        return (None, last_body)


class GoDaddyMailService:
    """
    GoDaddy Custom Domain Email Service:
    - Microsoft 365 IMAP: outlook.office365.com (port 993 SSL)
    - GoDaddy Workspace IMAP: imap.secureserver.net (port 993 SSL)
    - GoDaddy Developer API: https://api.godaddy.com (Key + Secret for domain status)
    Supports Catch-all / Forwarding to main mailbox.
    """
    SERVER_M365 = "outlook.office365.com"
    SERVER_WORKSPACE = "imap.secureserver.net"
    API_BASE = "https://api.godaddy.com/v1"

    def __init__(
        self,
        domain="",
        email_user="",
        password="",
        server_type="m365",
        api_key="",
        api_secret="",
        catch_all=True,
        log_callback=None,
    ):
        self.domain = (domain or "").strip().lower()
        self.domain = re.sub(r"^https?://", "", self.domain)
        self.domain = re.sub(r"^www\.", "", self.domain).strip().strip("/")
        self.email_user = (email_user or "").strip().lower()
        self.password = (password or "").strip()
        self.server_type = "workspace" if server_type == "workspace" else "m365"
        self.api_key = (api_key or "").strip()
        self.api_secret = (api_secret or "").strip()
        self.catch_all = bool(catch_all)
        self.log_callback = log_callback
        self.current_email = None

    def _log(self, msg):
        if self.log_callback:
            self.log_callback(f"[GoDaddy] {msg}")
        else:
            print(f"[GoDaddy] {msg}")

    def get_imap_host(self):
        return self.SERVER_WORKSPACE if self.server_type == "workspace" else self.SERVER_M365

    def test_connection(self):
        """Validates GoDaddy IMAP email connection and/or GoDaddy API Key."""
        imap_ok = False
        imap_msg = ""
        host = self.get_imap_host()

        if self.email_user and self.password:
            try:
                mail = imaplib.IMAP4_SSL(host, 993)
                mail.login(self.email_user, self.password)
                status, msgs = mail.select("INBOX", readonly=True)
                mail.logout()
                if status == "OK":
                    count = msgs[0].decode() if hasattr(msgs[0], "decode") else str(msgs[0])
                    imap_ok = True
                    imap_msg = f"GoDaddy IMAP connected successfully via {host}! ({count} messages)"
                else:
                    imap_msg = f"IMAP Select failed: {status}"
            except Exception as e:
                imap_msg = f"IMAP Login failed on {host}: {e}"
        else:
            imap_msg = "No Email & Password provided for IMAP testing."

        api_ok = False
        api_msg = ""
        if self.api_key and self.api_secret:
            try:
                headers = {
                    "Authorization": f"sso-key {self.api_key}:{self.api_secret}",
                    "Accept": "application/json",
                }
                url = f"{self.API_BASE}/domains"
                r = requests.get(url, headers=headers, timeout=10)
                if r.status_code == 200:
                    domains = r.json()
                    dom_count = len(domains) if isinstance(domains, list) else 0
                    api_ok = True
                    api_msg = f"GoDaddy Developer API Connected! ({dom_count} domains found)"
                elif r.status_code in (401, 403):
                    api_msg = f"GoDaddy API Key/Secret is invalid (HTTP {r.status_code})."
                else:
                    api_msg = f"GoDaddy API returned HTTP {r.status_code}"
            except Exception as e:
                api_msg = f"GoDaddy API connection failed: {e}"

        if imap_ok:
            extra = f" | {api_msg}" if api_ok else ""
            return (True, imap_msg + extra)
        if api_ok:
            return (True, f"GoDaddy API Connected! (Note: IMAP credentials needed to read OTP emails: {imap_msg})")
        return (False, f"Connection test failed: {imap_msg} | {api_msg}")

    def get_email(self):
        target_domain = self.domain
        if not target_domain and self.email_user and "@" in self.email_user:
            target_domain = self.email_user.split("@")[-1]

        if self.catch_all and target_domain:
            self.current_email = f"dola_{_rand_name(8)}@{target_domain}"
            self._log(f"Generated GoDaddy catch-all email: {self.current_email}")
            return self.current_email

        if self.email_user:
            self.current_email = self.email_user
            self._log(f"Using GoDaddy mailbox email: {self.current_email}")
            return self.current_email

        if target_domain:
            self.current_email = f"user_{_rand_name(6)}@{target_domain}"
            return self.current_email

        raise ValueError("GoDaddy domain or email address is not configured!")

    def wait_for_otp(self, timeout=120, poll_interval=4, callback=None):
        target = self.current_email
        host = self.get_imap_host()
        self._log(f"Waiting for OTP for '{target}' via GoDaddy IMAP ({host})...")
        if not self.email_user or not self.password:
            raise ValueError("GoDaddy email and password are required to read verification OTP.")

        start_time = time.time()
        seen_ids = set()
        try:
            m_init = imaplib.IMAP4_SSL(host, 993)
            m_init.login(self.email_user, self.password)
            m_init.select("INBOX", readonly=True)
            s, d = m_init.search(None, "ALL")
            if s == "OK" and d and d[0]:
                for mid in d[0].split():
                    seen_ids.add(mid.decode() if hasattr(mid, "decode") else str(mid))
            m_init.logout()
        except Exception:
            pass

        last_body = None
        while time.time() - start_time < timeout:
            elapsed = int(time.time() - start_time)
            if callback:
                callback(f"Checking GoDaddy Inbox... ({elapsed}s / {timeout}s)")

            mail = None
            try:
                mail = imaplib.IMAP4_SSL(host, 993)
                mail.login(self.email_user, self.password)
                mail.select("INBOX")
                status, data = mail.search(None, "ALL")
                if status == "OK" and data and data[0]:
                    all_ids = data[0].split()
                    candidates = all_ids[-10:] if len(all_ids) > 10 else all_ids
                    for msg_id_bytes in reversed(candidates):
                        msg_id_str = msg_id_bytes.decode() if hasattr(msg_id_bytes, "decode") else str(msg_id_bytes)
                        if msg_id_str in seen_ids:
                            continue
                        res, msg_data = mail.fetch(msg_id_bytes, "(RFC822)")
                        if res != "OK" or not msg_data:
                            continue
                        raw_email = None
                        for item in msg_data:
                            if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], (bytes, bytearray)):
                                raw_email = item[1]
                                break
                        if not raw_email:
                            continue

                        msg = email.message_from_bytes(raw_email)
                        try:
                            raw_sub = msg.get("Subject", "")
                            subject = str(make_header(decode_header(raw_sub)))
                        except Exception:
                            subject = str(msg.get("Subject", ""))

                        from_ = str(msg.get("From", ""))
                        to_ = str(msg.get("To", ""))
                        body = _extract_body_from_email_msg(msg)
                        full_content = f"Subject: {subject}\nFrom: {from_}\nTo: {to_}\n{body}"

                        search_str = full_content.lower()
                        if target and target.lower() not in search_str:
                            if not any(k in search_str for k in ("google", "verification", "verify", "code", "cloud")):
                                continue

                        otp = extract_verification_otp(full_content)
                        if otp:
                            seen_ids.add(msg_id_str)
                            self._log(f"✅ Extracted GoDaddy OTP: {otp}")
                            return (otp, full_content)
                        last_body = full_content
            except Exception as e:
                self._log(f"GoDaddy poll error: {e}")
            finally:
                if mail:
                    try:
                        mail.logout()
                    except Exception:
                        pass

            time.sleep(poll_interval)
        return (None, last_body)


class CustomDomainIMAPService:
    """
    Universal Custom Domain IMAP Service:
    Works with ANY domain / mail server (cPanel, Namecheap, Zoho, OVH, etc.).
    """

    def __init__(
        self,
        imap_host="",
        imap_port=993,
        domain="",
        email_user="",
        password="",
        catch_all=True,
        log_callback=None,
    ):
        self.imap_host = (imap_host or "").strip()
        try:
            self.imap_port = int(imap_port)
        except Exception:
            self.imap_port = 993
        self.domain = (domain or "").strip().lower()
        self.domain = re.sub(r"^https?://", "", self.domain)
        self.domain = re.sub(r"^www\.", "", self.domain).strip().strip("/")
        self.email_user = (email_user or "").strip().lower()
        self.password = (password or "").strip()
        self.catch_all = bool(catch_all)
        self.log_callback = log_callback
        self.current_email = None

    def _log(self, msg):
        if self.log_callback:
            self.log_callback(f"[CustomIMAP] {msg}")
        else:
            print(f"[CustomIMAP] {msg}")

    def test_connection(self):
        if not self.imap_host:
            return (False, "IMAP Server Host is required (e.g. imap.yourdomain.com).")
        if not self.email_user or not self.password:
            return (False, "Email user and password are required.")
        try:
            mail = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
            mail.login(self.email_user, self.password)
            status, msgs = mail.select("INBOX", readonly=True)
            mail.logout()
            if status == "OK":
                count = msgs[0].decode() if hasattr(msgs[0], "decode") else str(msgs[0])
                return (True, f"Custom IMAP connected! ({count} emails in INBOX)")
            return (False, f"Select INBOX failed: {status}")
        except Exception as e:
            return (False, f"IMAP connection failed: {e}")

    def get_email(self):
        target_domain = self.domain
        if not target_domain and self.email_user and "@" in self.email_user:
            target_domain = self.email_user.split("@")[-1]

        if self.catch_all and target_domain:
            self.current_email = f"dola_{_rand_name(8)}@{target_domain}"
            return self.current_email

        if self.email_user:
            self.current_email = self.email_user
            return self.current_email

        if target_domain:
            self.current_email = f"user_{_rand_name(6)}@{target_domain}"
            return self.current_email

        raise ValueError("Custom domain or email is not configured!")

    def wait_for_otp(self, timeout=120, poll_interval=4, callback=None):
        target = self.current_email
        self._log(f"Waiting for OTP for '{target}' via {self.imap_host}...")
        start_time = time.time()
        seen_ids = set()

        try:
            m_init = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
            m_init.login(self.email_user, self.password)
            m_init.select("INBOX", readonly=True)
            s, d = m_init.search(None, "ALL")
            if s == "OK" and d and d[0]:
                for mid in d[0].split():
                    seen_ids.add(mid.decode() if hasattr(mid, "decode") else str(mid))
            m_init.logout()
        except Exception:
            pass

        last_body = None
        while time.time() - start_time < timeout:
            elapsed = int(time.time() - start_time)
            if callback:
                callback(f"Checking Custom IMAP Inbox... ({elapsed}s / {timeout}s)")

            mail = None
            try:
                mail = imaplib.IMAP4_SSL(self.imap_host, self.imap_port)
                mail.login(self.email_user, self.password)
                mail.select("INBOX")
                status, data = mail.search(None, "ALL")
                if status == "OK" and data and data[0]:
                    all_ids = data[0].split()
                    candidates = all_ids[-10:] if len(all_ids) > 10 else all_ids
                    for msg_id_bytes in reversed(candidates):
                        msg_id_str = msg_id_bytes.decode() if hasattr(msg_id_bytes, "decode") else str(msg_id_bytes)
                        if msg_id_str in seen_ids:
                            continue
                        res, msg_data = mail.fetch(msg_id_bytes, "(RFC822)")
                        if res != "OK" or not msg_data:
                            continue
                        raw_email = None
                        for item in msg_data:
                            if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], (bytes, bytearray)):
                                raw_email = item[1]
                                break
                        if not raw_email:
                            continue

                        msg = email.message_from_bytes(raw_email)
                        try:
                            raw_sub = msg.get("Subject", "")
                            subject = str(make_header(decode_header(raw_sub)))
                        except Exception:
                            subject = str(msg.get("Subject", ""))

                        from_ = str(msg.get("From", ""))
                        to_ = str(msg.get("To", ""))
                        body = _extract_body_from_email_msg(msg)
                        full_content = f"Subject: {subject}\nFrom: {from_}\nTo: {to_}\n{body}"

                        search_str = full_content.lower()
                        if target and target.lower() not in search_str:
                            if not any(k in search_str for k in ("google", "verification", "verify", "code", "cloud")):
                                continue

                        otp = extract_verification_otp(full_content)
                        if otp:
                            seen_ids.add(msg_id_str)
                            self._log(f"✅ Extracted OTP: {otp}")
                            return (otp, full_content)
                        last_body = full_content
            except Exception as e:
                self._log(f"Custom IMAP poll error: {e}")
            finally:
                if mail:
                    try:
                        mail.logout()
                    except Exception:
                        pass

            time.sleep(poll_interval)
        return (None, last_body)


class CloudflareDomainGmailService:
    """
    Cloudflare Multi-Domain Email Routing + Gmail IMAP Service:
    - Rotates between multiple custom domains (e.g. exampledomain1.com, exampledomain2.com, etc.).
    - Generates unique catch-all addresses (dola_xxxx@domain).
    - Retrieves incoming Google Cloud verification emails forwarded by Cloudflare into Gmail.
    - Strictly filters by target email address so parallel threads never collide.
    """
    _ROTATE_INDEX = 0
    _ROTATE_LOCK = threading.Lock()

    def __init__(self, domains=None, gmail_user="", gmail_app_pass="", log_callback=None):
        if isinstance(domains, str):
            parts = re.split(r"[,;\n\r\s]+", domains)
            self.domains = [p.strip().lower() for p in parts if p.strip()]
        elif isinstance(domains, list):
            self.domains = [str(d).strip().lower() for d in domains if str(d).strip()]
        else:
            self.domains = []

        if not self.domains:
            self.domains = [
                "exampledomain1.com",
                "exampledomain2.com",
                "exampledomain3.com",
                "exampledomain4.com",
                "exampledomain5.com",
            ]

        self.gmail_user = (gmail_user or "").strip()
        self.gmail_app_pass = (gmail_app_pass or "").replace(" ", "").strip()
        self.log_callback = log_callback
        self.current_email = None

    def _log(self, msg):
        if self.log_callback:
            self.log_callback(f"[Cloudflare+Gmail] {msg}")
        else:
            print(f"[Cloudflare+Gmail] {msg}")

    def test_connection(self):
        if not self.gmail_user or not self.gmail_app_pass:
            return (False, "Gmail user and App Password are required.")
        try:
            mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
            mail.login(self.gmail_user, self.gmail_app_pass)
            status, msgs = mail.select("INBOX", readonly=True)
            mail.logout()
            if status == "OK":
                count = msgs[0].decode() if hasattr(msgs[0], "decode") else str(msgs[0])
                d_count = len(self.domains)
                return (True, f"Gmail IMAP Connected! ({count} emails, {d_count} active domains in rotation)")
            return (False, f"Gmail INBOX select failed: {status}")
        except Exception as e:
            return (False, f"Gmail connection failed: {e}")

    def get_email(self):
        with CloudflareDomainGmailService._ROTATE_LOCK:
            idx = CloudflareDomainGmailService._ROTATE_INDEX
            CloudflareDomainGmailService._ROTATE_INDEX += 1

        selected_domain = self.domains[idx % len(self.domains)]
        selected_domain = re.sub(r"^https?://", "", selected_domain)
        selected_domain = re.sub(r"^www\.", "", selected_domain).strip().strip("/")

        rand_part = _rand_name(8)
        self.current_email = f"dola_{rand_part}@{selected_domain}"
        self._log(f"Generated email: {self.current_email} (Domain {(idx % len(self.domains)) + 1}/{len(self.domains)}: {selected_domain})")
        return self.current_email

    def wait_for_otp(self, timeout=120, poll_interval=3, callback=None):
        target = self.current_email
        self._log(f"Waiting for OTP for '{target}' in Gmail ({self.gmail_user})...")
        start_time = time.time()
        mail = None
        last_body = None

        try:
            mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
            mail.login(self.gmail_user, self.gmail_app_pass)
            mail.select("INBOX")

            while time.time() - start_time < timeout:
                elapsed = int(time.time() - start_time)
                if callback:
                    callback(f"Checking Gmail for {target}... ({elapsed}s / {timeout}s)")

                try:
                    mail.noop()
                    status, data = mail.search(None, "ALL")
                    if status == "OK" and data and data[0]:
                        all_ids = data[0].split()
                        candidates = all_ids[-15:] if len(all_ids) > 15 else all_ids
                        for msg_id_bytes in reversed(candidates):
                            try:
                                res, msg_data = mail.fetch(msg_id_bytes, "(RFC822)")
                                if res != "OK" or not msg_data:
                                    continue
                                raw_email = None
                                for item in msg_data:
                                    if isinstance(item, tuple) and len(item) > 1 and isinstance(item[1], (bytes, bytearray)):
                                        raw_email = item[1]
                                        break
                                if not raw_email:
                                    continue

                                msg = email.message_from_bytes(raw_email)
                                try:
                                    raw_sub = msg.get("Subject", "")
                                    subject = str(make_header(decode_header(raw_sub)))
                                except Exception:
                                    subject = str(msg.get("Subject", ""))

                                from_ = str(msg.get("From", ""))
                                to_ = str(msg.get("To", ""))
                                body = _extract_body_from_email_msg(msg)
                                full_content = f"Subject: {subject}\nFrom: {from_}\nTo: {to_}\n{body}"
                                search_str = full_content.lower()

                                if target:
                                    if target.lower() not in search_str:
                                        continue
                                else:
                                    if not any(k in search_str for k in ("google", "verification", "verify", "cloud")):
                                        continue

                                otp = extract_verification_otp(full_content)
                                if otp:
                                    self._log(f"✅ Found verification email for {target}! Extracted OTP: {otp}")
                                    return (otp, full_content)
                                last_body = full_content
                            except Exception:
                                continue
                except Exception as poll_err:
                    self._log(f"Gmail poll error: {poll_err}")
                    _safe_imap_cleanup(mail)
                    mail = None
                    try:
                        mail = imaplib.IMAP4_SSL("imap.gmail.com", 993)
                        mail.login(self.gmail_user, self.gmail_app_pass)
                        mail.select("INBOX")
                    except Exception as rec_err:
                        self._log(f"Gmail IMAP reconnect failed: {rec_err}")
                        mail = None

                time.sleep(poll_interval)
        except Exception as e:
            self._log(f"IMAP connection error: {e}")
        finally:
            _safe_imap_cleanup(mail)
            mail = None

        return (None, last_body)
