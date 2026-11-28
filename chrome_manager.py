"""
Chrome Profile Manager Module
Manages persistent Chrome profiles, cookies, and launching real Chrome browser.
Supports single and bulk profile management, filtering, and custom drive paths (D:, E:, F:, C:).
"""
import os
import sys
import json
import time
import shutil
import subprocess
import threading
from datetime import datetime


def find_default_chrome_binary():
    paths = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    ]
    for p in paths:
        if os.path.exists(p):
            return p
    which_chrome = shutil.which("chrome")
    if which_chrome:
        return which_chrome
    return r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def get_default_profiles_dir():
    for drive in ("D:\\", "E:\\", "F:\\", "C:\\"):
        if os.path.exists(drive):
            return os.path.join(drive, "Dola_Chrome_Profiles")
    return os.path.join(os.path.expanduser("~"), "Dola_Chrome_Profiles")


class ChromeProfileManager:
    def __init__(self, profiles_dir=None, chrome_binary=None):
        self._lock = threading.RLock()
        self.profiles_dir = os.path.abspath(profiles_dir or get_default_profiles_dir())
        self.chrome_binary = chrome_binary or find_default_chrome_binary()
        self._ensure_dir()
        self.profiles = []
        self._load_registry()

    def _ensure_dir(self):
        try:
            drive = os.path.splitdrive(self.profiles_dir)[0]
            if drive and not os.path.exists(drive + os.sep):
                self.profiles_dir = get_default_profiles_dir()
            os.makedirs(self.profiles_dir, exist_ok=True)
        except Exception as e:
            print(f"Error creating profiles directory: {e}")

    @property
    def registry_file(self):
        return os.path.join(self.profiles_dir, "profiles_registry.json")

    def set_profiles_dir(self, new_dir):
        with self._lock:
            self.profiles_dir = os.path.abspath(new_dir)
            self._ensure_dir()
            self._load_registry()

    def set_chrome_binary(self, binary_path):
        self.chrome_binary = binary_path

    def _load_registry(self):
        with self._lock:
            self.profiles = []
            if os.path.exists(self.registry_file):
                try:
                    with open(self.registry_file, "r", encoding="utf-8") as f:
                        self.profiles = json.load(f)
                except Exception as e:
                    print(f"Error reading registry: {e}")
                    self.profiles = []

            known_paths = {os.path.abspath(p.get("profile_path", "")) for p in self.profiles}
            discovered_count = 0
            if os.path.exists(self.profiles_dir):
                try:
                    for entry in os.scandir(self.profiles_dir):
                        if entry.is_dir() and entry.name.startswith("Profile_"):
                            full_path = os.path.abspath(entry.path)
                            if full_path not in known_paths:
                                parts = entry.name.split("_")
                                email = parts[2] if len(parts) >= 3 else "unknown"
                                next_id = max([p.get("id", 0) for p in self.profiles] + [0]) + 1
                                cookie_txt = os.path.join(full_path, "cookies.txt")
                                cookie_json = os.path.join(full_path, "cookies.json")
                                cookie_file = cookie_json if os.path.exists(cookie_json) else cookie_txt
                                has_cookies = os.path.exists(cookie_file)
                                created_time = datetime.fromtimestamp(entry.stat().st_ctime).strftime("%Y-%m-%d %H:%M:%S")
                                self.profiles.append({
                                    "id": next_id,
                                    "folder_name": entry.name,
                                    "email": email,
                                    "name": "Auto Discovered",
                                    "password": "—",
                                    "profile_path": full_path,
                                    "cookies_file": cookie_file if has_cookies else "",
                                    "has_cookies": has_cookies,
                                    "created_at": created_time,
                                    "status": "Ready (Cookies Saved)" if has_cookies else "Active",
                                })
                                discovered_count += 1
                except Exception as e:
                    print(f"Error auto-discovering profiles: {e}")

            if discovered_count > 0:
                self._save_registry()

    def _save_registry(self):
        with self._lock:
            temp_file = os.path.join(
                self.profiles_dir,
                f"profiles_registry.json.tmp_{os.getpid()}_{threading.get_ident()}_{int(time.time() * 1000)}",
            )
            try:
                with open(temp_file, "w", encoding="utf-8") as f:
                    json.dump(self.profiles, f, indent=2, ensure_ascii=False)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp_file, self.registry_file)
            except Exception as e:
                print(f"Error saving registry: {e}")
                if os.path.exists(temp_file):
                    try:
                        os.remove(temp_file)
                    except Exception:
                        pass

    def create_new_profile(self, email, name, password):
        with self._lock:
            self._ensure_dir()
            next_id = max([p.get("id", 0) for p in self.profiles] + [0]) + 1
            safe_email = "".join(c if (c.isalnum() or c in ".-_@") else "_" for c in email).replace("@", "_at_")
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            folder_name = f"Profile_{next_id:03d}_{safe_email}_{timestamp}"
            profile_path = os.path.join(self.profiles_dir, folder_name)
            os.makedirs(profile_path, exist_ok=True)
            created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            profile_data = {
                "id": next_id,
                "folder_name": folder_name,
                "email": email,
                "name": name,
                "password": password,
                "profile_path": profile_path,
                "cookies_file": "",
                "has_cookies": False,
                "created_at": created_at,
                "status": "Active",
            }
            self.profiles.append(profile_data)
            self._save_registry()
            return (profile_data, profile_path)

    @staticmethod
    def _matches_profile_id(p, profile_id):
        if profile_id is None or profile_id == "":
            return False
        pid = p.get("id")
        if pid == profile_id:
            return True
        if pid is not None and str(pid).strip() == str(profile_id).strip():
            return True
        path = p.get("profile_path")
        if path and path == profile_id:
            return True
        return False

    def get_profile_by_id(self, profile_id):
        with self._lock:
            for p in self.profiles:
                if self._matches_profile_id(p, profile_id):
                    return dict(p)
            return None

    def update_profile_cookies(self, profile_id, cookies_file_path):
        with self._lock:
            for p in self.profiles:
                if self._matches_profile_id(p, profile_id):
                    p["cookies_file"] = cookies_file_path
                    p["has_cookies"] = os.path.exists(cookies_file_path)
                    p["status"] = "Ready (Cookies Saved)"
                    self._save_registry()
                    return True
            return False

    def get_profiles(self, search_query="", filter_status="All"):
        with self._lock:
            profiles_snapshot = [dict(p) for p in self.profiles]

        results = []
        q = (search_query or "").strip().lower()
        for p in profiles_snapshot:
            if filter_status == "With Cookies" and not p.get("has_cookies"):
                continue
            if filter_status == "Without Cookies" and p.get("has_cookies"):
                continue
            if q:
                match = (
                    (q in str(p.get("id", "")).lower())
                    or (q in str(p.get("email", "")).lower())
                    or (q in str(p.get("name", "")).lower())
                    or (q in str(p.get("folder_name", "")).lower())
                )
                if not match:
                    continue
            results.append(p)
        return results

    def open_profile(self, profile_path, url="https://www.dola.com", geometry=None):
        if not os.path.exists(self.chrome_binary):
            raise FileNotFoundError(f"Chrome executable not found at: {self.chrome_binary}")
        if not os.path.exists(profile_path):
            os.makedirs(profile_path, exist_ok=True)

        from window_layout import apply_default_zoom
        apply_default_zoom(profile_path, 90)

        args = [
            self.chrome_binary,
            f"--user-data-dir={profile_path}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-default-apps",
            "--disable-blink-features=AutomationControlled",
            "--lang=en-US,en",
        ]
        if geometry:
            x, y, w, h = geometry
            args = args + [f"--window-position={x},{y}", f"--window-size={w},{h}"]
        args.append(url)

        creation_flags = 0
        if sys.platform == "win32":
            creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
        subprocess.Popen(args, creationflags=creation_flags, close_fds=True, shell=False)

    def open_bulk_profiles(self, profile_paths, url="https://www.dola.com", delay=1.0, callback=None):
        from window_layout import compute_layout

        def _worker():
            total = len(profile_paths)
            slots = compute_layout(total)
            for idx, ppath in enumerate(profile_paths, 1):
                try:
                    self.open_profile(ppath, url=url, geometry=slots[idx - 1])
                    if callback:
                        callback(f"Opened {idx}/{total}: {os.path.basename(ppath)}")
                    if idx < total and delay > 0:
                        time.sleep(delay)
                except Exception as e:
                    if callback:
                        callback(f"Error opening {ppath}: {e}")
            if callback:
                callback(f"Finished opening {total} Chrome profiles.")

        threading.Thread(target=_worker, daemon=True).start()

    def delete_profile(self, profile_id, delete_files=True):
        with self._lock:
            target_profile = None
            for p in self.profiles:
                if self._matches_profile_id(p, profile_id):
                    target_profile = p
                    break
            if not target_profile:
                return False
            profile_path = target_profile.get("profile_path", "")
            self.profiles.remove(target_profile)
            self._save_registry()

        if delete_files and profile_path and os.path.exists(profile_path):
            def _remove_readonly(func, path, exc_info):
                import stat
                try:
                    os.chmod(path, stat.S_IWRITE)
                    func(path)
                except Exception:
                    pass

            try:
                shutil.rmtree(profile_path, onerror=_remove_readonly)
            except Exception as e:
                print(f"Warning: could not fully delete folder {profile_path}: {e}")
        return True

    def delete_bulk_profiles(self, profile_ids, delete_files=True):
        count = 0
        for pid in list(profile_ids):
            if self.delete_profile(pid, delete_files=delete_files):
                count += 1
        return count

    def close_all_profile_chromes(self):
        import psutil
        root = os.path.normcase(os.path.abspath(self.profiles_dir))
        mains = []
        for proc in psutil.process_iter(["name", "cmdline"]):
            try:
                if (proc.info.get("name") or "").lower() != "chrome.exe":
                    continue
                args = proc.info.get("cmdline") or []
                if any(a.startswith("--type=") for a in args):
                    continue
                for a in args:
                    if a.startswith("--user-data-dir="):
                        path = os.path.normcase(os.path.abspath(a.split("=", 1)[1].strip('"')))
                        if path == root or path.startswith(root + os.sep):
                            mains.append(proc)
                        break
            except Exception:
                continue

        closed = 0
        for proc in mains:
            try:
                for child in proc.children(recursive=True):
                    try:
                        child.kill()
                    except Exception:
                        continue
                proc.kill()
                closed += 1
            except Exception:
                continue
        return closed

    def open_folder(self, path):
        if os.path.exists(path):
            if sys.platform == "win32":
                os.startfile(path)
            else:
                subprocess.Popen(["xdg-open", path])
