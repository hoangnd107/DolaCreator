"""
Firefox Relay & Gmail IMAP Service
Handles email alias generation via Firefox Relay and OTP retrieval via Gmail IMAP.
"""
import os
import sys
import json
import time
import re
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


if getattr(sys, "frozen", False):
    CONFIG_PATH = os.path.join(os.path.dirname(sys.executable), "config.json")
else:
    CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")


def load_config():
    default_config = {
        "email_provider": "tempmail_io",
        "firefox_relay_token": "your_firefox_relay_token",
        "gmail_user": "yourgmail@gmail.com",
        "gmail_app_password": "your_app_password",
        "cookie_save_folder": os.path.join(os.path.expanduser("~"), "Downloads"),
        "cookie_format": "text",
        "auto_save_cookies": False,
        "otp_timeout": 120,
        "incognito_mode": False,
        "browser_name": "chrome",
        "chrome_profiles_dir": r"D:\Dola_Chrome_Profiles" if os.path.exists("D:\\") else os.path.join(os.path.expanduser("~"), "Dola_Chrome_Profiles"),
        "chrome_binary": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        "account_count": 4,
        "thread_count": 4,
        "account_delay": 5,
        "save_chrome_profiles": True,
        "cloudflare_domains": "exampledomain1.com, exampledomain2.com, exampledomain3.com, exampledomain4.com, exampledomain5.com",
        "hostinger_api_token": "",
        "hostinger_domain": "",
        "hostinger_email": "",
        "hostinger_password": "",
        "hostinger_catch_all": True,
        "godaddy_domain": "",
        "godaddy_email": "",
        "godaddy_password": "",
        "godaddy_server_type": "m365",
        "godaddy_api_key": "",
        "godaddy_api_secret": "",
        "godaddy_catch_all": True,
        "custom_imap_host": "",
        "custom_imap_port": 993,
        "custom_domain": "",
        "custom_email": "",
        "custom_password": "",
        "custom_catch_all": True,
    }
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                default_config.update(data)
        except Exception:
            pass
    return default_config


def save_config(config_data):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(config_data, f, indent=2)
    except Exception as e:
        print(f"Failed to save config: {e}")


class FirefoxRelayService:
    """
    Firefox Relay API Client
    Allows generating @mozmail.com email masks and managing them.
    Free tier limit: 5 masks. Automatically rotates/deletes old masks if limit reached.
    """
    BASE_URL = "https://relay.firefox.com/api/v1"

    def __init__(self, api_token, log_callback=None):
        self.api_token = api_token.strip()
        self.log_callback = log_callback
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Token {self.api_token}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DolaCreator/1.0",
        })

    def _log(self, msg):
        if self.log_callback:
            self.log_callback(msg)
        else:
            try:
                print(f"[FirefoxRelay] {msg}")
            except Exception:
                pass

    def test_connection(self):
        try:
            r = self.session.get(f"{self.BASE_URL}/profiles/", timeout=10)
            if r.status_code == 200:
                profiles = r.json()
                if profiles and len(profiles) > 0:
                    prof = profiles[0]
                    has_premium = prof.get("has_premium", False)
                    plan = "Premium" if has_premium else "Free"
                    return (True, f"Connected successfully! (Plan: {plan})")
                return (True, "Connected successfully!")
            return (False, f"API Error: {r.status_code} - {r.text}")
        except Exception as e:
            return (False, f"Connection failed: {str(e)}")

    def get_masks(self):
        try:
            r = self.session.get(f"{self.BASE_URL}/relayaddresses/", timeout=10)
            if r.status_code == 200:
                return r.json()
            self._log(f"Failed to fetch masks: {r.status_code} {r.text}")
            return []
        except Exception as e:
            self._log(f"Error fetching masks: {e}")
            return []

    def delete_mask(self, mask_id):
        try:
            r = self.session.delete(f"{self.BASE_URL}/relayaddresses/{mask_id}/", timeout=10)
            if r.status_code in (200, 204):
                self._log(f"Deleted old mask ID {mask_id}")
                return True
            self._log(f"Failed to delete mask {mask_id}: {r.status_code}")
            return False
        except Exception as e:
            self._log(f"Error deleting mask {mask_id}: {e}")
            return False

    def create_mask(self, description="DolaCreator Account Signup"):
        masks = self.get_masks()
        self._log(f"Current Firefox Relay masks count: {len(masks)}")
        if len(masks) >= 5:
            oldest = sorted(masks, key=lambda m: m.get("id", 0))[0]
            old_id = oldest.get("id")
            old_addr = oldest.get("full_address", str(old_id))
            self._log(f"Limit reached (5/5). Auto-deleting oldest mask: {old_addr} (ID: {old_id})...")
            self.delete_mask(old_id)
            time.sleep(1)

        payload = {"enabled": True, "description": description}
        r = self.session.post(f"{self.BASE_URL}/relayaddresses/", json=payload, timeout=10)
        if r.status_code in (200, 201):
            data = r.json()
            full_address = data.get("full_address")
            self._log(f"New Firefox Relay mask created: {full_address} (ID: {data.get('id')})")
            return (full_address, data)
        raise RuntimeError(f"Failed to create Relay mask: {r.status_code} {r.text}")


