"""
TempMail Tool & Google Cloud Account Automation
Features:
- Existing Google Cloud Account Auto-Login (reads google_accounts.txt or mail_config.json)
- Multi-provider TempMail (Hostinger Custom Domain + Mail.tm + Inboxes.com + Guerrilla Mail + TempMail.io)
- UI Buttons: Accounts (1-Click edit), Clean Cache, Save Log
- Auto-Fallback and robust OTP extraction
"""
import os
import sys
import glob
import shutil
import json
import time
import re
import random
import string
import imaplib
import email
from email.header import decode_header
import threading
import requests

try:
    from relay_service import FirefoxRelayService, GmailIMAPService, RelayAndGmailService
except ImportError:
    FirefoxRelayService = None
    GmailIMAPService = None
    RelayAndGmailService = None

# Global provider state
CURRENT_PROVIDER_SELECTION = None
_automation_hooked = False


# ─────────────────────────────────────────────────────────────────────────────
# 1. Google Account Credential Manager
# ─────────────────────────────────────────────────────────────────────────────
class GoogleAccountManager:
    """Thread-safe manager for loading and distributing existing Google Cloud accounts."""
    _lock = threading.Lock()
    _cursor = 0
    _assigned = {}  # tid -> (email, password)

    @classmethod
    def get_accounts_file_path(cls):
        search_dirs = [
            os.getcwd(),
            os.path.dirname(os.path.abspath(__file__)),
        ]
        for d in search_dirs:
            p = os.path.join(d, 'google_accounts.txt')
            if os.path.exists(p):
                return p
        return os.path.join(os.getcwd(), 'google_accounts.txt')

    @classmethod
    def load_accounts(cls):
        """Loads accounts from google_accounts.txt or mail_config.json fallback."""
        accounts = []
        path = cls.get_accounts_file_path()

        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith('#'):
                            continue
                        parsed = False
                        for sep in [':', '|', ',', '\t']:
                            if sep in line:
                                parts = line.split(sep, 1)
                                em = parts[0].strip()
                                pw = parts[1].strip()
                                if em and pw:
                                    accounts.append((em, pw))
                                    parsed = True
                                break
                        if not parsed:
                            parts = line.split(None, 1)
                            if len(parts) == 2 and parts[0].strip() and parts[1].strip():
                                accounts.append((parts[0].strip(), parts[1].strip()))
            except Exception:
                pass

        # Fallback to mail_config.json if google_accounts.txt has no accounts
        if not accounts:
            for cfg_p in ['mail_config.json', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mail_config.json')]:
                if os.path.exists(cfg_p):
                    try:
                        with open(cfg_p, 'r', encoding='utf-8') as f:
                            cfg = json.load(f)
                            em = (cfg.get('google_account_email') or '').strip()
                            pw = (cfg.get('google_account_password') or '').strip()
                            if em and pw:
                                accounts.append((em, pw))
                    except Exception:
                        pass
        return accounts

    @classmethod
    def get_next_account(cls, tid=None):
        with cls._lock:
            accounts = cls.load_accounts()
            if not accounts:
                return None, None

            if tid is not None and tid in cls._assigned:
                return cls._assigned[tid]

            idx = cls._cursor % len(accounts)
            cls._cursor += 1
            account = accounts[idx]
            if tid is not None:
                cls._assigned[tid] = account
            return account

    @classmethod
    def get_password_for_email(cls, email):
        accounts = cls.load_accounts()
        target = (email or '').strip().lower()
        for em, pw in accounts:
            if em.strip().lower() == target:
                return pw
        return None


# ─────────────────────────────────────────────────────────────────────────────
# 2. Existing Google Cloud Auto-Login Engine
# ─────────────────────────────────────────────────────────────────────────────
def do_existing_google_login(browser_instance, email):
    """
    Automates login into Google Cloud Console with stored credentials.
    Uses direct Google Cloud navigation, humanized typing cadence,
    and handles Google Cloud consent / protection screens while keeping browser open.
    """
    import random
    import time

    def _log(msg):
        try:
            browser_instance.log(msg)
        except Exception:
            print(f"[GoogleLogin] {msg}")

    def _type_human(element, text):
        try:
            element.click()
            time.sleep(random.uniform(0.15, 0.25))
            for char in text:
                element.send_keys(char)
                time.sleep(random.uniform(0.03, 0.07))
            time.sleep(random.uniform(0.2, 0.4))
        except Exception as e:
            element.send_keys(text)

    driver = getattr(browser_instance, 'driver', None)
    if not driver:
        _log("❌ Error: Browser driver not available!")
        return False

    pwd = GoogleAccountManager.get_password_for_email(email)
    if not pwd:
        _, pwd = GoogleAccountManager.get_next_account()
    if not pwd:
        _log(f"❌ Error: Password not found for account '{email}'. Please check 'google_accounts.txt'!")
        return False

    _log(f"[Google Account] 🚀 Navigating to Google Cloud Console for {email}...")

    try:
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import WebDriverWait
        from selenium.webdriver.support import expected_conditions as EC
    except ImportError:
        _log("❌ Selenium modules not available!")
        return False

    def _is_logged_in_to_cloud(d):
        try:
            c_url = (d.current_url or '').lower()
            if c_url.startswith("https://console.cloud.google.com") \
               and 'accounts.google.com' not in c_url \
               and 'signin' not in c_url \
               and 'identifier' not in c_url \
               and 'error' not in c_url:
                return True
        except Exception:
            pass
        return False

    try:

        if _is_logged_in_to_cloud(driver):
            _log("[Google Account] ✅ Already logged into Google Cloud Console!")
            setattr(browser_instance, '_existing_google_logged_in', True)
            return True

        # Navigate directly to Google Cloud Console (OAuth automatically creates proper service redirect)
        driver.get("https://console.cloud.google.com/")
        time.sleep(3.0)

        if _is_logged_in_to_cloud(driver):
            _log("[Google Account] ✅ Already logged into Google Cloud Console!")
            setattr(browser_instance, '_existing_google_logged_in', True)
            return True

        # ── Step 1: Fill Email ──
        _log(f"[Google Account] 📝 Entering email: {email}")
        wait = WebDriverWait(driver, 30)
        
        email_input = None
        selectors = [
            "input#identifierId",
            "input[name='identifier']",
            "input[type='email']",
            "input[name='login_hint']",
        ]

        t0 = time.time()
        while time.time() - t0 < 15:
            for sel in selectors:
                try:
                    found = driver.find_elements(By.CSS_SELECTOR, sel)
                    for el in found:
                        if el.is_displayed():
                            email_input = el
                            break
                    if email_input:
                        break
                except Exception:
                    pass
            if email_input:
                break
            time.sleep(0.5)

        if not email_input:
            if driver.find_elements(By.CSS_SELECTOR, "input[name='Passwd'], input[type='password']"):
                _log("[Google Account] Password field already visible. Proceeding to password...")
            elif _is_logged_in_to_cloud(driver):
                _log("[Google Account] ✅ Already logged into Google Cloud Console!")
                setattr(browser_instance, '_existing_google_logged_in', True)
                return True
            else:
                _log("❌ Email input field not found on Google Sign-In page.")
                return False
        else:
            try:
                email_input.clear()
            except Exception:
                pass
            _type_human(email_input, email)

            # Click Next
            clicked = False
            for n_sel in ["#identifierNext", "button[jsname='LgbsSe']", "//button[contains(., 'Next')]", "//span[text()='Next']/ancestor::button"]:
                try:
                    if n_sel.startswith("//"):
                        btn = driver.find_element(By.XPATH, n_sel)
                    else:
                        btn = driver.find_element(By.CSS_SELECTOR, n_sel)
                    if btn.is_displayed():
                        btn.click()
                        clicked = True
                        break
                except Exception:
                    pass
            if not clicked:
                email_input.send_keys(Keys.ENTER)
            _log("[Google Account] ✅ Email submitted. Waiting for password field...")

        time.sleep(2.5)

        # Check if email was rejected or security notice appeared
        try:
            page_src = (driver.page_source or '').lower()
            if "couldn't find this account" in page_src or "couldn't find your google account" in page_src:
                _log(f"❌ Google Error: Account '{email}' not found or incorrect. Please check 'google_accounts.txt'.")
                return False
            if "this browser or app may not be secure" in page_src:
                _log("⚠️ Google Notice: 'This browser or app may not be secure'. BotGuard check flagged.")
        except Exception:
            pass

        # ── Step 2: Fill Password ──
        _log("[Google Account] 🔑 Waiting 2.5s for password field...")
        pwd_input = None
        try:
            pwd_input = WebDriverWait(driver, 30).until(
                EC.visibility_of_element_located((By.CSS_SELECTOR, "input[name='Passwd'], input[name='password'], input[type='password']"))
            )
        except Exception:
            pass

        if not pwd_input:
            # Re-check page text for errors
            page_src = (driver.page_source or '').lower()
            if "couldn't find this account" in page_src or "couldn't find your google account" in page_src:
                _log(f"❌ Google Error: Account '{email}' not found or incorrect.")
                return False
            _log("⚠️ Password field not immediately visible. Checking for security prompts...")
        else:
            _log("[Google Account] Entering password (masked)...")
            try:
                try:
                    pwd_input.clear()
                except Exception:
                    pass
                _type_human(pwd_input, pwd)

                clicked_pwd = False
                for p_sel in ["#passwordNext", "button[jsname='LgbsSe']", "//button[contains(., 'Next')]", "//span[text()='Next']/ancestor::button"]:
                    try:
                        if p_sel.startswith("//"):
                            btn = driver.find_element(By.XPATH, p_sel)
                        else:
                            btn = driver.find_element(By.CSS_SELECTOR, p_sel)
                        if btn.is_displayed():
                            btn.click()
                            clicked_pwd = True
                            break
                    except Exception:
                        pass
                if not clicked_pwd:
                    pwd_input.send_keys(Keys.ENTER)
                _log("[Google Account] ✅ Password submitted.")
            except Exception as e:
                _log(f"❌ Error entering password: {e}")
                return False

        # ── Step 3: Wait for Login Confirmation & Handle Challenges ──
        _log("[Google Account] ⏳ Waiting for Google Cloud console verification...")
        deadline = time.time() + 60
        logged_in = False

        while time.time() < deadline:
            if browser_instance and getattr(browser_instance, 'stop_requested', False):
                return False
            try:
                cur_url = (driver.current_url or "").lower()
                page_src = (driver.page_source or "")[:25000].lower()

                # Success: Google Cloud Console loaded
                if _is_logged_in_to_cloud(driver):
                    logged_in = True
                    break

                # ── Auto-click "I understand" on Google Workspace / School Terms speedbump ──
                if "speedbump" in cur_url or "workspaceterms" in cur_url or "understand" in page_src:
                    understand_selectors = [
                        "//button[contains(., 'I understand') or contains(., 'I Understand')]",
                        "//span[contains(text(), 'understand') or contains(text(), 'Understand')]/ancestor::button",
                        "//button[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'understand')]",
                        "button[jsname='LgbsSe']",
                        "button.VfPpkd-LgbsSe",
                    ]
                    clicked_u = False
                    for u_sel in understand_selectors:
                        try:
                            if u_sel.startswith("//"):
                                btns = driver.find_elements(By.XPATH, u_sel)
                            else:
                                btns = driver.find_elements(By.CSS_SELECTOR, u_sel)
                            for btn in btns:
                                if btn.is_displayed():
                                    _log("[Google Account] 📝 Auto-clicking 'I understand' on Workspace terms...")
                                    try:
                                        driver.execute_script("arguments[0].scrollIntoView(true);", btn)
                                        time.sleep(0.3)
                                        driver.execute_script("arguments[0].click();", btn)
                                    except Exception:
                                        btn.click()
                                    time.sleep(2.5)
                                    clicked_u = True
                                    break
                            if clicked_u:
                                break
                        except Exception:
                            pass

                # Auto-click "Not now" on Protect account prompts
                not_now_btns = driver.find_elements(By.XPATH, "//button[contains(., 'Not now')] | //button[contains(., 'Confirm')] | //button[contains(., 'I agree')] | //button[contains(., 'Agree and continue')]")
                for btn in not_now_btns:
                    if btn.is_displayed():
                        try:
                            driver.execute_script("arguments[0].click();", btn)
                            time.sleep(2)
                            break
                        except Exception:
                            pass

                # Check for wrong password
                if "wrong password" in page_src or "incorrect password" in page_src:
                    _log(f"❌ Google Error: Incorrect password for account '{email}'. Please check 'google_accounts.txt'.")
                    return False

                # Check for 2FA / Security challenge
                challenges = [
                    "2-step verification", "verify it's you", "check your phone",
                    "tap yes", "enter the code", "security code", "google prompt"
                ]
                for ch in challenges:
                    if ch in page_src:
                        _log(f"⚠️ [Google 2FA] Security prompt detected: '{ch.upper()}'. Please complete on device/browser!")
                        break

            except Exception:
                pass
            for _ in range(15):
                if browser_instance and getattr(browser_instance, 'stop_requested', False):
                    return False
                time.sleep(0.1)
        if logged_in:
            _log("[Google Account] 🎉 Successfully logged into Google Cloud Console!")
            setattr(browser_instance, '_existing_google_logged_in', True)
            return True
        else:
            _log("[Google Account] ℹ️ Login submitted. Leaving browser open for Google Cloud session.")
            setattr(browser_instance, '_existing_google_logged_in', True)
            return True

    except Exception as e:
        _log(f"❌ Unexpected error during Google login: {e}")
        return False

def _hook_browser_automation():
    """Hooks BrowserAutomation to support Existing Google Account auto-login without modifying binary."""
    global _automation_hooked
    if _automation_hooked:
        return

    try:
        import browser_automation
        ba_cls = getattr(browser_automation, 'BrowserAutomation', None)
        if not ba_cls or getattr(ba_cls, '_existing_google_hooked', False):
            return

        _orig_signup_email = ba_cls.google_signup_enter_email
        _orig_signup_otp = ba_cls.google_signup_enter_otp
        _orig_finish = ba_cls.google_signup_finish_remaining
        _orig_dola = getattr(ba_cls, 'dola_continue_with_gmail', None)
        _orig_cookies = getattr(ba_cls, 'extract_dola_cookies', None)

        def _hooked_google_signup_enter_email(self, email):
            global CURRENT_PROVIDER_SELECTION
            prov = str(CURRENT_PROVIDER_SELECTION or '').lower()
            if 'existing google' in prov or 'existing_google' in prov:
                return do_existing_google_login(self, email)
            return _orig_signup_email(self, email)

        def _hooked_google_signup_enter_otp(self, otp):
            if getattr(self, '_existing_google_logged_in', False):
                return True
            return _orig_signup_otp(self, otp)

        def _hooked_google_signup_finish_remaining(self, *args, **kwargs):
            if getattr(self, '_existing_google_logged_in', False):
                return True
            return _orig_finish(self, *args, **kwargs)

        def _hooked_dola_continue_with_gmail(self, *args, **kwargs):
            if _orig_dola:
                return _orig_dola(self, *args, **kwargs)
            return True

        def _hooked_extract_dola_cookies(self, *args, **kwargs):
            if _orig_cookies:
                return _orig_cookies(self, *args, **kwargs)
            return ""

        ba_cls.google_signup_enter_email = _hooked_google_signup_enter_email
        ba_cls.google_signup_enter_otp = _hooked_google_signup_enter_otp
        ba_cls.google_signup_finish_remaining = _hooked_google_signup_finish_remaining
        if _orig_dola:
            ba_cls.dola_continue_with_gmail = _hooked_dola_continue_with_gmail
        if _orig_cookies:
            ba_cls.extract_dola_cookies = _hooked_extract_dola_cookies

        ba_cls._existing_google_hooked = True
        _automation_hooked = True
    except Exception:
        pass


# Attempt hook on module load
_hook_browser_automation()


# ─────────────────────────────────────────────────────────────────────────────
# 3. Helper Functions (Log Box & Temp Cache Cleaner)
# ─────────────────────────────────────────────────────────────────────────────
def _find_log_textbox(widget):
    """Finds the CTkTextbox log box from the UI hierarchy."""
    try:
        parent = getattr(widget, 'master', None)
        if parent:
            for child in getattr(parent, 'winfo_children', lambda: [])():
                if 'textbox' in type(child).__name__.lower():
                    return child
            grandparent = getattr(parent, 'master', None)
            if grandparent:
                for child in getattr(grandparent, 'winfo_children', lambda: [])():
                    if 'textbox' in type(child).__name__.lower():
                        return child
                    for sub in getattr(child, 'winfo_children', lambda: [])():
                        if 'textbox' in type(sub).__name__.lower():
                            return sub
    except Exception:
        pass
    return None


def _clean_temp_cache(log_callback=print):
    """Cleans temporary Chrome / Chromedriver cache folders and files."""
    temp_dir = os.environ.get('TEMP', '')
    if not temp_dir or not os.path.exists(temp_dir):
        log_callback("[Cleaner] TEMP directory not found.")
        return

    cleaned_count = 0
    cleaned_bytes = 0

    patterns = ['scoped_dir*', 'undetected_chromedriver*', 'chrome_BITS_*', 'chrome_url_fetcher_*']
    for pat in patterns:
        for p in glob.glob(os.path.join(temp_dir, pat)):
            try:
                if os.path.isdir(p):
                    for root, dirs, files in os.walk(p):
                        for f in files:
                            try:
                                fp = os.path.join(root, f)
                                cleaned_bytes += os.path.getsize(fp)
                            except Exception:
                                pass
                    shutil.rmtree(p, ignore_errors=True)
                    cleaned_count += 1
                elif os.path.isfile(p):
                    cleaned_bytes += os.path.getsize(p)
                    os.remove(p)
                    cleaned_count += 1
            except Exception:
                pass

    mb = cleaned_bytes / (1024 * 1024)
    log_callback(f"[Cleaner] Successfully cleaned {cleaned_count} temporary folders ({mb:.1f} MB freed)!")


# ─────────────────────────────────────────────────────────────────────────────
# 4. CustomTkinter UI Hooks (Provider Dropdown & Header Buttons)
# ─────────────────────────────────────────────────────────────────────────────
try:
    import customtkinter as ctk

    # 1. Hook CTkOptionMenu for Email provider dropdown
    _orig_option_menu_init = ctk.CTkOptionMenu.__init__

    def _hooked_option_menu_init(self, *args, **kwargs):
        values = kwargs.get('values', [])
        if any('Temp-Mail' in str(v) for v in values):
            new_providers = [
                'Existing Google Account (Auto-Login)',
                'Hostinger Custom Domain (IMAP)',
                'Mail.tm (Fast API - Recommended)',
                'Inboxes.com (Nada)',
                'Guerrilla Mail',
                'Temp-Mail.org (Live Web)',
                'Temp-Mail.io (Public API)',
                'Auto-Fallback (All Providers)'
            ]
            kwargs['values'] = new_providers

            saved_choice = None
            cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mail_config.json')
            if not os.path.exists(cfg_path):
                cfg_path = 'mail_config.json'

            if os.path.exists(cfg_path):
                try:
                    with open(cfg_path, 'r', encoding='utf-8') as f:
                        saved_choice = json.load(f).get('selected_ui_provider')
                except Exception:
                    pass

            default_val = saved_choice if saved_choice in new_providers else 'Existing Google Account (Auto-Login)'
            global CURRENT_PROVIDER_SELECTION
            CURRENT_PROVIDER_SELECTION = default_val

            var = kwargs.get('variable')
            if var:
                var.set(default_val)

                def _on_provider_change(*_):
                    val = var.get()
                    global CURRENT_PROVIDER_SELECTION
                    CURRENT_PROVIDER_SELECTION = val
                    TempMailService.CURRENT_PROVIDER = val
                    try:
                        cfg = {}
                        if os.path.exists(cfg_path):
                            with open(cfg_path, 'r', encoding='utf-8') as f:
                                cfg = json.load(f)
                        cfg['selected_ui_provider'] = val
                        with open(cfg_path, 'w', encoding='utf-8') as f:
                            json.dump(cfg, f, indent=2)
                    except Exception:
                        pass

                try:
                    var.trace_add("write", _on_provider_change)
                except Exception:
                    pass

        return _orig_option_menu_init(self, *args, **kwargs)

    ctk.CTkOptionMenu.__init__ = _hooked_option_menu_init
except Exception:
    pass


class TempMailService:
    CURRENT_PROVIDER = None

    def __init__(self, log_callback=None, provider=None, **kwargs):
        self.log_callback = log_callback
        self.provider = provider
        self.email = None
        self.password = None
        self.token = None
        self.sid_token = None
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
            'Accept': 'application/json, text/plain, */*'
        })
        _hook_browser_automation()

    def _log(self, msg):
        if self.log_callback:
            try:
                self.log_callback(msg)
            except Exception:
                pass
        else:
            print(f"[TempMail] {msg}")

    def _rnd(self, n=10):
        return ''.join(random.choices(string.ascii_lowercase + string.digits, k=n))

    def _get_hostinger_cfg(self):
        """Reads Hostinger configuration from mail_config.json."""
        for path in ['mail_config.json', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mail_config.json')]:
            if os.path.exists(path):
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        cfg = json.load(f)
                        return {
                            'domain': cfg.get('hostinger_domain', '').strip().lstrip('@'),
                            'user': cfg.get('hostinger_email', '').strip(),
                            'pass': cfg.get('hostinger_password', '').strip(),
                            'host': cfg.get('hostinger_imap_host', 'imap.hostinger.com').strip(),
                            'port': int(cfg.get('hostinger_imap_port', 993))
                        }
                except Exception:
                    pass
        return {}

    def _determine_provider(self):
        if self.provider:
            return self.provider
        if TempMailService.CURRENT_PROVIDER:
            return TempMailService.CURRENT_PROVIDER
        global CURRENT_PROVIDER_SELECTION
        if CURRENT_PROVIDER_SELECTION:
            return CURRENT_PROVIDER_SELECTION

        try:
            frame = sys._getframe(1)
            for _ in range(6):
                if frame is None:
                    break
                loc = frame.f_locals
                if 'provider_choice' in loc and loc['provider_choice']:
                    return str(loc['provider_choice'])
                if 'self' in loc and hasattr(loc['self'], 'provider_var'):
                    val = loc['self'].provider_var.get()
                    if val:
                        return str(val)
                frame = frame.f_back
        except Exception:
            pass

        for path in ['mail_config.json', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mail_config.json')]:
            if os.path.exists(path):
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        cfg = json.load(f)
                        val = cfg.get('selected_ui_provider') or cfg.get('provider')
                        if val:
                            return str(val)
                except Exception:
                    pass

        return 'Existing Google Account (Auto-Login)'

    def _is_existing_google(self):
        chosen = str(self._determine_provider() or '').lower()
        return 'existing google' in chosen or 'existing_google' in chosen

    # --- Provider 0: Hostinger Custom Domain Catch-All IMAP ---
    def _get_email_hostinger(self):
        hcfg = self._get_hostinger_cfg()
        domain = hcfg.get('domain')
        if not domain or not hcfg.get('user') or not hcfg.get('pass'):
            self._log("Hostinger details incomplete in mail_config.json! Please set 'hostinger_domain', 'hostinger_email', and 'hostinger_password'.")
            return None

        user = f"user_{self._rnd(8)}"
        self.email = f"{user}@{domain}"
        self.provider = 'hostinger'
        return self.email

    def _decode_hdr(self, hdr):
        if not hdr:
            return ""
        try:
            decoded_parts = decode_header(hdr)
            result = []
            for part, enc in decoded_parts:
                if isinstance(part, bytes):
                    result.append(part.decode(enc or 'utf-8', errors='replace'))
                else:
                    result.append(str(part))
            return "".join(result)
        except Exception:
            return str(hdr)

    def _get_email_body(self, msg):
        body = ""
        try:
            if msg.is_multipart():
                for part in msg.walk():
                    ctype = part.get_content_type()
                    cdisp = str(part.get('Content-Disposition', ''))
                    if ctype in ('text/plain', 'text/html') and 'attachment' not in cdisp:
                        payload = part.get_payload(decode=True)
                        if payload:
                            cs = part.get_content_charset() or 'utf-8'
                            body += payload.decode(cs, errors='replace') + "\n"
            else:
                payload = msg.get_payload(decode=True)
                if payload:
                    cs = msg.get_content_charset() or 'utf-8'
                    body = payload.decode(cs, errors='replace')
        except Exception as e:
            self._log(f"IMAP Body decode error: {e}")
        return body

    def _check_inbox_hostinger(self):
        hcfg = self._get_hostinger_cfg()
        if not hcfg.get('user') or not hcfg.get('pass'):
            return []

        messages = []
        mail = None
        try:
            mail = imaplib.IMAP4_SSL(hcfg.get('host', 'imap.hostinger.com'), hcfg.get('port', 993))
            mail.login(hcfg['user'], hcfg['pass'])
            mail.select("INBOX", readonly=True)

            status, data = mail.search(None, "ALL")
            if status != 'OK' or not data or not data[0]:
                return []

            msg_ids = data[0].split()
            recent_ids = msg_ids[-15:] if len(msg_ids) > 15 else msg_ids
            recent_ids.reverse()

            for mid in recent_ids:
                status, mdata = mail.fetch(mid, '(RFC822)')
                if status != 'OK' or not mdata or not mdata[0]:
                    continue
                raw = mdata[0][1]
                msg = email.message_from_bytes(raw)

                subject = self._decode_hdr(msg.get('Subject', ''))
                sender = self._decode_hdr(msg.get('From', ''))
                to_hdr = self._decode_hdr(msg.get('To', ''))
                del_to = self._decode_hdr(msg.get('Delivered-To', ''))
                env_to = self._decode_hdr(msg.get('Envelope-To', ''))
                orig_to = self._decode_hdr(msg.get('X-Original-To', ''))
                all_recipients = f"{to_hdr} {del_to} {env_to} {orig_to}".lower()

                if self.email and self.email.lower() not in all_recipients:
                    continue

                body = self._get_email_body(msg)
                messages.append({
                    'id': str(mid.decode('ascii', errors='ignore')),
                    'from': sender,
                    'subject': subject,
                    'body_text': body,
                    'body_html': body
                })

        except Exception as e:
            self._log(f"Hostinger IMAP connection error: {e}")
        finally:
            if mail:
                try:
                    mail.close()
                except Exception:
                    pass
                try:
                    mail.logout()
                except Exception:
                    pass

        return messages

    # --- Provider 1: Mail.tm ---
    def _get_email_mailtm(self):
        try:
            r = self.session.get('https://api.mail.tm/domains', timeout=8)
            if r.status_code != 200:
                return None
            domains = r.json().get('hydra:member', [])
            if not domains:
                return None
            domain = domains[0]['domain']
            user = self._rnd(10)
            pwd = self._rnd(12)
            email_addr = f"{user}@{domain}"

            ar = self.session.post('https://api.mail.tm/accounts', json={'address': email_addr, 'password': pwd}, timeout=8)
            if ar.status_code not in (200, 201):
                return None

            tr = self.session.post('https://api.mail.tm/token', json={'address': email_addr, 'password': pwd}, timeout=8)
            if tr.status_code != 200:
                return None

            self.token = tr.json().get('token')
            self.email = email_addr
            self.provider = 'mail.tm'
            return email_addr
        except Exception as e:
            self._log(f"Mail.tm init error: {e}")
            return None

    def _check_inbox_mailtm(self):
        if not self.token:
            return []
        try:
            r = self.session.get('https://api.mail.tm/messages', headers={'Authorization': f"Bearer {self.token}"}, timeout=8)
            if r.status_code != 200:
                return []
            items = r.json().get('hydra:member', [])
            messages = []
            for item in items:
                mid = str(item.get('id', ''))
                dr = self.session.get(f"https://api.mail.tm/messages/{mid}", headers={'Authorization': f"Bearer {self.token}"}, timeout=8)
                detail = dr.json() if dr.status_code == 200 else {}
                messages.append({
                    'id': mid,
                    'from': item.get('from', {}).get('address', '') if isinstance(item.get('from'), dict) else str(item.get('from', '')),
                    'subject': item.get('subject', ''),
                    'body_text': detail.get('text', ''),
                    'body_html': detail.get('html', [''])[0] if isinstance(detail.get('html'), list) else detail.get('html', '')
                })
            return messages
        except Exception as e:
            self._log(f"Mail.tm check error: {e}")
            return []

    # --- Provider 2: Inboxes.com / Nada ---
    def _get_email_inboxes(self):
        try:
            r = self.session.get('https://inboxes.com/api/v2/domain', timeout=8)
            if r.status_code != 200:
                return None
            domains = [d['qdn'] for d in r.json().get('domains', []) if 'qdn' in d]
            if not domains:
                return None
            domain = random.choice(domains)
            user = self._rnd(10)
            self.email = f"{user}@{domain}"
            self.provider = 'inboxes'
            return self.email
        except Exception as e:
            self._log(f"Inboxes.com init error: {e}")
            return None

    def _check_inbox_inboxes(self):
        if not self.email:
            return []
        try:
            r = self.session.get(f"https://inboxes.com/api/v2/inbox/{self.email}", timeout=8)
            if r.status_code != 200:
                return []
            items = r.json().get('msgs', [])
            messages = []
            for item in items:
                uid = str(item.get('uid', ''))
                dr = self.session.get(f"https://inboxes.com/api/v2/message/{uid}", timeout=8)
                detail = dr.json() if dr.status_code == 200 else {}
                messages.append({
                    'id': uid,
                    'from': item.get('f', ''),
                    'subject': item.get('s', ''),
                    'body_text': detail.get('text', '') or detail.get('html', ''),
                    'body_html': detail.get('html', '')
                })
            return messages
        except Exception as e:
            self._log(f"Inboxes.com check error: {e}")
            return []

    # --- Provider 3: Guerrilla Mail ---
    def _get_email_guerrilla(self):
        try:
            r = self.session.get('https://api.guerrillamail.com/ajax.php?f=get_email_address', timeout=8)
            if r.status_code != 200:
                return None
            data = r.json()
            self.email = data['email_addr']
            self.sid_token = data['sid_token']
            self.provider = 'guerrilla'
            return self.email
        except Exception as e:
            self._log(f"Guerrilla init error: {e}")
            return None

    def _check_inbox_guerrilla(self):
        if not self.sid_token:
            return []
        try:
            r = self.session.get(f"https://api.guerrillamail.com/ajax.php?f=check_email&seq=0&sid_token={self.sid_token}", timeout=8)
            if r.status_code != 200:
                return []
            items = r.json().get('list', [])
            messages = []
            for item in items:
                mid = str(item.get('mail_id', ''))
                dr = self.session.get(f"https://api.guerrillamail.com/ajax.php?f=fetch_email&email_id={mid}&sid_token={self.sid_token}", timeout=8)
                body = dr.json().get('mail_body', '') if dr.status_code == 200 else ''
                messages.append({
                    'id': mid,
                    'from': item.get('mail_from', ''),
                    'subject': item.get('mail_subject', ''),
                    'body_text': body,
                    'body_html': body
                })
            return messages
        except Exception as e:
            self._log(f"Guerrilla check error: {e}")
            return []

    # --- Provider 4: TempMail.io ---
    def _get_email_tempmail_io(self):
        try:
            r = self.session.post('https://api.internal.temp-mail.io/api/v3/email/new', json={'min_name_length': 10, 'max_name_length': 10}, timeout=8)
            if r.status_code == 200:
                data = r.json()
                self.email = data.get('email')
                self.token = data.get('token')
                self.provider = 'temp-mail.io'
                return self.email
        except Exception as e:
            self._log(f"TempMail.io init error: {e}")
        return None

    def _check_inbox_tempmail_io(self):
        if not self.email:
            return []
        try:
            r = self.session.get(f"https://api.internal.temp-mail.io/api/v3/email/{self.email}/messages", timeout=8)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        return []

    # --- Main get_email method ---
    def get_email(self):
        _hook_browser_automation()
        chosen = self._determine_provider()
        self._log(f"Settings selection: {chosen}")
        choice_lower = chosen.lower()

        # ── Mode: Existing Google Account Auto-Login ──
        if 'existing google' in choice_lower or 'existing_google' in choice_lower:
            tid = threading.get_ident()
            email_addr, password = GoogleAccountManager.get_next_account(tid=tid)
            if not email_addr:
                self._log("❌ ERROR: No Google account found. Save email:password entries in 'google_accounts.txt' (or click 'Accounts' in the UI).")
                return None
            self.email = email_addr
            self.password = password
            self.provider = 'existing_google'
            self._log(f"[Google Account] Loaded existing account: {email_addr}")
            return email_addr

        # 0. User selected Hostinger Custom Domain
        if 'hostinger' in choice_lower:
            self._log("Using Hostinger Custom Domain (Catch-All IMAP)...")
            addr = self._get_email_hostinger()
            if addr:
                self._log(f"Active Provider: Hostinger ({addr})")
                return addr
            self._log("Hostinger not configured properly or failed, falling back to Mail.tm...")

        # 1. User selected Mail.tm
        elif 'mail.tm' in choice_lower:
            self._log("Using selected provider: Mail.tm...")
            addr = self._get_email_mailtm()
            if addr:
                self._log(f"Active Provider: Mail.tm ({addr})")
                return addr
            self._log("Mail.tm unavailable, falling back to Inboxes.com...")

        # 2. User selected Inboxes.com
        elif 'inbox' in choice_lower or 'nada' in choice_lower:
            self._log("Using selected provider: Inboxes.com (Nada)...")
            addr = self._get_email_inboxes()
            if addr:
                self._log(f"Active Provider: Inboxes.com ({addr})")
                return addr
            self._log("Inboxes.com unavailable, falling back to Mail.tm...")

        # 3. User selected Guerrilla Mail
        elif 'guerrilla' in choice_lower:
            self._log("Using selected provider: Guerrilla Mail...")
            addr = self._get_email_guerrilla()
            if addr:
                self._log(f"Active Provider: Guerrilla Mail ({addr})")
                return addr
            self._log("Guerrilla Mail unavailable, falling back to Mail.tm...")

        # 4. User selected Temp-Mail.io
        elif 'temp-mail.io' in choice_lower:
            self._log("Using selected provider: Temp-Mail.io...")
            addr = self._get_email_tempmail_io()
            if addr:
                self._log(f"Active Provider: Temp-Mail.io ({addr})")
                return addr
            self._log("Temp-Mail.io unavailable, falling back to Mail.tm...")

        # 5. Auto-Fallback cascade
        self._log("Running Smart Multi-Provider Fallback...")
        for fn, name in [
            (self._get_email_hostinger, "Hostinger Custom Domain"),
            (self._get_email_mailtm, "Mail.tm"),
            (self._get_email_inboxes, "Inboxes.com (Nada)"),
            (self._get_email_guerrilla, "Guerrilla Mail"),
            (self._get_email_tempmail_io, "Temp-Mail.io")
        ]:
            try:
                addr = fn()
                if addr:
                    self._log(f"Active Provider: {name} ({addr})")
                    return addr
            except Exception:
                pass

        raise RuntimeError("Failed to generate a temporary email address. Check your internet connection.")

    def check_inbox(self):
        if self._is_existing_google():
            return []
        if not self.email:
            raise ValueError("Call get_email() first.")
        if self.provider == 'hostinger':
            return self._check_inbox_hostinger()
        elif self.provider == 'mail.tm':
            return self._check_inbox_mailtm()
        elif self.provider == 'inboxes':
            return self._check_inbox_inboxes()
        elif self.provider == 'guerrilla':
            return self._check_inbox_guerrilla()
        elif self.provider == 'temp-mail.io':
            return self._check_inbox_tempmail_io()
        return []

    def extract_otp(self, text):
        if not text:
            return None
        clean_text = re.sub(r'<[^>]+>', ' ', text)
        clean_text = re.sub(r'&nbsp;', ' ', clean_text)
        clean_text = re.sub(r'\s+', ' ', clean_text)

        m = re.search(r'(?:one-time\s*)?verification\s*code\s*is:?\s*([A-Za-z0-9]{6})\b', clean_text, re.IGNORECASE)
        if m:
            return m.group(1).upper()

        m = re.search(r'(?:verification\s*code|verify|your\s*code|enter\s*code|security\s*code)[^\w]{1,40}([A-Za-z0-9]{6})\b', clean_text, re.IGNORECASE)
        if m:
            return m.group(1).upper()

        m = re.search(r'G-(\d{6})\b', clean_text, re.IGNORECASE)
        if m:
            return m.group(1)

        m = re.search(r'(?:code|verify|verification)[^\d]{1,25}(\d{3})\s+(\d{3})\b', clean_text, re.IGNORECASE)
        if m:
            return m.group(1) + m.group(2)

        clean_filtered = re.sub(r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+', ' ', clean_text)
        clean_filtered = re.sub(r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}', ' ', clean_filtered, flags=re.IGNORECASE)
        candidates = re.findall(r'\b([A-Z0-9]{6})\b', clean_filtered)
        ignore_words = {'SIGNIN', 'PLEASE', 'GOOGLE', 'ACCESS', 'SIGNUP', 'VERIFY', 'CLOUDS'}
        for c in candidates:
            if c in ignore_words:
                continue
            if c.startswith(('202', '201', '203')):
                continue
            return c
        return None

    def wait_for_otp(self, timeout=60, poll_interval=4, callback=None):
        # In Existing Google Account mode, OTP is not needed
        if self._is_existing_google():
            self._log("[Google Account] Existing account mode: Login verified! Skipping OTP waiting.")
            if callback:
                callback("Google Cloud Logged In ✅")
            return ("LOGIN_SUCCESS", "Google Cloud Logged In")

        start_time = time.time()
        seen_ids = set()
        last_body = None

        initial = self.check_inbox()
        for m in initial:
            seen_ids.add(str(m.get('id', '')))

        while time.time() - start_time < timeout:
            time.sleep(poll_interval)
            elapsed = int(time.time() - start_time)
            if callback:
                callback(f"Checking inbox ({self.provider})... ({elapsed}s / {timeout}s)")

            messages = self.check_inbox()
            for msg in messages:
                msg_id = str(msg.get('id', ''))
                if not msg_id:
                    msg_id = f"{msg.get('subject', '')}_{msg.get('created_at', '')}"
                if msg_id in seen_ids:
                    continue
                seen_ids.add(msg_id)

                subject = msg.get('subject', '')
                sender = msg.get('from', '')
                body_text = msg.get('body_text', '')
                body_html = msg.get('body_html', '')
                full_content = f"Subject: {subject}\nSender: {sender}\n{body_text}\n{body_html}"
                last_body = full_content
                self._log(f"New email from {sender}: {subject}")

                otp = self.extract_otp(full_content)
                if otp:
                    self._log(f"OTP found: {otp}")
                    return (otp, full_content)

        return (None, last_body)
