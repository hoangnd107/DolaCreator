"""
Browser automation engine for Google Cloud signup, Dola.com login, and cookie extraction.
"""

import json
import os
import random
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from urllib.parse import urlparse

from selenium import webdriver
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    TimeoutException,
)
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.chrome.webdriver import WebDriver as ChromeDriver
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

_CHROMEDRIVER_LOCK = threading.Lock()


class BrowserAutomation:
    """
    Handles browser automation for:
    1. Google Cloud account signup with email + OTP
    2. Dola.com signup/login via "Continue with Google"
    3. Cookie extraction from dola.com
    """

    def __init__(
        self,
        headless=False,
        browser_name='chrome',
        chrome_binary=None,
        user_data_dir=None,
        window_width=880,
        window_height=680,
        incognito=False,
        log_callback=None,
        window_x=None,
        window_y=None,
        zoom_percent=90,
        initial_url=None,
    ):
        self.driver = None
        self.headless = headless
        self.browser_name = browser_name.lower()
        self.chrome_binary = chrome_binary
        self.user_data_dir = user_data_dir
        self.window_width = window_width
        self.window_height = window_height
        self.window_x = window_x
        self.window_y = window_y
        self.stop_requested = False
        self.email = None
        self.zoom_percent = zoom_percent
        self.incognito = incognito
        self.initial_url = initial_url
        self.log = log_callback or print
        self.temp_profile_dir = None
        self.chrome_process = None
        self.cdp_port = None
        self.last_launch_diagnostic = None

    def _ensure_chromedriver_patched(self):
        """Patch cached chromedriver binary to remove cdc_ markers when present."""
        try:
            cache_dir = os.path.expanduser('~/.cache/selenium')
            if not os.path.exists(cache_dir):
                return
            for root, _dirs, files in os.walk(cache_dir):
                for f in files:
                    if f.lower() == 'chromedriver.exe':
                        p = os.path.join(root, f)
                        try:
                            with open(p, 'rb') as fp:
                                content = fp.read()
                            if b'cdc_' in content:
                                new_content = content.replace(b'cdc_', b'app_')
                                with open(p, 'wb') as fp:
                                    fp.write(new_content)
                                self.log(f'Patched chromedriver anti-bot signature: {p}')
                        except Exception as e:
                            self.log(f'Notice: chromedriver signature check skipped: {e}')
        except Exception as e:
            self.log(f'Notice: cache scan skipped: {e}')

    def _apply_stealth_fingerprint(self):
        """Apply runtime anti-detection script via CDP and active document execution."""
        stealth_js = """
        (() => {
            // Ensure navigator.webdriver is false without breaking prototype descriptors
            try {
                if (navigator.webdriver) {
                    Object.defineProperty(navigator, 'webdriver', {
                        get: () => false,
                        configurable: true
                    });
                }
            } catch (e) {}

            // Clean selenium / cdc artifacts from window & document
            try {
                for (const key of Object.keys(window)) {
                    if (key.startsWith('cdc_') || key.startsWith('__webdriver_') || key.startsWith('__selenium_')) {
                        try { delete window[key]; } catch (e) {}
                    }
                }
                for (const key of Object.keys(document)) {
                    if (key.startsWith('cdc_') || key.startsWith('__webdriver_') || key.startsWith('__selenium_')) {
                        try { delete document[key]; } catch (e) {}
                    }
                }
            } catch (e) {}
        })();
        """
        try:
            self.driver.execute_cdp_cmd('Page.addScriptToEvaluateOnNewDocument', {'source': stealth_js})
            try:
                self.driver.execute_script(stealth_js)
            except Exception:
                pass
            self.log('[Stealth] Applied genuine Chrome anti-detection environment.')
        except Exception as e:
            self.log(f'Fingerprint script notice: {e}')

    def handle_cloudflare_challenge(self, timeout=15):
        """Wait for and attempt to click Cloudflare Turnstile challenge checkboxes."""
        if not self.driver:
            return True
        start_time = time.time()
        detected = False
        while (time.time() - start_time) < timeout:
            try:
                title = (self.driver.title or '').lower()
                cur_url = (self.driver.current_url or '').lower()
                page_source = (self.driver.page_source or '')[:10000].lower()
                is_cf = (
                    ('just a moment' in title)
                    or ('attention required' in title)
                    or ('challenge' in cur_url)
                    or ('cf-turnstile' in page_source)
                    or ('challenges.cloudflare.com' in page_source)
                    or ('verify you are human' in page_source)
                )
                if not is_cf:
                    if detected:
                        self.log('✅ Cloudflare challenge successfully passed!')
                    return True
                if not detected:
                    detected = True
                    self.log('🛡️ Cloudflare Challenge detected! Resolving automatically...')

                iframes = self.driver.find_elements(
                    By.CSS_SELECTOR,
                    "iframe[src*='challenges.cloudflare.com'], iframe[title*='Cloudflare']",
                )
                for ifr in iframes:
                    try:
                        self.driver.switch_to.frame(ifr)
                        cb = self.driver.find_elements(
                            By.CSS_SELECTOR,
                            "input[type='checkbox'], #cf-stage, .ctp-checkbox-label, div[role='checkbox']",
                        )
                        for c in cb:
                            if c.is_displayed():
                                self.log('Clicking Cloudflare verification checkbox...')
                                try:
                                    c.click()
                                except Exception:
                                    self.driver.execute_script('arguments[0].click();', c)
                                break
                        self.driver.switch_to.default_content()
                    except Exception:
                        self.driver.switch_to.default_content()
                time.sleep(1.5)
            except Exception:
                time.sleep(1.5)

        if detected:
            self.log('Cloudflare wait completed.')
        return True

    def start_browser(self):
        """Launch Chrome or Edge and attach Selenium WebDriver via CDP."""
        mode_str = ' (Incognito/InPrivate)' if self.incognito else ' (Standard Persistent Profile)'
        self.log(
            f'Starting {self.browser_name.upper()} browser{mode_str} '
            f'({self.window_width}x{self.window_height})...'
        )
        try:
            if self.browser_name == 'edge':
                options = EdgeOptions()
                if self.headless:
                    options.add_argument('--headless=new')
                if self.incognito:
                    options.add_argument('--inprivate')
                options.add_argument('--no-first-run')
                options.add_argument('--no-default-browser-check')
                options.add_argument('--disable-popup-blocking')
                options.add_argument(f'--window-size={self.window_width},{self.window_height}')
                if self.window_x is not None and self.window_y is not None:
                    options.add_argument(f'--window-position={self.window_x},{self.window_y}')
                options.add_argument('--lang=en-US,en')
                options.add_argument('--disable-blink-features=AutomationControlled')
                options.add_experimental_option('excludeSwitches', ['enable-automation'])
                options.add_experimental_option('useAutomationExtension', False)

                if self.user_data_dir:
                    profile_dir = self.user_data_dir
                    os.makedirs(profile_dir, exist_ok=True)
                else:
                    self.temp_profile_dir = tempfile.mkdtemp(prefix='dolacreator_edge_')
                    profile_dir = self.temp_profile_dir
                options.add_argument(f'--user-data-dir={profile_dir}')
                self.driver = webdriver.Edge(options=options)
                self._apply_stealth_fingerprint()
                self.driver.implicitly_wait(5)
                time.sleep(1)
                self.log('Microsoft Edge browser started successfully.')
                return

            if self.user_data_dir:
                profile_dir = self.user_data_dir
                os.makedirs(profile_dir, exist_ok=True)
            else:
                self.temp_profile_dir = tempfile.mkdtemp(prefix='dolacreator_chrome_')
                profile_dir = self.temp_profile_dir

            chrome_path = self.chrome_binary
            if not chrome_path:
                for p in (
                    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
                    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
                    os.path.expandvars('%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe'),
                ):
                    if os.path.exists(p):
                        chrome_path = p
                        break

            if not chrome_path or not os.path.exists(chrome_path):
                raise FileNotFoundError(f'Google Chrome executable not found at: {chrome_path}')

            if self.zoom_percent:
                from window_layout import apply_default_zoom
                apply_default_zoom(profile_dir, self.zoom_percent)

            self._ensure_chromedriver_patched()

            active_port_file = os.path.join(profile_dir, 'DevToolsActivePort')
            if os.path.exists(active_port_file):
                try:
                    os.remove(active_port_file)
                except Exception:
                    pass

            chrome_args = [
                chrome_path,
                f'--user-data-dir={profile_dir}',
                '--remote-debugging-port=0',
                '--no-first-run',
                '--no-default-browser-check',
                '--disable-popup-blocking',
                f'--window-size={self.window_width},{self.window_height}',
                '--lang=en-US,en',
                '--disable-blink-features=AutomationControlled',
                '--test-type',
                '--disable-background-timer-throttling',
                '--disable-backgrounding-occluded-windows',
                '--disable-renderer-backgrounding',
                '--disable-features=Translate,OptimizationHints,MediaRouter',
                '--disable-component-update',
                '--disable-sync',
                '--disable-default-apps',
                '--metrics-recording-only',
                '--no-crash-upload',
                '--disable-breakpad',
                '--disable-dev-shm-usage',
            ]
            if self.window_x is not None and self.window_y is not None:
                chrome_args.append(f'--window-position={self.window_x},{self.window_y}')
            if self.incognito:
                chrome_args.append('--incognito')

            launch_url = (
                self.initial_url
                or 'https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fconsole.cloud.google.com%2F'
            )
            chrome_args.append(launch_url)
            self.log(f'Starting profile: {os.path.basename(profile_dir)}')

            creation_flags = 0
            if sys.platform == 'win32':
                creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x4000

            self.chrome_process = subprocess.Popen(
                chrome_args,
                creationflags=creation_flags,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.log(f'Chrome process started (PID: {self.chrome_process.pid})')

            deadline = time.time() + 15
            port = None
            while time.time() < deadline:
                if self.chrome_process.poll() is not None:
                    raise RuntimeError(
                        f'Chrome process terminated prematurely with exit code {self.chrome_process.returncode}'
                    )
                if os.path.exists(active_port_file):
                    try:
                        with open(active_port_file, 'r', encoding='utf-8') as f:
                            lines = f.read().splitlines()
                        if lines and lines[0].strip().isdigit():
                            port = int(lines[0].strip())
                            break
                    except (OSError, ValueError):
                        pass
                time.sleep(0.25)

            if not port:
                raise TimeoutError(
                    f'Chrome DevToolsActivePort could not be read from {profile_dir} within 15 seconds'
                )

            self.cdp_port = port
            self.log(f'CDP ready (Port: {port})')

            target_deadline = time.time() + 6
            while time.time() < target_deadline:
                try:
                    req = urllib.request.urlopen(f'http://127.0.0.1:{port}/json', timeout=1)
                    targets = json.loads(req.read().decode())
                    if any(t.get('type') == 'page' for t in targets):
                        break
                except Exception:
                    pass
                time.sleep(0.2)

            attach_attempts = 3
            last_attach_err = None
            for attempt in range(1, attach_attempts + 1):
                try:
                    options = ChromeOptions()
                    options.page_load_strategy = 'eager'
                    options.add_experimental_option('debuggerAddress', f'127.0.0.1:{port}')
                    with _CHROMEDRIVER_LOCK:
                        self.driver = ChromeDriver(options=options)
                    self.driver.implicitly_wait(5)

                    win_deadline = time.time() + 6
                    handles = []
                    while time.time() < win_deadline:
                        try:
                            handles = self.driver.window_handles
                            if handles:
                                self.driver.switch_to.window(handles[0])
                                _ = self.driver.current_url
                                break
                        except Exception:
                            pass
                        time.sleep(0.2)

                    cur_url = 'about:blank'
                    try:
                        cur_url = self.driver.current_url
                    except Exception:
                        pass

                    self.log(f'WebDriver attached via port {port}')
                    self.log(f"Window handle found: {handles[-1] if handles else 'None'}")
                    self.log(f'Current URL = {cur_url}')
                    last_attach_err = None
                    break
                except Exception as ex:
                    last_attach_err = ex
                    if attempt < attach_attempts:
                        time.sleep(0.6)
                    else:
                        raise last_attach_err

            self._apply_stealth_fingerprint()
            self.log('Starting next workflow step')
            self.log(
                f'100% Real Google Chrome started with persistent profile & stealth fingerprint '
                f'(port {port}): {profile_dir}'
            )
        except Exception as e:
            import traceback

            tb_str = traceback.format_exc()
            cur_url = None
            win_handles = None
            if getattr(self, 'driver', None):
                try:
                    cur_url = self.driver.current_url
                except Exception:
                    pass
                try:
                    win_handles = self.driver.window_handles
                except Exception:
                    pass

            diag_info = {
                'exception_type': type(e).__name__,
                'exception_message': str(e),
                'traceback': tb_str,
                'chrome_process_pid': (
                    self.chrome_process.pid if getattr(self, 'chrome_process', None) else None
                ),
                'chrome_process_poll': (
                    self.chrome_process.poll() if getattr(self, 'chrome_process', None) else None
                ),
                'port': (
                    port
                    if ('port' in locals() and port)
                    else getattr(self, 'cdp_port', None)
                ),
                'active_port_file_exists': (
                    os.path.exists(active_port_file)
                    if ('active_port_file' in locals() and active_port_file)
                    else False
                ),
                'profile_dir': (
                    profile_dir if ('profile_dir' in locals() and profile_dir) else None
                ),
                'driver_initialized': bool(getattr(self, 'driver', None) is not None),
                'current_url': cur_url,
                'window_handles': win_handles,
            }
            self.last_launch_diagnostic = diag_info
            self.log('❌ [BROWSER LAUNCH/ATTACH DIAGNOSTICS]:')
            self.log(f"   Exception: {diag_info['exception_type']} — {diag_info['exception_message']}")
            self.log(
                f"   Chrome PID: {diag_info['chrome_process_pid']} | "
                f"Poll/ExitCode: {diag_info['chrome_process_poll']}"
            )
            self.log(
                f"   CDP Debugging Port: {diag_info['port']} "
                f"(File Exists: {diag_info['active_port_file_exists']})"
            )
            self.log(f"   Profile Directory: {diag_info['profile_dir']}")
            self.log(
                f"   Driver Status: {'INITIALIZED' if diag_info['driver_initialized'] else 'NOT INITIALIZED'}"
            )
            self.log(f"   Current URL: {diag_info['current_url']}")
            self.log(f"   Window Handles: {diag_info['window_handles']}")
            self.log(f"   Traceback:\n{diag_info['traceback']}")

            if (
                hasattr(self, 'chrome_process')
                and self.chrome_process
                and not getattr(self, 'driver', None)
            ):
                try:
                    self.chrome_process.terminate()
                    self.chrome_process.wait(timeout=2)
                except Exception:
                    try:
                        self.chrome_process.kill()
                    except Exception:
                        pass
                self.chrome_process = None
            elif getattr(self, 'driver', None):
                self.log('Browser left open for debugging.')

            self._cleanup_temp_profile()
            raise

    def _fast_polling(self):
        """Temporarily set Selenium implicit wait to 0 inside a context block."""

        @contextmanager
        def _cm():
            self._poll_depth = getattr(self, '_poll_depth', 0) + 1
            if self.driver:
                try:
                    self.driver.implicitly_wait(0)
                except Exception:
                    pass
            try:
                yield None
            finally:
                self._poll_depth = self._poll_depth - 1
                if self._poll_depth <= 0 and self.driver:
                    try:
                        self.driver.implicitly_wait(5)
                    except Exception:
                        pass

        return _cm()

    def _wait_page_ready(self, timeout=8):
        """Wait until document.readyState == 'complete' or timeout expires."""
        end = time.time() + timeout
        while time.time() < end:
            try:
                if self.driver.execute_script('return document.readyState') == 'complete':
                    return True
            except Exception:
                pass
            time.sleep(0.25)
        return False

    def refresh_dola(self):
        """Refresh dola.com page (or navigate there if elsewhere)."""
        with self._fast_polling():
            try:
                if 'dola.com' in self.driver.current_url.lower():
                    self.driver.refresh()
                else:
                    self.driver.get('https://www.dola.com')
                self._wait_page_ready(10)
                time.sleep(1)
                return True
            except Exception as e:
                self.log(f'Refresh error: {e}')
                return False

    def _cleanup_temp_profile(self):
        """Remove temporary browser profile directory if one was created."""
        temp_dir = getattr(self, 'temp_profile_dir', None)
        if not temp_dir:
            return
        if self.user_data_dir and os.path.abspath(temp_dir) == os.path.abspath(self.user_data_dir):
            return
        base_name = os.path.basename(os.path.normpath(temp_dir))
        if not base_name.startswith(
            ('dolacreator_chrome_', 'dolacreator_edge_', 'dola_chrome_', 'dola_edge_')
        ):
            return
        if not os.path.exists(temp_dir):
            self.temp_profile_dir = None
            return

        def _remove_readonly(func, path, _exc_info):
            try:
                os.chmod(path, stat.S_IWRITE)
                func(path)
            except Exception:
                pass

        for _ in range(5):
            try:
                time.sleep(0.3)
                shutil.rmtree(temp_dir, onerror=_remove_readonly)
                break
            except Exception:
                time.sleep(0.5)
        self.temp_profile_dir = None

    def stop(self):
        self.stop_requested = True

    def close_browser(self):
        """Close Selenium driver, terminate browser process, and delete temp profile."""
        self.stop_requested = True
        try:
            if self.driver:
                try:
                    self.driver.quit()
                except Exception:
                    pass
                self.driver = None
            if hasattr(self, 'chrome_process') and self.chrome_process:
                try:
                    self.chrome_process.terminate()
                    self.chrome_process.wait(timeout=3)
                except Exception:
                    try:
                        self.chrome_process.kill()
                    except Exception:
                        pass
                self.chrome_process = None
        finally:
            self._cleanup_temp_profile()
            self.log('Browser closed.')

    def google_signup_enter_email(self, email):
        """Open Google Cloud signup page and submit email address."""
        signup_url = (
            'https://accounts.cloud.google.com/signup/email'
            '?continueUrl=https://console.cloud.google.com/freetrial?cof%3D2&hl=en_US'
        )
        self.log('Navigating to Google Cloud signup...')
        self.driver.get(signup_url)
        self.handle_cloudflare_challenge(timeout=6)
        time.sleep(3)

        self.log('Refreshing page...')
        self.driver.refresh()
        self.handle_cloudflare_challenge(timeout=6)
        time.sleep(4)

        email_input = None
        try:
            WebDriverWait(self.driver, 15).until(
                EC.presence_of_element_located((By.TAG_NAME, 'input'))
            )
            self.log('Page loaded, inputs found. Searching for email field...')
        except TimeoutException:
            self.log('ERROR: No input element found on page!')
            self._save_screenshot('google_signup_no_inputs')
            return False

        time.sleep(2)
        selectors = [
            "input[name='login_hint']",
            'input#identifierId',
            "input[name='identifier']",
            "input[type='email']",
            "input[name='email']",
            "input[autocomplete='email']",
            "input[autocomplete='username']",
            "input[aria-label='Email address']",
            "input[aria-label*='Email']",
            "input[aria-label*='email']",
            "input[placeholder*='Email']",
            "input[placeholder*='email']",
        ]
        for selector in selectors:
            try:
                found = self.driver.find_elements(By.CSS_SELECTOR, selector)
                for el in found:
                    if el.is_displayed():
                        email_input = el
                        self.log(f'Found email input via: {selector}')
                        break
                if email_input:
                    break
            except Exception:
                continue

        if not email_input:
            self.log('Trying fallback: any visible text/email input...')
            try:
                all_inputs = self.driver.find_elements(By.CSS_SELECTOR, 'input')
                for inp in all_inputs:
                    inp_type = (inp.get_attribute('type') or '').lower()
                    if inp_type in ('text', 'email', '') and inp.is_displayed():
                        email_input = inp
                        self.log(
                            f"Found input via fallback: type={inp_type} "
                            f"name={inp.get_attribute('name')}"
                        )
                        break
            except Exception:
                pass

        if not email_input:
            self.log('Trying JavaScript fallback...')
            try:
                email_input = self.driver.execute_script("""
                    var inputs = document.querySelectorAll('input');
                    for (var i = 0; i < inputs.length; i++) {
                        var t = (inputs[i].type || '').toLowerCase();
                        if ((t === 'text' || t === 'email' || t === '') && inputs[i].offsetParent !== null) {
                            return inputs[i];
                        }
                    }
                    return null;
                """)
                if email_input:
                    self.log('Found input via JavaScript.')
            except Exception:
                pass

        if not email_input:
            self.log('ERROR: Email input field not found. Page structure changed?')
            self._save_screenshot('google_signup_email_error')
            return False

        try:
            email_input.click()
            time.sleep(0.5)
            email_input.clear()
            email_input.send_keys(email)
            self.log(f'Email entered: {email}')
            time.sleep(1)

            next_btn = self._find_and_click_button(['Next', 'Continue'])
            if next_btn:
                self.log('Clicked Next button.')
            else:
                email_input.send_keys(Keys.ENTER)
                self.log('Pressed Enter to submit email.')

            time.sleep(5)
            self._save_screenshot('after_email_submit')
            return True
        except Exception as e:
            self.log(f'ERROR entering email: {str(e)}')
            self._save_screenshot('google_signup_email_error')
            return False

    def google_signup_enter_otp(self, otp):
        """Enter the 6-digit email verification OTP on Google Cloud signup."""
        try:
            self.log(f'Entering OTP: {otp}')
            time.sleep(2)
            wait = WebDriverWait(self.driver, 15)
            wait.until(EC.presence_of_element_located((By.TAG_NAME, 'input')))
            time.sleep(2)

            all_inputs = self.driver.find_elements(By.CSS_SELECTOR, 'input')
            otp_boxes = []
            for inp in all_inputs:
                if inp.is_displayed():
                    inp_type = (inp.get_attribute('type') or '').lower()
                    if inp_type in ('text', 'tel', 'number', ''):
                        otp_boxes.append(inp)

            self.log(f'Found {len(otp_boxes)} visible input boxes.')
            if len(otp_boxes) >= 6:
                otp_boxes[0].click()
                time.sleep(0.3)
                actions = ActionChains(self.driver)
                for digit in str(otp):
                    actions.send_keys(digit)
                    actions.pause(0.2)
                actions.perform()
                self.log(f'OTP entered in {len(otp_boxes)} separate boxes: {otp}')
            elif len(otp_boxes) >= 1:
                otp_boxes[0].click()
                time.sleep(0.3)
                otp_boxes[0].clear()
                otp_boxes[0].send_keys(str(otp))
                self.log(f'OTP entered in single input: {otp}')
            else:
                self.log('Trying JavaScript to enter OTP...')
                self.driver.execute_script(f"""
                    var inputs = document.querySelectorAll('input');
                    var visible = [];
                    for (var i = 0; i < inputs.length; i++) {{
                        if (inputs[i].offsetParent !== null) visible.push(inputs[i]);
                    }}
                    if (visible.length >= 6) {{
                        var otp = '{otp}';
                        for (var j = 0; j < 6; j++) {{
                            visible[j].value = otp[j];
                            visible[j].dispatchEvent(new Event('input', {{bubbles: true}}));
                        }}
                    }} else if (visible.length >= 1) {{
                        visible[0].value = '{otp}';
                        visible[0].dispatchEvent(new Event('input', {{bubbles: true}}));
                    }}
                """)
                self.log('OTP entered via JavaScript.')

            time.sleep(2)
            self._save_screenshot('after_otp_entry')
            next_btn = self._find_and_click_button(['Verify', 'Next', 'Continue', 'Submit'])
            if next_btn:
                self.log('Clicked Verify/Next button.')
            else:
                ActionChains(self.driver).send_keys(Keys.ENTER).perform()
                self.log('Pressed Enter to submit OTP.')

            time.sleep(5)
            self._save_screenshot('after_otp_submit')
            return True
        except Exception as e:
            self.log(f'ERROR entering OTP: {str(e)}')
            self._save_screenshot('google_signup_otp_error')
            return False

    def google_signup_complete_profile(self, first_name='John', last_name='Smith', password='Str0ngP@ss2024!'):
        """Fill name/password fields if prompted after OTP."""
        time.sleep(2)
        filled_something = False

        try:
            fname_input = self.driver.find_element(
                By.CSS_SELECTOR,
                "input[name='firstName'], input[name='first_name'], #firstName",
            )
            fname_input.clear()
            fname_input.send_keys(first_name)
            self.log(f'First name entered: {first_name}')
            filled_something = True
        except NoSuchElementException:
            pass

        try:
            lname_input = self.driver.find_element(
                By.CSS_SELECTOR,
                "input[name='lastName'], input[name='last_name'], #lastName",
            )
            lname_input.clear()
            lname_input.send_keys(last_name)
            self.log(f'Last name entered: {last_name}')
            filled_something = True
        except NoSuchElementException:
            pass

        try:
            pass_inputs = self.driver.find_elements(By.CSS_SELECTOR, "input[type='password']")
            if len(pass_inputs) >= 1:
                pass_inputs[0].clear()
                pass_inputs[0].send_keys(password)
                self.log('Password entered.')
                filled_something = True
            if len(pass_inputs) >= 2:
                pass_inputs[1].clear()
                pass_inputs[1].send_keys(password)
                self.log('Confirm password entered.')
        except NoSuchElementException:
            pass

        time.sleep(1)
        if filled_something:
            self._find_and_click_button(['Next', 'Continue', 'Create'])
            self.log('Submitted profile information.')
            time.sleep(3)
        else:
            self.log('No profile fields on this screen (proceeding to confirmation/terms).')
        return True

    def real_mouse_click(self, element, coords=None, **_kwargs):
        """Click an element directly with JS fallback."""
        if not element:
            return False
        try:
            element.click()
            return True
        except Exception:
            try:
                self.driver.execute_script('arguments[0].click();', element)
                return True
            except Exception:
                return False

    def google_signup_finish_remaining(
        self,
        timeout=60,
        manual_callback=None,
        auto_click=False,
        should_continue=None,
        status_callback=None,
    ):
        """Handle Terms confirmation and wait until console.cloud.google.com is ready."""
        if hasattr(self, 'google_tab') and self.google_tab in self.driver.window_handles:
            try:
                self.driver.switch_to.window(self.google_tab)
            except Exception:
                pass

        def completed():
            try:
                url = urlparse(self.driver.current_url)
                if url.hostname == 'console.cloud.google.com':
                    body_el = self.driver.find_element(By.TAG_NAME, 'body')
                    text = body_el.text.lower()
                    blocked = (
                        'invalid request',
                        'something went wrong',
                        'verify you are human',
                        "let's get you set up",
                        'age requirement',
                    )
                    return not any(marker in text for marker in blocked)
            except Exception:
                pass
            return False

        def try_auto_confirm():
            try:
                self.driver.execute_script("""
                    // (a) Input type=checkbox elements
                    var inputs = document.querySelectorAll('input[type="checkbox"]');
                    for (var i = 0; i < inputs.length; i++) {
                        var inp = inputs[i];
                        if (!inp.checked) {
                            inp.click();
                            inp.checked = true;
                            inp.dispatchEvent(new Event('input', {bubbles: true}));
                            inp.dispatchEvent(new Event('change', {bubbles: true}));
                            if (inp.parentElement) inp.parentElement.click();
                            var lbl = inp.closest('label');
                            if (lbl) lbl.click();
                        }
                    }

                    // (b) Custom role="checkbox" elements (Google Cloud UI)
                    var roleCbs = document.querySelectorAll('[role="checkbox"]');
                    for (var j = 0; j < roleCbs.length; j++) {
                        var rcb = roleCbs[j];
                        var checked = rcb.getAttribute('aria-checked');
                        if (checked !== 'true') {
                            rcb.click();
                        }
                    }

                    // (c) Text nodes containing '18', 'affirm', or 'terms of service'
                    var walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                    var node;
                    while (node = walker.nextNode()) {
                        var txt = (node.textContent || '').trim().toLowerCase();
                        if (txt.includes('18 years') || txt.includes('affirm') || txt.includes('terms of service')) {
                            var p = node.parentElement;
                            if (p) {
                                p.click();
                                if (p.previousElementSibling) p.previousElementSibling.click();
                                var clbl = p.closest('label');
                                if (clbl) clbl.click();
                            }
                        }
                    }
                """)

                age_xpaths = [
                    "//input[contains(@aria-label, '18') or contains(@aria-label, 'age')]",
                    "//*[contains(translate(., 'AFFIRM', 'affirm'), 'affirm') and contains(., '18')]/preceding-sibling::*",
                    "//*[contains(translate(., 'AFFIRM', 'affirm'), 'affirm') and contains(., '18')]/ancestor::label",
                    "//*[contains(translate(., 'AFFIRM', 'affirm'), 'affirm') and contains(., '18')]",
                    "//label[contains(., '18')]",
                    "//div[@role='checkbox']",
                ]
                for ax in age_xpaths:
                    try:
                        elements = self.driver.find_elements(By.XPATH, ax)
                        for el in elements:
                            if el.is_displayed():
                                self.log('Auto-clicking 18+ Age / Terms checkbox...')
                                try:
                                    self.real_mouse_click(el)
                                except Exception:
                                    self.driver.execute_script('arguments[0].click();', el)
                                time.sleep(0.3)
                    except Exception:
                        continue

                agree_buttons = [
                    'Agree and continue',
                    'Agree & continue',
                    'Agree & Continue',
                    'Agree and Continue',
                    'Agree',
                    'Continue',
                    'Next',
                    'Accept',
                    'Submit',
                ]
                clicked = self._find_and_click_button(agree_buttons)
                if clicked:
                    self.log('Auto-clicked Agree & Continue button.')
                    return

                self.driver.execute_script("""
                    var btns = document.querySelectorAll('button, [role="button"]');
                    for (var i = 0; i < btns.length; i++) {
                        var t = (btns[i].textContent || '').trim().toLowerCase();
                        if (t.includes('agree and continue') || t.includes('agree & continue') || t === 'continue' || t === 'agree') {
                            btns[i].click();
                            break;
                        }
                    }
                """)
            except Exception as e:
                self.log(f'Auto-confirm action error: {e}')

        try:
            if auto_click:
                self.log('Auto-handling Terms & waiting for Google Cloud Console...')
            else:
                self.log("Manual mode: no auto-clicks. Check age confirmation and click 'Agree & continue' manually.")

            start_time = time.time()
            attempt = 0
            last_note = 0
            while (time.time() - start_time) < timeout:
                if should_continue and not should_continue():
                    return False
                if completed():
                    self.log('Google Cloud console reached. Signup completed.')
                    return True
                try:
                    curr_url = self.driver.current_url.lower()
                    if 'console.cloud.google.com' in curr_url and 'signup' not in curr_url:
                        self.log('Reached console.cloud.google.com.')
                        return True
                except Exception:
                    pass

                elapsed = int(time.time() - start_time)
                if auto_click:
                    attempt += 1
                    if attempt % 2 == 1:
                        try_auto_confirm()
                elif status_callback:
                    status_callback(f'Accept Terms manually in Chrome ({elapsed}s)')

                if not auto_click and (elapsed - last_note) >= 30:
                    last_note = elapsed
                    self.log(f'Waiting for you to accept Terms manually... ({elapsed}s)')
                time.sleep(1.5)

            if completed() or 'console.cloud.google.com' in self.driver.current_url.lower():
                return True
            if auto_click:
                self.log('Google confirmation auto-wait finished.')
                return True
            self.log('Timed out waiting for manual Terms acceptance.')
            return False
        except Exception as exc:
            self.log(f'Could not verify Google confirmation: {exc}')
            return auto_click

    def get_tempmail_org_email(self):
        """Open temp-mail.org in Chrome, pass challenge if any, and read generated address."""
        self.log('Opening https://temp-mail.org/en/ to generate email...')
        self.tempmail_tab = self.driver.current_window_handle
        self.driver.get('https://temp-mail.org/en/')
        self.handle_cloudflare_challenge(timeout=15)

        email = None
        for i in range(35):
            time.sleep(1)
            try:
                inp = self.driver.find_element(By.ID, 'mail')
                val = inp.get_attribute('value')
                if val and '@' in val and 'loading' not in val.lower():
                    email = val.strip()
                    break
            except Exception:
                pass
            if i % 5 == 0 and i > 0:
                self.log(f'Waiting for temp-mail.org email to generate... ({i}s)')

        if not email:
            raise RuntimeError('Failed to obtain email from temp-mail.org within 35 seconds.')

        self.log(f'✅ Obtained Temp-Mail.org Email: {email}')
        self.driver.execute_script("window.open('about:blank', '_blank');")
        self.google_tab = self.driver.window_handles[-1]
        self.driver.switch_to.window(self.google_tab)
        return email

    def wait_for_tempmail_org_otp(self, timeout=120, callback=None):
        """Switch to temp-mail.org tab and poll for Google verification OTP."""
        from tempmail_tool import TempMailService

        self.log('Switching to Temp-Mail.org tab to wait for OTP...')
        self.driver.switch_to.window(self.tempmail_tab)
        self.handle_cloudflare_challenge(timeout=10)

        start_time = time.time()
        otp = None
        while (time.time() - start_time) < timeout:
            elapsed = int(time.time() - start_time)
            if callback:
                callback(f'Waiting for Temp-Mail.org OTP ({elapsed}/{timeout}s)...')
            try:
                body_text = self.driver.find_element(By.TAG_NAME, 'body').text
                if 'verification code' in body_text.lower() or 'google' in body_text.lower():
                    otp = TempMailService().extract_otp(body_text)
                    if otp:
                        self.log(f'✅ OTP found in Temp-Mail.org page: {otp}')
                        break

                msg_links = self.driver.find_elements(
                    By.CSS_SELECTOR,
                    ".inbox-dataList a.viewLink, .inbox-dataList li:not(.hide) a, a[href*='/view/']",
                )
                visible_links = [l for l in msg_links if l.is_displayed()]
                if visible_links:
                    self.log('Incoming email found on Temp-Mail.org! Opening message...')
                    try:
                        visible_links[0].click()
                    except Exception:
                        self.driver.execute_script('arguments[0].click();', visible_links[0])
                    time.sleep(3)
                    msg_text = self.driver.find_element(By.TAG_NAME, 'body').text
                    otp = TempMailService().extract_otp(msg_text)
                    if otp:
                        self.log(f'✅ Extracted OTP from message body: {otp}')
                        break
            except Exception:
                pass
            time.sleep(3)

        self.driver.switch_to.window(self.google_tab)
        return otp

    def wait_seconds(self, seconds=30, status_callback=None, pause_check=None):
        """Sleep for `seconds` while honoring pause/stop checks."""
        self.log(f'Waiting {seconds} seconds...')
        i = 0
        while i < seconds:
            if pause_check and not pause_check():
                return
            time.sleep(1)
            i += 1
            if status_callback:
                status_callback(f'Waiting... {i}/{seconds}s')
        self.log('Wait completed.')

    def has_dola_session_cookies(self):
        """Return True when active cookies contain a non-empty Dola session token."""
        try:
            cookies = self.driver.get_cookies()
            auth_keys = ('sessionid', 'uid_tt_ss', 'sid_ucp_v1', 'ssid_ucp_v1', 'oauth_token')
            for c in cookies:
                c_name = (c.get('name') or '').lower()
                c_val = str(c.get('value') or '').strip()
                if any(k in c_name for k in auth_keys) and len(c_val) > 4:
                    return True
        except Exception:
            pass
        return False

    def dola_continue_with_gmail(self):
        """Navigate to dola.com/chat/, complete Google OAuth + onboarding, and verify."""
        with self._fast_polling():
            return self._dola_continue_with_gmail_impl()

    def _dola_continue_with_gmail_impl(self):
        cur_url = ''
        try:
            cur_url = (self.driver.current_url or '').lower()
        except Exception:
            pass

        if 'dola.com' in cur_url and self.has_dola_session_cookies() and self.verify_dola_login(timeout=3):
            self.log('Already authenticated on Dola chat page.')
            return True

        try:
            self.log(f"Navigating to https://www.dola.com/chat/ for {self.email or 'Account'}...")
            try:
                self.driver.set_page_load_timeout(60)
                self.driver.get('https://www.dola.com/chat/')
            except TimeoutException:
                self.log('Dola is loading slowly; continuing anyway.')
                try:
                    self.driver.execute_script('window.stop();')
                except Exception:
                    pass
            finally:
                try:
                    self.driver.set_page_load_timeout(300)
                except Exception:
                    pass

            self._wait_page_ready(15)
            self.log('Waiting 5s for Dola page to fully open and settle...')
            time.sleep(5.0)

            try:
                self.driver.execute_script("""
                    const btns = Array.from(document.querySelectorAll('button'));
                    const c = btns.find(b => {
                        const t = (b.innerText || '').toLowerCase().trim();
                        return t.includes('decline all') || t.includes('accept all');
                    });
                    if (c) c.click();
                    document.querySelectorAll('[data-slot="dialog-overlay"]').forEach(ov => {
                        const dlg = document.querySelector('[role="dialog"]');
                        if (!dlg || !(dlg.innerText || '').includes('Log in to unlock')) {
                            ov.remove();
                        }
                    });
                """)
            except Exception:
                pass

            try:
                self.driver.execute_cdp_cmd('Emulation.setFocusEmulationEnabled', {'enabled': True})
            except Exception:
                pass

            self._base_handles = list(self.driver.window_handles)
            if self.has_dola_session_cookies() and self.verify_dola_login(timeout=3):
                self.log('Already authenticated on Dola chat page.')
                return True

            self.log("Looking for 'Log In' / 'Continue with Google' on Dola...")
            self._trigger_dola_google_login(max_wait=90)
            self._handle_google_oauth(timeout=90)
            self._handle_dola_onboarding(max_steps=4, wait_first=45)

            is_verified = self.verify_dola_login(timeout=45)
            if is_verified:
                self.log('Final check: reloading Dola to confirm the account session...')
                self.driver.refresh()
                self._wait_page_ready(15)
                is_verified = self.verify_dola_login(timeout=30)

            if is_verified:
                self.log('Dola account CONFIRMED: logged in and the session persists after reload.')
            else:
                self.log('Dola account NOT confirmed (login screen or age dialog still showing).')
            return is_verified
        except Exception as e:
            self.log(f'ERROR on dola.com: {str(e)}')
            self._save_screenshot('dola_error')
            return False

    def verify_dola_login(self, timeout=20):
        """Verify authenticated Dola chat session."""
        with self._fast_polling():
            return self._verify_dola_login_impl(timeout)

    def _verify_dola_login_impl(self, timeout):
        self.log('Verifying Dola.com login status...')
        start_time = time.time()
        refreshed = False
        stable = 0

        while (time.time() - start_time) < timeout:
            try:
                cur_url = self.driver.current_url.lower()
                if 'accounts.google.com' in cur_url and 'myaccount.google.com' not in cur_url:
                    self._handle_google_oauth(timeout=15)
                    continue

                page_src_check = (self.driver.page_source or '')[:25000].lower()
                if (
                    'birthday' in page_src_check
                    or 'verify your age' in page_src_check
                    or 'auth/callback' in cur_url
                ):
                    self.log('[Dola] Detected Birthday / Auth Callback screen — filling date & proceeding...')
                    self._handle_dola_birthday()
                    time.sleep(2.0)
                    continue

                if 'auth/callback' in cur_url:
                    self.log('[Dola] Still on auth/callback — filling birthday...')
                    self._handle_dola_birthday()
                    time.sleep(2.0)
                    stable = 0
                    continue

                has_auth_cookie = self.has_dola_session_cookies()
                is_real_chat = ('/chat/' in cur_url) and ('auth/callback' not in cur_url)  # noqa: F841
                info = self.driver.execute_script("""
                    const bodyText = (document.body ? document.body.innerText : '').toLowerCase();
                    const loginBtns = Array.from(document.querySelectorAll('button, a, div[role="button"]'))
                        .filter(el => {
                            const r = el.getBoundingClientRect();
                            if (r.width === 0 || r.height === 0) return false;
                            const t = (el.innerText || '').toLowerCase().trim();
                            return t === 'log in' || t === 'login' || t === 'sign in' || t === 'signin'
                                || t === 'sign up' || t.includes('continue with google');
                        });
                    const hasLoginUi = loginBtns.length > 0 || bodyText.includes('log in to unlock');
                    const hasAgeDialog = bodyText.includes('confirm your age') || bodyText.includes('birthday') || bodyText.includes('verify your age') || !!document.querySelector('input[placeholder*="YYYY" i]');
                    const hasChat = !!document.querySelector(
                        'textarea, div[contenteditable="true"], input[placeholder*="Ask" i], input[placeholder*="Message" i]');
                    const ready = document.readyState === 'complete' && bodyText.length > 50;
                    return {url: window.location.href, hasLoginUi: hasLoginUi, hasAgeDialog: hasAgeDialog,
                            hasChat: hasChat, ready: ready};
                """)

                if info and info.get('hasAgeDialog'):
                    self._handle_dola_onboarding(max_steps=2)
                    stable = 0
                elif info and not info.get('hasLoginUi') and has_auth_cookie:
                    stable += 1
                    if stable >= 3:
                        self.log(
                            f'Dola login verified (URL: {cur_url[:60]}, Auth Cookie: {has_auth_cookie})'
                        )
                        return True
                else:
                    stable = 0

                if (time.time() - start_time) > 25 and not refreshed:
                    self.log('Refreshing Dola page to check logged-in state...')
                    refreshed = True
                    try:
                        self.driver.refresh()
                        time.sleep(2.5)
                        self._handle_dola_onboarding(max_steps=2)
                    except Exception:
                        pass
            except Exception as e:
                self.log(f'Verification notice: {e}')
            time.sleep(1)

        self.log(f'Dola login NOT verified (still guest / login screen). URL: {self.driver.current_url[:60]}')
        return False

    def _handle_dola_birthday(self):
        """Fill birthday modal on Dola auth callback / onboarding screen."""
        try:
            cur_u = (self.driver.current_url or '').lower()
            if '/chat' in cur_u and 'auth/callback' not in cur_u:
                return False
        except Exception:
            pass

        target_h = None
        found_bday = False
        try:
            for h in list(self.driver.window_handles):
                try:
                    self.driver.switch_to.window(h)
                    u = (self.driver.current_url or '').lower()
                    if 'auth/callback' in u or 'birthday' in (self.driver.title or '').lower():
                        target_h = h
                        found_bday = True
                        break
                    has_bday = self.driver.execute_script("""
                        const b = (document.body ? document.body.innerText : '').toLowerCase();
                        return b.includes('birthday') || b.includes('verify your age') || !!document.querySelector('input[placeholder*="YYYY" i]');
                    """)
                    if has_bday:
                        target_h = h
                        found_bday = True
                        break
                except Exception:
                    continue
            if target_h and self.driver.current_window_handle != target_h:
                self.driver.switch_to.window(target_h)
            if not found_bday:
                return False
        except Exception:
            return False

        y = random.randint(1992, 2002)
        m = random.randint(1, 12)
        d = random.randint(1, 28)
        bday_str = f'{y}-{m:02d}-{d:02d}'
        self.log(f'[Dola Onboarding] 🎂 Birthday modal detected — clicking box & pasting random DOB ({bday_str})...')

        coords = None
        try:
            coords = self.driver.execute_script("""
                const allInputs = Array.from(document.querySelectorAll('input:not([type="file"]):not([type="hidden"]):not([type="checkbox"]):not([type="radio"])'));
                let target = null;
                for (const inp of allInputs) {
                    const ph = (inp.getAttribute('placeholder') || '').toLowerCase();
                    const nm = (inp.getAttribute('name') || '').toLowerCase();
                    const tp = (inp.getAttribute('type') || '').toLowerCase();
                    if (ph.includes('yyyy') || ph.includes('year') || nm.includes('birth') || nm.includes('age') || tp === 'date') {
                        target = inp;
                        break;
                    }
                }
                if (!target) {
                    for (const inp of allInputs) {
                        const ph = (inp.getAttribute('placeholder') || '').toLowerCase();
                        if (inp.offsetParent !== null && !ph.includes('message') && !ph.includes('ask') && !ph.includes('search')) {
                            target = inp;
                            break;
                        }
                    }
                }
                if (target && target.type !== 'file') {
                    target.scrollIntoView({block: 'center'});
                    const r = target.getBoundingClientRect();
                    return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
                }
                return null;
            """)
        except Exception:
            pass

        if coords and len(coords) == 2 and coords[0] > 0 and coords[1] > 0:
            try:
                self.driver.execute_cdp_cmd(
                    'Input.dispatchMouseEvent',
                    {'type': 'mousePressed', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                )
                self.driver.execute_cdp_cmd(
                    'Input.dispatchMouseEvent',
                    {'type': 'mouseReleased', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                )
            except Exception:
                pass

        try:
            self.driver.execute_script("""
                const inp = document.querySelector("input[placeholder*='YYYY' i], input[placeholder*='yyyy' i], input[type='date']");
                if (inp && inp.type !== 'file') {
                    inp.focus();
                    inp.click();
                }
            """)
        except Exception:
            pass

        time.sleep(0.2)
        try:
            self.driver.execute_script("""
                const val = arguments[0];
                const inp = document.querySelector("input[placeholder*='YYYY' i], input[placeholder*='yyyy' i], input[type='date']");
                if (inp && inp.type !== 'file') {
                    inp.focus();
                    document.execCommand('selectAll', false, null);
                    document.execCommand('delete', false, null);
                    document.execCommand('insertText', false, val);

                    const lastValue = inp.value;
                    inp.value = val;
                    const tracker = inp._valueTracker;
                    if (tracker) tracker.setValue(lastValue);
                    const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
                    if (nativeSetter) nativeSetter.call(inp, val);

                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                }
            """, bday_str)
        except Exception:
            pass

        try:
            self.driver.execute_cdp_cmd('Input.insertText', {'text': bday_str})
        except Exception:
            pass

        try:
            inputs = self.driver.find_elements(
                By.CSS_SELECTOR,
                "input[placeholder*='YYYY' i], input[placeholder*='yyyy' i], input[type='date']",
            )
            for inp in inputs:
                if inp.is_displayed() and inp.get_attribute('type') != 'file':
                    try:
                        inp.click()
                        time.sleep(0.1)
                        inp.send_keys(Keys.CONTROL, 'a')
                        inp.send_keys(Keys.BACKSPACE)
                        for ch in bday_str:
                            inp.send_keys(ch)
                            time.sleep(0.02)
                        inp.send_keys(Keys.TAB)
                        break
                    except Exception:
                        continue
        except Exception:
            pass

        time.sleep(0.5)
        clicked_next = False
        next_coords = None
        try:
            next_coords = self.driver.execute_script("""
                const btns = Array.from(document.querySelectorAll('button, div[role="button"], a, input[type="submit"]'));
                for (const b of btns) {
                    const txt = (b.innerText || b.value || '').trim().toLowerCase();
                    if (txt === 'next' || txt.includes('next')) {
                        b.scrollIntoView({block: 'center'});
                        const r = b.getBoundingClientRect();
                        return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
                    }
                }
                return null;
            """)
        except Exception:
            pass

        if next_coords and len(next_coords) == 2 and next_coords[0] > 0 and next_coords[1] > 0:
            try:
                self.driver.execute_cdp_cmd(
                    'Input.dispatchMouseEvent',
                    {'type': 'mousePressed', 'x': next_coords[0], 'y': next_coords[1], 'button': 'left', 'clickCount': 1},
                )
                self.driver.execute_cdp_cmd(
                    'Input.dispatchMouseEvent',
                    {'type': 'mouseReleased', 'x': next_coords[0], 'y': next_coords[1], 'button': 'left', 'clickCount': 1},
                )
                clicked_next = True
                self.log(
                    f"[Dola Onboarding] 🎂 Sent trusted CDP click on 'Next' button at "
                    f"({next_coords[0]}, {next_coords[1]})"
                )
            except Exception:
                pass

        if not clicked_next:
            try:
                next_buttons = self.driver.find_elements(
                    By.XPATH,
                    "//button[contains(translate(., 'NEXT', 'next'), 'next')] | "
                    "//div[@role='button'][contains(translate(., 'NEXT', 'next'), 'next')]",
                )
                for btn in next_buttons:
                    if btn.is_displayed():
                        try:
                            ActionChains(self.driver).move_to_element(btn).click().perform()
                            clicked_next = True
                            self.log("[Dola Onboarding] 🎂 Clicked 'Next' button via ActionChains")
                            break
                        except Exception:
                            try:
                                btn.click()
                                clicked_next = True
                                self.log("[Dola Onboarding] 🎂 Clicked 'Next' button via native click")
                                break
                            except Exception:
                                continue
            except Exception:
                pass

        if not clicked_next:
            js_btn = self.driver.execute_script("""
                const btns = Array.from(document.querySelectorAll('button, div[role="button"], a, input[type="submit"]'));
                for (const b of btns) {
                    const txt = (b.innerText || b.value || '').trim().toLowerCase();
                    if (txt === 'next' || txt.includes('next') || txt === 'continue') {
                        b.scrollIntoView({block: 'center'});
                        ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(evt => {
                            b.dispatchEvent(new MouseEvent(evt, {bubbles: true, cancelable: true, view: window}));
                        });
                        try { b.click(); } catch(e) {}
                        return txt;
                    }
                }
                return null;
            """)
            if js_btn:
                clicked_next = True
                self.log(f"[Dola Onboarding] 🎂 Clicked 'Next' button via JS ('{js_btn}')")

        try:
            self.driver.execute_cdp_cmd('Input.dispatchKeyEvent', {'type': 'rawKeyDown', 'windowsVirtualKeyCode': 13})
            self.driver.execute_cdp_cmd('Input.dispatchKeyEvent', {'type': 'keyUp', 'windowsVirtualKeyCode': 13})
        except Exception:
            pass

        time.sleep(2.0)
        return clicked_next

    def _handle_dola_cookie_banner(self):
        """Dismiss Dola cookie consent popup if present."""
        try:
            clicked = self.driver.execute_script("""
                const btns = Array.from(document.querySelectorAll('button, div[role="button"]'));
                for (const b of btns) {
                    const txt = (b.innerText || '').trim().toLowerCase();
                    if (txt === 'accept all' || txt === 'accept' || txt === 'decline all') {
                        b.scrollIntoView({block: 'center'});
                        ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(evt => {
                            b.dispatchEvent(new MouseEvent(evt, {bubbles: true, cancelable: true, view: window}));
                        });
                        try { b.click(); } catch(e) {}
                        return txt;
                    }
                }
                return null;
            """)
            if clicked:
                self.log(f"[Dola UI] 🍪 Handled Dola cookie popup: Clicked '{clicked}'")
                return True
        except Exception:
            pass
        return False

    def _handle_dola_onboarding(self, max_steps=4, wait_first=0):
        """Complete post-login onboarding modals, checkboxes, and age/cookie prompts."""
        try:
            if self._handle_dola_birthday():
                time.sleep(1.0)
        except Exception:
            pass

        try:
            self._handle_dola_cookie_banner()
        except Exception:
            pass

        steps = 0
        first_deadline = time.time() + wait_first
        while steps < max_steps:
            time.sleep(0.6)
            try:
                if self._handle_dola_birthday():
                    steps += 1
                    time.sleep(1.5)
                    continue
            except Exception:
                pass

            try:
                if self._handle_dola_cookie_banner():
                    time.sleep(1.0)
            except Exception:
                pass

            clicked = self.driver.execute_script("""
                let didAction = false;

                // 1. Check any unchecked age/terms checkboxes
                const checkboxes = document.querySelectorAll("input[type='checkbox']:not(:checked)");
                for (const cb of checkboxes) {
                    if (cb.offsetParent !== null) {
                        cb.click();
                        didAction = true;
                    }
                }

                // 2. Onboarding buttons: exact short labels only (never match chat suggestion chips)
                const blocked = ["cookie", "policy", "privacy", "terms"];
                const exact = ["confirm", "i understand", "understand", "got it", "get started", "start chat",
                               "agree", "agree and continue", "agree & continue", "accept and continue",
                               "continue", "next", "i am 18", "i'm 18", "i am at least 18"];
                const norm = s => (s || '').toLowerCase().replace(/[.!]+$/, '').trim();
                const cands = Array.from(document.querySelectorAll(
                    "button, a, div, span, [role='button'], input[type='submit']"));
                for (const el of cands) {
                    const r = el.getBoundingClientRect();
                    if (r.width === 0 || r.height === 0) continue;
                    const text = norm(el.innerText || el.value || el.getAttribute('aria-label'));
                    if (!text || text.length > 28) continue;
                    if (blocked.some(blk => text.includes(blk))) continue;
                    if (!exact.includes(text)) continue;
                    const target = el.closest("button, [role='button'], a") || el;
                    target.scrollIntoView({block: 'center'});
                    target.click();
                    return 'clicked: ' + text;
                }

                return didAction ? 'checked_checkboxes' : null;
            """)
            if clicked:
                steps += 1
                self.log(f'Dola Onboarding step {steps}: {clicked}')
                time.sleep(1)
            elif steps == 0 and time.time() < first_deadline:
                continue
            else:
                return

    def _new_popup_handle(self):
        """Return handle of any newly opened popup window, or None."""
        try:
            known = set(getattr(self, '_base_handles', []) or [])
            current = self.driver.current_window_handle
            for h in self.driver.window_handles:
                if h != current and h not in known:
                    return h
        except Exception:
            pass
        return None

    def _oauth_not_started(self):
        """Return True if neither an OAuth window nor popup has opened yet."""
        try:
            curr = None
            try:
                curr = self.driver.current_window_handle
            except Exception:
                pass
            for h in list(self.driver.window_handles):
                try:
                    self.driver.switch_to.window(h)
                    u = (self.driver.current_url or '').lower()
                    if ('accounts.google.com' in u and 'myaccount.google.com' not in u) or 'auth/callback' in u:
                        return False
                except Exception:
                    continue
            if curr and curr in self.driver.window_handles:
                try:
                    self.driver.switch_to.window(curr)
                except Exception:
                    pass
            return not self._new_popup_handle()
        except Exception:
            return False

    def _trigger_dola_google_login(self, max_wait=240, idle_refresh=45):
        """Locate and click Login -> Continue with Google on dola.com."""
        find_js = """
            const mode = arguments[0];
            if (mode === 'login') {
                const direct = document.querySelector('button[data-testid="to_login_button"]') ||
                               document.querySelector('button.login-btn-header-CTKsn1');
                if (direct) {
                    const r = direct.getBoundingClientRect();
                    if (r.width > 0 && r.height > 0) return direct;
                }
            }
            const els = Array.from(document.querySelectorAll('button, a, div[role="button"], span, div'));
            const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
            const txt = el => (el.innerText || '').toLowerCase().trim();
            for (const el of els) {
                if (!vis(el)) continue;
                const t = txt(el);
                const hit = (mode === 'google' && (t.includes('continue with google') || t.includes('sign in with google') ||
                                                   t.includes('continue with g') || t.includes('sign in with g') ||
                                                   t.includes('log in with g') || t === 'google')) ||
                            (mode === 'login' && (t === 'log in' || t === 'login' || t === 'sign in'));
                if (hit) return el.closest('button, div[role="button"], a') || el;
            }
            return null;
        """

        def real_click(el):
            try:
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});",
                    el,
                )
                time.sleep(0.08)
            except Exception:
                pass
            try:
                coords = self.driver.execute_script("""
                    const r = arguments[0].getBoundingClientRect();
                    return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
                """, el)
                if coords and len(coords) == 2 and coords[0] > 0 and coords[1] > 0:
                    self.driver.execute_cdp_cmd(
                        'Input.dispatchMouseEvent',
                        {'type': 'mouseMoved', 'x': coords[0], 'y': coords[1]},
                    )
                    time.sleep(0.04)
                    self.driver.execute_cdp_cmd(
                        'Input.dispatchMouseEvent',
                        {'type': 'mousePressed', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                    )
                    time.sleep(0.04)
                    self.driver.execute_cdp_cmd(
                        'Input.dispatchMouseEvent',
                        {'type': 'mouseReleased', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                    )
            except Exception:
                pass
            try:
                ActionChains(self.driver).move_to_element(el).pause(0.05).click().perform()
            except Exception:
                pass
            try:
                el.click()
            except Exception:
                pass
            try:
                self.driver.execute_script("""
                    const el = arguments[0];
                    ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(evt => {
                        el.dispatchEvent(new MouseEvent(evt, {bubbles: true, cancelable: true, composed: true, view: window}));
                    });
                    try { el.click(); } catch(e) {}
                """, el)
            except Exception:
                pass

        deadline = time.time() + max_wait
        last_login_click = 0
        last_note = 0
        last_ui_seen = time.time()
        login_clicks_no_modal = 0

        while time.time() < deadline:
            if getattr(self, 'stop_requested', False) or not self.driver:
                return False
            if not self._oauth_not_started():
                return True

            try:
                self.driver.execute_script("""
                    const btns = Array.from(document.querySelectorAll('button'));
                    const c = btns.find(b => {
                        const t = (b.innerText || '').toLowerCase().trim();
                        return t.includes('decline all') || t.includes('accept all');
                    });
                    if (c) c.click();
                    document.querySelectorAll('[data-slot="dialog-overlay"]').forEach(ov => {
                        const dlg = document.querySelector('[role="dialog"]');
                        if (!dlg || !(dlg.innerText || '').includes('Log in to unlock')) {
                            ov.remove();
                        }
                    });
                """)
            except Exception:
                pass

            try:
                if self.driver.execute_script(
                    "return (document.body.innerText || '').toLowerCase().includes('confirm your age');"
                ):
                    self._handle_dola_onboarding(max_steps=1)
                    time.sleep(1)
                    continue
            except Exception:
                pass

            google = self.driver.execute_script(find_js, 'google')
            if google:
                last_ui_seen = time.time()
                login_clicks_no_modal = 0
                self.log('Clicked on Dola: google_btn: continue with google')
                real_click(google)
                self.log('Waiting 3.5s for Google OAuth / Sign in to dola.com...')
                time.sleep(3.5)
                if self._wait_for_oauth_start(timeout=5):
                    return True
                continue

            login = self.driver.execute_script(find_js, 'login')
            if login:
                last_ui_seen = time.time()
                if (time.time() - last_login_click) > 2.5:
                    if login_clicks_no_modal >= 12:
                        self.log('Login popup not opening after multiple clicks; reloading Dola and retrying...')
                        login_clicks_no_modal = 0
                        self._reload_dola_page()
                        continue
                    last_login_click = time.time()
                    login_clicks_no_modal += 1
                    self.log(f'Clicked on Dola: nav_login: log in (attempt {login_clicks_no_modal})')
                    real_click(login)
                    time.sleep(2.5)
                    continue
            elif (time.time() - last_ui_seen) > idle_refresh:
                self.log('Dola page shows no login button; reloading it...')
                last_ui_seen = time.time()
                self._reload_dola_page()
                continue

            if (time.time() - last_note) > 10:
                last_note = time.time()
                self.log('Waiting for Dola login UI...')
            time.sleep(0.5)

        self.log('Dola login button not found or Google login did not start.')
        return False

    def _reload_dola_page(self):
        try:
            self.driver.set_page_load_timeout(60)
            self.driver.refresh()
        except TimeoutException:
            try:
                self.driver.execute_script('window.stop();')
            except Exception:
                pass
        except Exception as e:
            self.log(f'Reload notice: {e}')
        finally:
            try:
                self.driver.set_page_load_timeout(300)
            except Exception:
                pass
        self._wait_page_ready(15)
        time.sleep(1)

    def _wait_for_oauth_start(self, timeout=4):
        end = time.time() + timeout
        while time.time() < end:
            if not self._oauth_not_started():
                return True
            time.sleep(0.3)
        return False

    def _click_account_in_chooser(self, target_email=''):
        """Select the target account item inside Google's OAuth account chooser."""
        target_email = (target_email or getattr(self, 'email', '') or '').lower().strip()
        email_prefix = target_email.split('@')[0] if '@' in target_email else target_email
        self.log(
            f"[Google OAuth] Attempting to select account '{target_email or email_prefix}' on Google Chooser..."
        )

        candidate_elements = []
        xpaths = []
        if target_email:
            xpaths.append(
                f"//*[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{target_email}') and not(contains(., 'another'))]"
            )
            xpaths.append(
                f"//*[contains(translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{target_email}')]"
            )
            xpaths.append(f"//*[@data-identifier='{target_email}' or @data-email='{target_email}']")
        if email_prefix and len(email_prefix) > 3:
            xpaths.append(
                f"//*[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{email_prefix}') and not(contains(., 'another'))]"
            )

        xpaths.extend([
            "//div[@data-identifier and not(contains(., 'another'))]",
            "//div[@data-email and not(contains(., 'another'))]",
            '//div[@data-profileidentifier]',
            '//div[@data-authuser]',
            "//li[@role='link' and not(contains(., 'another'))]",
            "//div[@role='link' and not(contains(., 'another'))]",
            "//div[contains(@class, 'JDAKTe')]",
            "//div[contains(., '@') and not(contains(., 'another')) and (contains(@role, 'link') or contains(@role, 'button') or @jsaction or @tabindex)]",
            "//li[contains(., '@') and not(contains(., 'another'))]",
            "//*[contains(text(), '@') and not(contains(text(), 'another'))]",
        ])

        for xp in xpaths:
            try:
                found = self.driver.find_elements(By.XPATH, xp)
                for el in found:
                    if el.is_displayed():
                        candidate_elements.append(el)
                if candidate_elements:
                    break
            except Exception:
                continue

        for el in candidate_elements:
            try:
                clickable = self.driver.execute_script("""
                    const el = arguments[0];
                    if (!el) return null;
                    return el.closest('[role="link"], [role="button"], [data-identifier], [data-email], [data-profileidentifier], [jsaction], li, div[tabindex="0"]') || el;
                """, el) or el

                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", clickable)
                time.sleep(0.15)
                coords = self.driver.execute_script("""
                    const r = arguments[0].getBoundingClientRect();
                    return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
                """, clickable)
                if coords and len(coords) == 2 and coords[0] > 0 and coords[1] > 0:
                    try:
                        self.driver.execute_cdp_cmd(
                            'Input.dispatchMouseEvent',
                            {'type': 'mouseMoved', 'x': coords[0], 'y': coords[1]},
                        )
                        time.sleep(0.04)
                        self.driver.execute_cdp_cmd(
                            'Input.dispatchMouseEvent',
                            {'type': 'mousePressed', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                        )
                        time.sleep(0.04)
                        self.driver.execute_cdp_cmd(
                            'Input.dispatchMouseEvent',
                            {'type': 'mouseReleased', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                        )
                        self.log(f'[Google OAuth] 👤 Sent trusted CDP click at ({coords[0]}, {coords[1]})')
                        return True
                    except Exception:
                        pass

                try:
                    ActionChains(self.driver).move_to_element(clickable).click().perform()
                    self.log('[Google OAuth] 👤 Clicked account via ActionChains')
                    return True
                except Exception:
                    pass

                try:
                    clickable.click()
                    self.log('[Google OAuth] 👤 Clicked account via Selenium native click')
                    return True
                except Exception:
                    pass
            except Exception:
                continue

        js_result = self.driver.execute_script("""
            const target = (arguments[0] || '').toLowerCase().trim();
            const prefix = (arguments[1] || '').toLowerCase().trim();

            const allEls = Array.from(document.querySelectorAll('div, span, li, p, a'));
            let match = null;

            for (const el of allEls) {
                const txt = (el.innerText || '').toLowerCase().trim();
                if (txt.includes('another account')) continue;
                if ((target && txt.includes(target)) || (prefix && txt.includes(prefix)) || txt.includes('@')) {
                    match = el;
                    break;
                }
            }

            if (match) {
                const clickable = match.closest('[role="link"], [role="button"], [data-identifier], [data-email], [jsaction], li, div[tabindex="0"]') || match;
                clickable.scrollIntoView({block: 'center'});
                ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(evt => {
                    clickable.dispatchEvent(new MouseEvent(evt, {bubbles: true, cancelable: true, view: window}));
                });
                try { clickable.click(); } catch(e) {}
                return 'JS click on ' + (clickable.innerText || 'account item').substring(0, 30);
            }
            return null;
        """, target_email, email_prefix)

        if js_result:
            self.log(f'[Google OAuth] 👤 {js_result}')
            return True
        return False

    def _click_consent_continue(self):
        """Click Continue / Allow button on Google OAuth consent screen."""
        selectors = [
            "//button[not(contains(translate(., 'CANCEL', 'cancel'), 'cancel')) and (contains(translate(., 'CONTINUE', 'continue'), 'continue') or contains(translate(., 'ALLOW', 'allow'), 'allow') or contains(translate(., 'NEXT', 'next'), 'next'))]",
            "//span[contains(translate(text(), 'CONTINUE', 'continue'), 'continue')]/ancestor::button",
            "//div[@role='button'][not(contains(translate(., 'CANCEL', 'cancel'), 'cancel')) and contains(translate(., 'CONTINUE', 'continue'), 'continue')]",
            "button[jsname='LgbsSe']",
            'button.VfPpkd-LgbsSe',
        ]
        for sel in selectors:
            try:
                found = (
                    self.driver.find_elements(By.XPATH, sel)
                    if sel.startswith('//')
                    else self.driver.find_elements(By.CSS_SELECTOR, sel)
                )
                for btn in found:
                    if btn.is_displayed():
                        coords = self.driver.execute_script("""
                            const r = arguments[0].getBoundingClientRect();
                            return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];
                        """, btn)
                        if coords and len(coords) == 2 and coords[0] > 0 and coords[1] > 0:
                            try:
                                self.driver.execute_cdp_cmd(
                                    'Input.dispatchMouseEvent',
                                    {'type': 'mouseMoved', 'x': coords[0], 'y': coords[1]},
                                )
                                time.sleep(0.04)
                                self.driver.execute_cdp_cmd(
                                    'Input.dispatchMouseEvent',
                                    {'type': 'mousePressed', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                                )
                                time.sleep(0.04)
                                self.driver.execute_cdp_cmd(
                                    'Input.dispatchMouseEvent',
                                    {'type': 'mouseReleased', 'x': coords[0], 'y': coords[1], 'button': 'left', 'clickCount': 1},
                                )
                                self.log(
                                    f'[Google OAuth] 🔘 Sent trusted CDP click on Consent button at '
                                    f'({coords[0]}, {coords[1]})'
                                )
                                return True
                            except Exception:
                                pass

                        try:
                            ActionChains(self.driver).move_to_element(btn).click().perform()
                            self.log('[Google OAuth] 🔘 Clicked Consent button via ActionChains')
                            return True
                        except Exception:
                            pass

                        try:
                            btn.click()
                            self.log('[Google OAuth] 🔘 Clicked Consent button via native click')
                            return True
                        except Exception:
                            continue
            except Exception:
                continue

        res = self.driver.execute_script("""
            const btns = Array.from(document.querySelectorAll('button, div[role="button"], input[type="submit"]'));
            for (const b of btns) {
                const txt = (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().toLowerCase();
                if (txt === 'cancel' || txt.includes('help') || txt.includes('privacy') || txt.includes('terms')) continue;
                if (txt === 'continue' || txt.includes('continue') || txt === 'allow' || txt.includes('allow') || txt === 'next') {
                    b.scrollIntoView({block: 'center'});
                    ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(evt => {
                        b.dispatchEvent(new MouseEvent(evt, {bubbles: true, cancelable: true, view: window}));
                    });
                    try { b.click(); } catch(e) {}
                    return txt;
                }
            }
            return null;
        """)
        if res:
            self.log(f"[Google OAuth] 🔘 JS clicked Consent button '{res}'")
            return True
        return False

    def _handle_google_oauth(self, timeout=60):
        """Drive Google OAuth account chooser and consent prompts across windows."""
        self.log('Handling Google OAuth for Dola...')
        main_handle = None
        try:
            main_handle = self.driver.current_window_handle
        except Exception:
            pass

        for h in list(self.driver.window_handles):
            try:
                self.driver.switch_to.window(h)
                u = (self.driver.current_url or '').lower()
                if 'auth/callback' in u or 'birthday' in (self.driver.page_source or '')[:15000].lower():
                    self.log('[Google OAuth] 🎂 Redirected to Dola auth/callback — handling birthday immediately...')
                    self._handle_dola_birthday()
                    return
            except Exception:
                continue

        popup_handle = None
        deadline = time.time() + 15
        started = False
        while time.time() < deadline:
            if getattr(self, 'stop_requested', False) or not self.driver:
                return
            for h in list(self.driver.window_handles):
                try:
                    self.driver.switch_to.window(h)
                    cur_u = (self.driver.current_url or '').lower()
                    if 'auth/callback' in cur_u:
                        self.log('[Google OAuth] 🎂 Window redirected to Dola auth/callback — handling birthday...')
                        self._handle_dola_birthday()
                        return
                    if 'accounts.google.com' in cur_u and 'myaccount.google.com' not in cur_u:
                        popup_handle = h
                        started = True
                        break
                    if 'dola.com' in cur_u and not main_handle:
                        main_handle = h
                except Exception:
                    continue
            if started:
                break
            time.sleep(0.4)

        if not started:
            self.log('No Google OAuth screen detected (proceeding on Dola).')
            for h in list(self.driver.window_handles):
                try:
                    self.driver.switch_to.window(h)
                    u = (self.driver.current_url or '').lower()
                    if 'auth/callback' in u:
                        self._handle_dola_birthday()
                        return
                    if 'dola.com' in u:
                        return
                except Exception:
                    continue
            if main_handle and main_handle in self.driver.window_handles:
                try:
                    self.driver.switch_to.window(main_handle)
                except Exception:
                    pass
            return

        start_time = time.time()
        last_account_click_time = 0
        last_consent_click_time = 0
        while (time.time() - start_time) < timeout:
            if getattr(self, 'stop_requested', False) or not self.driver:
                return
            try:
                handles = list(self.driver.window_handles)
                if popup_handle and popup_handle not in handles:
                    self.log('Google OAuth popup closed automatically.')
                    break
                if popup_handle in handles and self.driver.current_window_handle != popup_handle:
                    self.driver.switch_to.window(popup_handle)

                cur_url = (self.driver.current_url or '').lower()
                if (
                    'auth/callback' in cur_url
                    or 'birthday' in (self.driver.page_source or '')[:15000].lower()
                ):
                    self.log('[Google OAuth] 🎂 Detected Dola Auth Callback / Birthday — handling birthday...')
                    self._handle_dola_birthday()
                    break

                if 'dola.com' in cur_url and 'accounts.google.com' not in cur_url:
                    self.log('OAuth completed — redirected to Dola.com.')
                    break

                page_title = (self.driver.title or '').lower()
                page_src = (self.driver.page_source or '')[:20000].lower()
                is_chooser = (
                    ('accountchooser' in cur_url)
                    or ('choose an account' in page_title)
                    or ('choose an account' in page_src)
                    or ('sign in with google' in page_title)
                    or ('use another account' in page_src)
                    or ('select an account' in page_src)
                )
                is_consent = ('continue' in page_src) and (
                    ('privacy policy' in page_src)
                    or ('terms of service' in page_src)
                    or ('to continue to' in page_src)
                    or ('review dola.com' in page_src)
                    or ('access' in page_src)
                )

                if is_chooser and (time.time() - last_account_click_time) > 3.0:
                    clicked = self._click_account_in_chooser()
                    if clicked:
                        last_account_click_time = time.time()
                        time.sleep(2.0)
                        continue

                if is_consent and (time.time() - last_consent_click_time) > 3.0:
                    self.log('[Google OAuth] 📜 Google Consent screen detected (Sign in to dola.com). Scrolling down...')
                    try:
                        self.driver.execute_script(
                            "window.scrollTo({top: document.body.scrollHeight, behavior: 'smooth'});"
                        )
                        time.sleep(1.5)
                    except Exception:
                        pass
                    clicked_c = self._click_consent_continue()
                    if clicked_c:
                        last_consent_click_time = time.time()
                        time.sleep(3.0)
                        continue
            except Exception as e:
                if 'no such window' in str(e).lower():
                    self.log('Google OAuth window closed.')
                    break
            time.sleep(0.8)

        try:
            dola_found = False
            for h in list(self.driver.window_handles):
                try:
                    self.driver.switch_to.window(h)
                    u = (self.driver.current_url or '').lower()
                    if 'dola.com' in u:
                        dola_found = True
                        if 'auth/callback' in u:
                            self._handle_dola_birthday()
                        break
                except Exception:
                    continue
            if not dola_found and main_handle and main_handle in self.driver.window_handles:
                self.driver.switch_to.window(main_handle)
            self.log(f"Active window URL: {(self.driver.current_url or '')[:60]}")
        except Exception as e:
            self.log(f'Window switch notice: {e}')

    @staticmethod
    def _unique_path(path):
        base, ext = os.path.splitext(path)
        n = 1
        candidate = path
        while True:
            try:
                fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return candidate
            except FileExistsError:
                n += 1
                candidate = f'{base}_{n}{ext}'

    def extract_dola_cookies(self, save_folder, profile_folder=None, cookie_format='json'):
        """Extract authenticated dola.com cookies and save as TXT and/or JSON."""
        fmt = (cookie_format or 'json').lower()
        self.log(f'Extracting dola.com cookies (Format: {fmt.upper()})...')

        try:
            for h in list(self.driver.window_handles):
                try:
                    self.driver.switch_to.window(h)
                    if 'dola.com' in (self.driver.current_url or '').lower():
                        break
                except Exception:
                    continue
        except Exception:
            pass

        cookies = []
        for _ in range(3):
            try:
                cookies = self.driver.get_cookies()
                if cookies:
                    break
            except Exception:
                time.sleep(0.4)

        if not cookies:
            self.log('WARNING: No cookies found for dola.com!')
            return None

        cookie_names = {c.get('name') for c in cookies}
        has_auth = any(k in cookie_names for k in ('sessionid', 'uid_tt_ss', 'sid_ucp_v1', 'oauth_token'))
        if not has_auth:
            self.log(
                '⚠️ WARNING: Session has no Dola authentication tokens (sessionid/uid_tt_ss). '
                'Skipping invalid guest cookies export!'
            )
            return None

        os.makedirs(save_folder, exist_ok=True)
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        if profile_folder:
            parts = os.path.basename(os.path.normpath(profile_folder)).split('_')
            if len(parts) >= 2 and parts[0] == 'Profile':
                timestamp = f'{parts[0]}_{parts[1]}_{timestamp}'

        saved_paths = []
        if fmt in ('text', 'txt', 'both'):
            filename = f'www.dola.com_cookies_{timestamp}.txt'
            filepath = self._unique_path(os.path.join(save_folder, filename))
            lines = [
                '# Netscape HTTP Cookie File\n',
                '# https://curl.se/docs/http-cookies.html\n',
                '# This file was generated automatically.\n\n',
            ]
            for cookie in cookies:
                domain = cookie.get('domain', '')
                include_subdomains = 'TRUE' if domain.startswith('.') else 'FALSE'
                path = cookie.get('path', '/')
                secure = 'TRUE' if cookie.get('secure', False) else 'FALSE'
                expiry = str(int(cookie.get('expiry', 0))) if cookie.get('expiry') else '0'
                name = cookie.get('name', '')
                value = cookie.get('value', '')
                line = f'{domain}\t{include_subdomains}\t{path}\t{secure}\t{expiry}\t{name}\t{value}\n'
                lines.append(line)

            with open(filepath, 'w', encoding='utf-8') as f:
                f.writelines(lines)
            saved_paths.append(filepath)

            if profile_folder and os.path.exists(profile_folder):
                profile_cookie_txt = os.path.join(profile_folder, 'cookies.txt')
                try:
                    with open(profile_cookie_txt, 'w', encoding='utf-8') as f:
                        f.writelines(lines)
                except Exception:
                    pass

        if fmt in ('json', 'both'):
            json_filename = f'www.dola.com_cookies_{timestamp}.json'
            json_filepath = self._unique_path(os.path.join(save_folder, json_filename))
            with open(json_filepath, 'w', encoding='utf-8') as f:
                json.dump(cookies, f, indent=2)
            saved_paths.append(json_filepath)

            if profile_folder and os.path.exists(profile_folder):
                profile_cookie_json = os.path.join(profile_folder, 'cookies.json')
                try:
                    with open(profile_cookie_json, 'w', encoding='utf-8') as f:
                        json.dump(cookies, f, indent=2)
                except Exception:
                    pass

        primary_saved = saved_paths[0] if saved_paths else None
        self.log(f"Cookies saved ({fmt.upper()}): {', '.join(saved_paths)}")
        self.log(f'Total cookies: {len(cookies)}')
        return primary_saved

    def _find_and_click_button(self, texts):
        """Find first visible button matching any label in `texts` and click it."""
        for text in texts:
            try:
                low = text.lower()
                btn = self.driver.find_element(
                    By.XPATH,
                    f"//button[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')] | "
                    f"//div[@role='button' and contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')] | "
                    f"//input[(@type='submit' or @type='button') and contains(translate(@value, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')] | "
                    f"//a[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')] | "
                    f"//span[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')]/parent::button | "
                    f"//span[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), '{low}')]/ancestor::div[@role='button']",
                )
                if btn.is_displayed():
                    try:
                        self.real_mouse_click(btn)
                    except Exception:
                        try:
                            btn.click()
                        except ElementClickInterceptedException:
                            self.driver.execute_script('arguments[0].click();', btn)
                    return True
            except NoSuchElementException:
                continue
        return False

    def _save_screenshot(self, name):
        try:
            path = os.path.join(os.path.dirname(__file__), f'screenshot_{name}.png')
            self.driver.save_screenshot(path)
            self.log(f'Screenshot saved: {path}')
        except Exception:
            pass

    def get_current_url(self):
        if self.driver:
            return self.driver.current_url
        return ''

    def get_page_source(self):
        if self.driver:
            return self.driver.page_source
        return ''

    def login_existing_google_account(self, email, password, status_callback=None):
        """Log into Google Cloud Console using an existing Gmail account."""
        self.email = email

        def _cb(msg):
            self.log(msg)
            if status_callback:
                try:
                    status_callback(msg)
                except Exception:
                    pass

        def _type_human(element, text):
            try:
                element.click()
                time.sleep(random.uniform(0.15, 0.25))
                for char in text:
                    element.send_keys(char)
                    time.sleep(random.uniform(0.03, 0.07))
                time.sleep(random.uniform(0.2, 0.4))
            except Exception:
                element.send_keys(text)

        def _is_logged_in_to_cloud():
            try:
                cur_url = (self.driver.current_url or '').lower()
                if (
                    cur_url.startswith('https://console.cloud.google.com')
                    and 'accounts.google.com' not in cur_url
                    and 'signin' not in cur_url
                    and 'identifier' not in cur_url
                    and 'error' not in cur_url
                ):
                    return True
            except Exception:
                pass
            return False

        if self.stop_requested or not self.driver:
            return False

        _cb(f'Navigating to Google Cloud for {email}...')
        if _is_logged_in_to_cloud():
            _cb(f'✅ Already logged into Google Cloud Console ({email})!')
            return True

        try:
            cur_url = (self.driver.current_url or '').lower()
            page_title = (self.driver.title or '').lower()
            if (
                'accounts.google.com' not in cur_url
                or 'error' in cur_url
                or '400' in page_title
                or 'malformed' in cur_url
            ):
                self.driver.get(
                    'https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fconsole.cloud.google.com%2F'
                )
                time.sleep(2.0)
        except Exception:
            pass

        if _is_logged_in_to_cloud():
            _cb(f'✅ Already logged into Google Cloud Console ({email})!')
            return True

        _cb('Searching for email input field...')
        email_input = None
        selectors = [
            'input#identifierId',
            "input[name='identifier']",
            "input[type='email']",
            "input[name='login_hint']",
        ]
        t0 = time.time()
        while (time.time() - t0) < 15:
            if self.stop_requested or not self.driver:
                return False
            for sel in selectors:
                try:
                    found = self.driver.find_elements(By.CSS_SELECTOR, sel)
                    for el in found:
                        if el.is_displayed():
                            email_input = el
                            break
                    if email_input:
                        break
                except Exception:
                    continue
            if email_input:
                break
            time.sleep(0.5)

        if not email_input:
            if self.driver.find_elements(By.CSS_SELECTOR, "input[name='Passwd'], input[type='password']"):
                _cb('Password field already visible. Proceeding to password...')
            elif _is_logged_in_to_cloud():
                _cb(f'✅ Already logged into Google Cloud ({email})!')
                return True
            else:
                _cb('❌ Could not find email input on Google Sign-In page.')
                return False
        else:
            try:
                email_input.clear()
            except Exception:
                pass
            _type_human(email_input, email)
            _cb('Submitting email...')
            clicked_next = False
            for n_sel in (
                '#identifierNext',
                "button[jsname='LgbsSe']",
                "//button[contains(., 'Next')]",
                "//span[text()='Next']/ancestor::button",
            ):
                try:
                    btn = (
                        self.driver.find_element(By.XPATH, n_sel)
                        if n_sel.startswith('//')
                        else self.driver.find_element(By.CSS_SELECTOR, n_sel)
                    )
                    if btn.is_displayed():
                        btn.click()
                        clicked_next = True
                        break
                except Exception:
                    continue
            if not clicked_next:
                email_input.send_keys(Keys.ENTER)

        _cb('Email submitted. Waiting 2.5s for password field...')
        time.sleep(2.5)
        try:
            page_src = (self.driver.page_source or '').lower()
            if "couldn't find this account" in page_src or "couldn't find your google account" in page_src:
                _cb(f"❌ Google Error: Account '{email}' not found or invalid.")
                return False
        except Exception:
            pass

        _cb('Waiting for password field to appear...')
        pwd_input = None
        t_pwd = time.time()
        while (time.time() - t_pwd) < 30:
            if self.stop_requested or not self.driver:
                return False
            try:
                found = self.driver.find_elements(
                    By.CSS_SELECTOR, "input[name='Passwd'], input[name='password'], input[type='password']"
                )
                for el in found:
                    if el.is_displayed():
                        pwd_input = el
                        break
                if pwd_input:
                    break
            except Exception:
                pass
            time.sleep(0.3)

        if not pwd_input:
            page_src = (self.driver.page_source or '').lower()
            if "couldn't find this account" in page_src or "couldn't find your google account" in page_src:
                _cb(f"❌ Google Error: Account '{email}' not found or invalid.")
                return False
            _cb('⚠️ Password field did not appear automatically. Check browser for prompts.')
        else:
            _cb('Entering password (masked)...')
            try:
                pwd_input.clear()
            except Exception:
                pass
            _type_human(pwd_input, password)

            clicked_pwd = False
            for p_sel in (
                '#passwordNext',
                "button[jsname='LgbsSe']",
                "//button[contains(., 'Next')]",
                "//span[text()='Next']/ancestor::button",
            ):
                try:
                    btn = (
                        self.driver.find_element(By.XPATH, p_sel)
                        if p_sel.startswith('//')
                        else self.driver.find_element(By.CSS_SELECTOR, p_sel)
                    )
                    if btn.is_displayed():
                        btn.click()
                        clicked_pwd = True
                        break
                except Exception:
                    continue
            if not clicked_pwd:
                pwd_input.send_keys(Keys.ENTER)
            _cb("✅ Password submitted. Waiting 2.5s and checking for 'I understand' / prompts...")
            time.sleep(2.5)

        _cb('Waiting for Google Cloud console verification...')
        deadline = time.time() + 60
        logged_in = False
        while time.time() < deadline:
            if self.stop_requested or not self.driver:
                return False
            try:
                cur_url = (self.driver.current_url or '').lower()
                page_src = (self.driver.page_source or '')[:25000].lower()
                if _is_logged_in_to_cloud():
                    logged_in = True
                    break

                if 'speedbump' in cur_url or 'workspaceterms' in cur_url or 'understand' in page_src:
                    understand_selectors = [
                        "//button[contains(., 'I understand') or contains(., 'I Understand')]",
                        "//span[contains(text(), 'understand') or contains(text(), 'Understand')]/ancestor::button",
                        "//button[contains(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'understand')]",
                        "button[jsname='LgbsSe']",
                        'button.VfPpkd-LgbsSe',
                    ]
                    clicked_u = False
                    for u_sel in understand_selectors:
                        try:
                            btns = (
                                self.driver.find_elements(By.XPATH, u_sel)
                                if u_sel.startswith('//')
                                else self.driver.find_elements(By.CSS_SELECTOR, u_sel)
                            )
                            for btn in btns:
                                if btn.is_displayed():
                                    _cb("[Google Account] 📝 Auto-clicking 'I understand' on Workspace terms...")
                                    try:
                                        self.driver.execute_script('arguments[0].scrollIntoView(true);', btn)
                                        time.sleep(0.3)
                                        self.driver.execute_script('arguments[0].click();', btn)
                                    except Exception:
                                        btn.click()
                                    time.sleep(2.5)
                                    clicked_u = True
                                    break
                            if clicked_u:
                                break
                        except Exception:
                            continue

                not_now_btns = self.driver.find_elements(
                    By.XPATH,
                    "//button[contains(., 'Not now')] | "
                    "//button[contains(., 'Confirm')] | "
                    "//button[contains(., 'I agree')] | "
                    "//button[contains(., 'Agree and continue')] | "
                    "//button[contains(., 'Continue')]",
                )
                for btn in not_now_btns:
                    try:
                        if btn.is_displayed():
                            self.driver.execute_script('arguments[0].click();', btn)
                            time.sleep(2)
                            break
                    except Exception:
                        continue

                if 'wrong password' in page_src or 'incorrect password' in page_src:
                    _cb(f"❌ Google Error: Incorrect password for account '{email}'!")
                    return False

                challenges = [
                    '2-step verification',
                    "verify it's you",
                    'check your phone',
                    'tap yes',
                    'enter the code',
                    'security code',
                    'google prompt',
                ]
                for ch in challenges:
                    if ch in page_src:
                        _cb(
                            f"⚠️ [Google 2FA] Security prompt detected: '{ch.upper()}'. "
                            f"Please complete in browser!"
                        )
                        break
            except Exception:
                pass

            for _ in range(15):
                if self.stop_requested or not self.driver:
                    return False
                time.sleep(0.1)

        if logged_in:
            _cb(f'✅ Google Cloud logged in successfully ({email})!')
            return True
        _cb(f'ℹ️ Login submitted for {email}. Browser kept open for your manual continuation.')
        return True