class GmailIMAPService:
    """
    Gmail IMAP Service
    Connects to Gmail via IMAP SSL and retrieves OTP codes forwarded from Firefox Relay.
    """
    IMAP_SERVER = "imap.gmail.com"
    IMAP_PORT = 993

    def __init__(self, email_user, app_password, log_callback=None):
        self.email_user = email_user.strip()
        self.app_password = app_password.replace(" ", "").strip()
        self.log_callback = log_callback

    def _log(self, msg):
        if self.log_callback:
            self.log_callback(msg)
        else:
            try:
                print(f"[GmailIMAP] {msg}")
            except Exception:
                pass

    def test_connection(self):
        mail = None
        try:
            mail = imaplib.IMAP4_SSL(self.IMAP_SERVER, self.IMAP_PORT)
            mail.login(self.email_user, self.app_password)
            status, msgs = mail.select("INBOX", readonly=True)
            if status == "OK":
                if msgs and msgs[0]:
                    count = msgs[0].decode() if hasattr(msgs[0], "decode") else str(msgs[0])
                else:
                    count = "0"
                return (True, f"Gmail IMAP connected! ({count} total messages)")
            return (False, f"IMAP Select failed: {status}")
        except Exception as e:
            return (False, f"Gmail Login failed: {str(e)}")
        finally:
            _safe_imap_cleanup(mail)

    def _connect(self):
        mail = imaplib.IMAP4_SSL(self.IMAP_SERVER, self.IMAP_PORT)
        mail.login(self.email_user, self.app_password)
        mail.select("INBOX")
        return mail

    def get_latest_uid(self):
        mail = None
        try:
            mail = self._connect()
            status, data = mail.search(None, "ALL")
            if status == "OK" and data and data[0]:
                ids = data[0].split()
                if ids:
                    return int(ids[-1])
            return 0
        except Exception as e:
            self._log(f"Error getting latest message ID: {e}")
            return 0
        finally:
            if mail:
                try:
                    mail.logout()
                except Exception:
                    pass

    @staticmethod
    def _extract_body_from_msg(msg):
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

    @staticmethod
    def extract_otp(text):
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
        ignore_words = {"SIGNIN", "ACCESS", "SIGNUP", "PLEASE", "GOOGLE", "CLOUDS", "VERIFY", "RELAYS"}
        for c in candidates:
            if c in ignore_words:
                continue
            if c.startswith(("202", "201", "203")):
                continue
            return c
        return None

    def wait_for_otp(self, target_mask=None, timeout=120, poll_interval=3, callback=None):
        start_time = time.time()
        self._log(f"Connecting to Gmail IMAP to wait for OTP (alias: {target_mask or 'any'})...")
        mail = None
        last_body = None
        try:
            mail = self._connect()
            self._log("Gmail IMAP connected. Monitoring for verification email...")
            while time.time() - start_time < timeout:
                elapsed = int(time.time() - start_time)
                if callback:
                    callback(f"Checking Gmail for OTP... ({elapsed}s / {timeout}s)")

                try:
                    mail.noop()
                    status, data = mail.search(None, "ALL")
                    if status == "OK" and data and data[0]:
                        all_ids = data[0].split()
                        candidates = all_ids[-10:] if len(all_ids) > 10 else all_ids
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
                                body = self._extract_body_from_msg(msg)
                                full_content = f"Subject: {subject}\nFrom: {from_}\nTo: {to_}\n{body}"
                                search_str = full_content.lower()

                                if target_mask:
                                    if target_mask.lower() not in search_str:
                                        continue
                                else:
                                    if not any(k in search_str for k in ("google", "relay", "verification", "verify", "cloud")):
                                        continue

                                clean_sub = subject.encode("ascii", errors="replace").decode()
                                self._log(f"Found relevant verification email: '{clean_sub}'")
                                otp = self.extract_otp(full_content)
                                if otp:
                                    self._log(f"✅ Extracted Google OTP: {otp}")
                                    return (otp, full_content)
                                last_body = full_content
                            except Exception:
                                continue
                except Exception as poll_err:
                    self._log(f"Poll check error: {poll_err}")
                    _safe_imap_cleanup(mail)
                    mail = None
                    try:
                        mail = self._connect()
                    except Exception as rec_err:
                        self._log(f"IMAP reconnect failed: {rec_err}")
                        mail = None

                time.sleep(poll_interval)
        except Exception as e:
            self._log(f"IMAP connection error: {e}")
        finally:
            _safe_imap_cleanup(mail)
            mail = None

        return (None, last_body)


