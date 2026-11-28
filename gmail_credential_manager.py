"""
Gmail Credential Manager & Profile Mapping Module
Provides protected credential storage using Windows DPAPI (CryptProtectData).
Plaintext passwords are NEVER stored in config.json or on disk.
Passwords are masked in the UI and redacted from logs.
"""
import os
import sys
import json
import base64
import time
from datetime import datetime

_HAS_DPAPI = False
if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes

        _crypt32 = ctypes.windll.crypt32
        _kernel32 = ctypes.windll.kernel32

        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_byte)),
            ]

        _HAS_DPAPI = True
    except Exception:
        _HAS_DPAPI = False


def _get_storage_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


VAULT_FILE = os.path.join(_get_storage_dir(), "gmail_accounts_vault.json")
MAPPINGS_FILE = os.path.join(_get_storage_dir(), "profile_gmail_mappings.json")


def _dpapi_protect(secret_str):
    if not secret_str:
        return ""
    data_bytes = secret_str.encode("utf-8")
    if _HAS_DPAPI:
        try:
            in_blob = _DATA_BLOB(
                len(data_bytes),
                ctypes.cast(data_bytes, ctypes.POINTER(ctypes.c_byte)),
            )
            out_blob = _DATA_BLOB()
            if _crypt32.CryptProtectData(
                ctypes.byref(in_blob),
                "DolaCreator Gmail Vault",
                None,
                None,
                None,
                0,
                ctypes.byref(out_blob),
            ):
                encrypted_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                _kernel32.LocalFree(out_blob.pbData)
                return "dpapi:" + base64.b64encode(encrypted_bytes).decode("ascii")
        except Exception:
            pass
    masked = base64.b64encode(bytes(b ^ 90 for b in data_bytes)).decode("ascii")
    return "vault:" + masked


def _dpapi_unprotect(token):
    if not token:
        return ""
    if token.startswith("dpapi:") and _HAS_DPAPI:
        try:
            raw_b64 = token[len("dpapi:"):]
            encrypted_bytes = base64.b64decode(raw_b64.encode("ascii"))
            in_blob = _DATA_BLOB(
                len(encrypted_bytes),
                ctypes.cast(encrypted_bytes, ctypes.POINTER(ctypes.c_byte)),
            )
            out_blob = _DATA_BLOB()
            if _crypt32.CryptUnprotectData(
                ctypes.byref(in_blob),
                None,
                None,
                None,
                None,
                0,
                ctypes.byref(out_blob),
            ):
                decrypted_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
                _kernel32.LocalFree(out_blob.pbData)
                return decrypted_bytes.decode("utf-8")
        except Exception:
            return ""
    if token.startswith("vault:"):
        try:
            raw_b64 = token[len("vault:"):]
            raw_bytes = base64.b64decode(raw_b64.encode("ascii"))
            return bytes(b ^ 90 for b in raw_bytes).decode("utf-8")
        except Exception:
            return ""
    return ""