class RelayAndGmailService:
    """
    Combined service:
    1. Creates a @mozmail.com alias using Firefox Relay.
    2. Waits for forwarded email in Gmail via IMAP and extracts OTP.
    """

    def __init__(self, relay_token, gmail_user, gmail_app_pass, log_callback=None):
        self.relay = FirefoxRelayService(relay_token, log_callback=log_callback)
        self.gmail = GmailIMAPService(gmail_user, gmail_app_pass, log_callback=log_callback)
        self.log_callback = log_callback
        self.current_mask_address = None
        self.current_mask_data = None
        self.provider = "Firefox Relay + Gmail"

    def _log(self, msg):
        if self.log_callback:
            self.log_callback(msg)
        else:
            try:
                print(f"[Relay+Gmail] {msg}")
            except Exception:
                pass

    def get_email(self):
        self._log("Generating new @mozmail.com address via Firefox Relay...")
        email_addr, mask_data = self.relay.create_mask(description="DolaCreator Google Signup")
        self.current_mask_address = email_addr
        self.current_mask_data = mask_data
        return email_addr

    def wait_for_otp(self, timeout=120, poll_interval=4, callback=None):
        self._log(f"Waiting for OTP for mask {self.current_mask_address} in Gmail...")
        return self.gmail.wait_for_otp(
            target_mask=self.current_mask_address,
            timeout=timeout,
            poll_interval=poll_interval,
            callback=callback,
        )

    def cleanup(self):
        if self.current_mask_data and "id" in self.current_mask_data:
            mask_id = self.current_mask_data["id"]
            self._log(f"Cleaning up mask ID {mask_id}...")
            self.relay.delete_mask(mask_id)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    cfg = load_config()
    token = cfg.get("firefox_relay_token", "")
    g_user = cfg.get("gmail_user", "")
    g_pass = cfg.get("gmail_app_password", "")

    print("============================================================")
    print("[*] Firefox Relay & Gmail IMAP Service Diagnostics")
    print("============================================================")

    print("\n[1/2] Testing Firefox Relay API Token...")
    relay = FirefoxRelayService(token)
    ok_relay, msg_relay = relay.test_connection()
    if ok_relay:
        print(f"  [+] SUCCESS: {msg_relay}")
        masks = relay.get_masks()
        print(f"  Active Masks ({len(masks)}/5):")
        for m in masks:
            print(f"    - {m.get('full_address')} (ID: {m.get('id')})")
    else:
        print(f"  [-] FAILED: {msg_relay}")

    print("\n[2/2] Testing Gmail IMAP Credentials...")
    print(f"  User: {g_user}")
    gmail = GmailIMAPService(g_user, g_pass)
    ok_gmail, msg_gmail = gmail.test_connection()
    if ok_gmail:
        print(f"  [+] SUCCESS: {msg_gmail}")
    else:
        print(f"  [-] FAILED: {msg_gmail}")

    print("\n============================================================")
    if ok_relay and ok_gmail:
        print("[OK] ALL SYSTEMS GO! Both Relay API and Gmail IMAP are ready.")
    else:
        print("[!] Please check your credentials above.")
    print("============================================================")