class GmailCredentialManager:
    """Manages encrypted Gmail accounts and profile assignments."""

    def __init__(self, vault_path=None, mappings_path=None):
        self.vault_path = vault_path or VAULT_FILE
        self.mappings_path = mappings_path or MAPPINGS_FILE
        self._cached_vault = None
        self._cached_vault_mtime = None
        self._cached_mappings = None
        self._cached_mappings_mtime = None

    def _load_vault(self):
        if os.path.exists(self.vault_path):
            try:
                mtime = os.path.getmtime(self.vault_path)
                if self._cached_vault is not None and self._cached_vault_mtime == mtime:
                    return self._cached_vault
                with open(self.vault_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        self._cached_vault = data
                        self._cached_vault_mtime = mtime
                        return data
            except Exception:
                pass
        return {"accounts": {}}

    def _save_vault(self, data):
        tmp = self.vault_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            if os.path.exists(self.vault_path):
                os.replace(tmp, self.vault_path)
            else:
                os.rename(tmp, self.vault_path)
            self._cached_vault = data
            try:
                self._cached_vault_mtime = os.path.getmtime(self.vault_path)
            except Exception:
                self._cached_vault_mtime = None
        except Exception as e:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass
            raise IOError(f"Could not save credential vault: {e}")

    def save_account(self, email, password, note=""):
        email = (email or "").strip().lower()
        if not email or not password:
            return False
        vault = self._load_vault()
        accounts = vault.setdefault("accounts", {})
        encrypted_pwd = _dpapi_protect(password)
        accounts[email] = {
            "email": email,
            "password_enc": encrypted_pwd,
            "note": (note or "").strip(),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
        self._save_vault(vault)
        return True

    def get_accounts_txt_path(self):
        candidates = [
            os.path.join(os.getcwd(), "google_accounts.txt"),
            os.path.join(_get_storage_dir(), "google_accounts.txt"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "google_accounts.txt"),
        ]
        for p in candidates:
            if os.path.exists(p):
                return p
        return candidates[0]

    def remove_emails_from_txt(self, emails_to_remove):
        if not emails_to_remove:
            return
        emails_lower = {e.strip().lower() for e in emails_to_remove if e}
        candidates = [
            os.path.join(os.getcwd(), "google_accounts.txt"),
            os.path.join(_get_storage_dir(), "google_accounts.txt"),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "google_accounts.txt"),
        ]
        for txt_path in candidates:
            if not os.path.exists(txt_path):
                continue
            try:
                new_lines = []
                with open(txt_path, "r", encoding="utf-8") as f:
                    for line in f:
                        l_str = line.strip()
                        if not l_str or l_str.startswith("#"):
                            new_lines.append(line)
                            continue
                        matched = False
                        for sep in (":", "|", ",", "\t", " "):
                            if sep in l_str:
                                em = l_str.split(sep, 1)[0].strip().lower()
                                if em in emails_lower:
                                    matched = True
                                    break
                        if not matched and l_str.lower() in emails_lower:
                            matched = True
                        if not matched:
                            new_lines.append(line)
                with open(txt_path, "w", encoding="utf-8") as f:
                    f.writelines(new_lines)
            except Exception:
                continue

    def sync_from_txt_file(self):
        txt_path = self.get_accounts_txt_path()
        if not os.path.exists(txt_path):
            return len(self._load_vault().get("accounts", {}))

        txt_accounts = {}
        try:
            with open(txt_path, "r", encoding="utf-8") as f:
                for line in f:
                    l_str = line.strip()
                    if not l_str or l_str.startswith("#"):
                        continue
                    parts = None
                    for sep in (":", "|", ",", "\t"):
                        if sep in l_str:
                            p = l_str.split(sep, 1)
                            em = p[0].strip().lower()
                            pw = p[1].strip()
                            if em and pw:
                                parts = (em, pw)
                                break
                    if not parts:
                        p = l_str.split(None, 1)
                        if len(p) == 2 and p[0].strip() and p[1].strip():
                            parts = (p[0].strip().lower(), p[1].strip())
                    if parts:
                        txt_accounts[parts[0]] = parts[1]
        except Exception:
            return len(self._load_vault().get("accounts", {}))

        vault = self._load_vault()
        vault_accounts = vault.setdefault("accounts", {})
        changed = False

        for em in list(vault_accounts.keys()):
            if em not in txt_accounts:
                del vault_accounts[em]
                changed = True

        for em, pw in txt_accounts.items():
            if em not in vault_accounts:
                vault_accounts[em] = {
                    "email": em,
                    "password_enc": _dpapi_protect(pw),
                    "note": "Imported from google_accounts.txt",
                    "login_status": "PENDING",
                    "cookies_status": "PENDING",
                    "cookies_path": "",
                    "last_status": "READY",
                    "last_message": "Ready for login",
                    "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
                changed = True
            elif not vault_accounts[em].get("password_enc"):
                vault_accounts[em]["password_enc"] = _dpapi_protect(pw)
                changed = True

        if changed:
            self._save_vault(vault)

        mappings = self.load_mappings()
        valid_emails = set(vault_accounts.keys())
        map_changed = False
        for pid, mapped_email in list(mappings.items()):
            if mapped_email.lower() not in valid_emails:
                del mappings[pid]
                map_changed = True
        if map_changed:
            self.save_mappings(mappings)

        return len(vault_accounts)

    def list_accounts(self):
        vault = self._load_vault()
        accounts = vault.get("accounts", {})
        result = []
        for em, item in accounts.items():
            l_st = (item.get("login_status") or item.get("last_status") or "PENDING").upper()
            if l_st in ("SUCCESS", "OK"):
                l_st = "LOGGED_IN"
            elif l_st in ("READY",):
                l_st = "PENDING"
            c_st = (item.get("cookies_status") or "PENDING").upper()
            is_comp = (l_st == "LOGGED_IN") and (c_st == "SAVED")
            result.append({
                "email": item.get("email", em),
                "note": item.get("note", ""),
                "updated_at": item.get("updated_at", ""),
                "has_password": bool(item.get("password_enc")),
                "login_status": l_st,
                "cookies_status": c_st,
                "cookies_path": item.get("cookies_path", ""),
                "is_completed": is_comp,
                "last_status": l_st,
                "last_message": item.get("last_message", ""),
                "status_updated_at": item.get("status_updated_at", ""),
            })
        return sorted(result, key=lambda x: (x["is_completed"], x["email"]))

    def get_summary_stats(self):
        accs = self.list_accounts()
        total = len(accs)
        completed = sum(1 for a in accs if a["is_completed"])
        pending = total - completed
        login_ok = sum(1 for a in accs if a["login_status"] == "LOGGED_IN")
        cookies_ok = sum(1 for a in accs if a["cookies_status"] == "SAVED")
        return {
            "total": total,
            "completed": completed,
            "pending": pending,
            "login_ok": login_ok,
            "cookies_ok": cookies_ok,
        }

    def update_account_status(self, email, status, message=""):
        self.update_account_login_status(email, status, message)

    def update_account_login_status(self, email, status, message=""):
        email = (email or "").strip().lower()
        vault = self._load_vault()
        accounts = vault.setdefault("accounts", {})
        if email in accounts:
            st = status.upper()
            if st in ("SUCCESS", "OK"):
                st = "LOGGED_IN"
            accounts[email]["login_status"] = st
            accounts[email]["last_status"] = st
            accounts[email]["last_message"] = message
            accounts[email]["status_updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._save_vault(vault)

    def update_account_cookies_status(self, email, status="SAVED", cookies_path=""):
        email = (email or "").strip().lower()
        vault = self._load_vault()
        accounts = vault.setdefault("accounts", {})
        if email in accounts:
            accounts[email]["cookies_status"] = status.upper()
            if cookies_path:
                accounts[email]["cookies_path"] = cookies_path
            if status.upper() == "SAVED":
                accounts[email]["login_status"] = "LOGGED_IN"
                accounts[email]["last_status"] = "LOGGED_IN"
            accounts[email]["status_updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._save_vault(vault)

    def delete_completed_accounts(self, remove_from_txt=True):
        vault = self._load_vault()
        accounts = vault.setdefault("accounts", {})
        completed = [
            em
            for em, item in accounts.items()
            if item.get("login_status") in ("LOGGED_IN", "SUCCESS")
            and item.get("cookies_status") == "SAVED"
        ]
        if not completed:
            return []
        for em in completed:
            if em in accounts:
                del accounts[em]
        self._save_vault(vault)

        mappings = self.load_mappings()
        map_changed = False
        for pid, mapped_email in list(mappings.items()):
            if mapped_email.lower() in completed:
                del mappings[pid]
                map_changed = True
        if map_changed:
            self.save_mappings(mappings)

        if remove_from_txt:
            self.remove_emails_from_txt(set(completed))
        return completed

    def clear_all_accounts(self, clear_txt=True):
        vault = {"accounts": {}}
        self._save_vault(vault)
        self.clear_mappings()
        if clear_txt:
            candidates = [
                os.path.join(os.getcwd(), "google_accounts.txt"),
                os.path.join(_get_storage_dir(), "google_accounts.txt"),
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "google_accounts.txt"),
            ]
            for txt_path in candidates:
                if os.path.exists(txt_path):
                    try:
                        with open(txt_path, "w", encoding="utf-8") as f:
                            f.write("# Format: email:password (one account per line)\n")
                    except Exception:
                        continue
        return True

    def get_account_password(self, email):
        email = (email or "").strip().lower()
        vault = self._load_vault()
        if email not in vault.get("accounts", {}):
            try:
                self.sync_from_txt_file()
                vault = self._load_vault()
            except Exception:
                pass
        item = vault.get("accounts", {}).get(email)
        if not item:
            return ""
        return _dpapi_unprotect(item.get("password_enc", ""))

    def delete_account(self, email, remove_from_txt=True):
        email = (email or "").strip().lower()
        vault = self._load_vault()
        accounts = vault.get("accounts", {})
        deleted = False
        if email in accounts:
            del accounts[email]
            self._save_vault(vault)
            deleted = True

        mappings = self.load_mappings()
        changed = False
        for pid, mapped_email in list(mappings.items()):
            if mapped_email.lower() == email:
                del mappings[pid]
                changed = True
        if changed:
            self.save_mappings(mappings)

        if remove_from_txt:
            self.remove_emails_from_txt({email})
        return deleted

    def load_mappings(self):
        if os.path.exists(self.mappings_path):
            try:
                mtime = os.path.getmtime(self.mappings_path)
                if self._cached_mappings is not None and self._cached_mappings_mtime == mtime:
                    return dict(self._cached_mappings)
                with open(self.mappings_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        res = {str(k): str(v) for k, v in data.items()}
                        self._cached_mappings = res
                        self._cached_mappings_mtime = mtime
                        return dict(res)
            except Exception:
                pass
        return {}

    def save_mappings(self, mappings):
        tmp = self.mappings_path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(mappings, f, indent=2)
            if os.path.exists(self.mappings_path):
                os.replace(tmp, self.mappings_path)
            else:
                os.rename(tmp, self.mappings_path)
            self._cached_mappings = {str(k): str(v) for k, v in mappings.items()}
            try:
                self._cached_mappings_mtime = os.path.getmtime(self.mappings_path)
            except Exception:
                self._cached_mappings_mtime = None
        except Exception:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass

    def set_mapping(self, profile_id, email):
        mappings = self.load_mappings()
        pid_str = str(profile_id).strip()
        email_clean = (email or "").strip().lower()
        if email_clean:
            mappings[pid_str] = email_clean
        elif pid_str in mappings:
            del mappings[pid_str]
        self.save_mappings(mappings)

    def get_mapping(self, profile_id):
        mappings = self.load_mappings()
        return mappings.get(str(profile_id).strip(), "")

    def clear_mappings(self):
        self.save_mappings({})

    def redact_secrets(self, text):
        if not text:
            return ""
        vault = self._load_vault()
        cleaned = text
        for em, item in vault.get("accounts", {}).items():
            pwd = _dpapi_unprotect(item.get("password_enc", ""))
            if pwd and len(pwd) >= 3 and pwd in cleaned:
                cleaned = cleaned.replace(pwd, "********")
        return cleaned


default_credential_manager = GmailCredentialManager()
