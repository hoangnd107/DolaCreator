"""
DolaCreator & Chrome Profile Manager
TempMail / Custom Domain / Firefox Relay -> Google Signup -> OTP -> Dola.com -> Cookies

Features:
- Real Google Chrome support with persistent profile directories
- Custom profile paths across any drive (D:\\, E:\\, F:\\, C:\\, etc.)
- Bulk account creator & Existing Gmail vault batch login
- Interactive Chrome Manager tab:
  * Open profiles individually or in bulk in Real Chrome
  * Multi-select, search, filter, delete, folder & cookies shortcuts
"""

import os
import re
import sys

if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')

for _p in (
    os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else '',
    os.path.dirname(os.path.abspath(__file__)),
):
    if _p and os.path.exists(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import json
import queue
import random
import string
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from tkinter import filedialog, messagebox

import customtkinter as ctk
import psutil

from browser_automation import BrowserAutomation
from chrome_manager import (
    ChromeProfileManager,
    find_default_chrome_binary,
    get_default_profiles_dir,
)
from domain_email_service import (
    CloudflareDomainGmailService,
    CustomDomainIMAPService,
    GoDaddyMailService,
    HostingerMailService,
)
from gmail_credential_manager import default_credential_manager
from relay_service import RelayAndGmailService, load_config, save_config
from tempmail_tool import TempMailService
from window_layout import compute_layout

ctk.set_appearance_mode('dark')
ctk.set_default_color_theme('blue')

_T = ctk.ThemeManager.theme
_T['CTkFont']['family'] = 'Segoe UI'
for _name, _radius in (
    ('CTkButton', 8),
    ('CTkEntry', 8),
    ('CTkOptionMenu', 8),
    ('CTkFrame', 10),
    ('CTkScrollableFrame', 10),
    ('CTkTextbox', 8),
    ('CTkTabview', 12),
    ('CTkSegmentedButton', 8),
    ('CTkLabel', 6),
):
    if _name in _T:
        _T[_name]['corner_radius'] = _radius
_T['CTkButton']['border_width'] = 0

COLORS = {
    'bg_dark': ('#f5f4ee', '#262624'),
    'bg_card': ('#faf9f5', '#2e2e2b'),
    'bg_card_hover': ('#e9e7de', '#4a4944'),
    'bg_section': ('#efede5', '#383835'),
    'input_bg': ('#ffffff', '#2b2b28'),
    'border': ('#dedbd0', '#5a5953'),
    'divider': ('#e3e0d6', '#3d3d39'),
    'accent': ('#d9825f', '#d97757'),
    'accent_hover': ('#cc7350', '#e58a6c'),
    'accent_2': ('#b5593a', '#e8a284'),
    'success': ('#2b2a26', '#ece9e1'),
    'warning': ('#b5593a', '#e8a284'),
    'error': ('#c8694a', '#d97757'),
    'btn_success': ('#d9825f', '#d97757'),
    'btn_success_hover': ('#cc7350', '#e58a6c'),
    'btn_warning': ('#e4e0d4', '#52514b'),
    'btn_warning_hover': ('#d6d1c3', '#63625b'),
    'btn_danger': ('#e4e0d4', '#52514b'),
    'btn_danger_hover': ('#d6d1c3', '#63625b'),
    'btn_danger_soft': ('#e9e7de', '#47463f'),
    'notice_bg': ('#f7e9e1', '#3d332e'),
    'pill_ok_bg': ('#f3e1d8', '#4a342c'),
    'pill_ok_fg': ('#b5593a', '#e8a284'),
    'pill_idle_bg': ('#e9e7de', '#3a3a36'),
    'pill_idle_fg': ('#67645b', '#bab5a9'),
    'text': ('#2b2a26', '#ece9e1'),
    'text_dim': ('#67645b', '#bab5a9'),
    'text_muted': ('#8a8579', '#9a9589'),
    'text_primary': ('#2b2a26', '#ece9e1'),
}

_EMOJI_RE = re.compile('[𐀀-\U0010ffff☀-➿⌀-⏿⭐️\u200d]')


def _clean_status(text):
    return re.sub(r'\s{2,}', '  ', _EMOJI_RE.sub('', str(text))).strip()


def generate_name():
    first_names = (
        'James', 'John', 'Robert', 'Michael', 'David', 'William', 'Richard', 'Joseph',
        'Thomas', 'Charles', 'Emma', 'Olivia', 'Ava', 'Sophia', 'Isabella', 'Mia',
        'Charlotte', 'Amelia', 'Lucas', 'Liam', 'Noah', 'Oliver', 'Elijah', 'Mateo',
    )
    last_names = (
        'Smith', 'Johnson', 'Williams', 'Brown', 'Jones', 'Garcia', 'Miller', 'Davis',
        'Martinez', 'Anderson', 'Taylor', 'Thomas', 'Moore', 'Jackson', 'Martin',
        'Lee', 'Harris', 'Clark',
    )
    return random.choice(first_names), random.choice(last_names)


def generate_password():
    chars = string.ascii_letters + string.digits + '!@#$%'
    pwd = (
        random.choice(string.ascii_uppercase)
        + random.choice(string.ascii_lowercase)
        + random.choice(string.digits)
        + random.choice('!@#$%')
        + ''.join(random.choices(chars, k=12))
    )
    return ''.join(random.sample(pwd, len(pwd)))


class TabHost(ctk.CTkFrame):
    """
    Flat tab bar + stacked pages.
    Top bar contains: Start/Stop controls on the left, Tab buttons + Close all on the right.
    """

    def __init__(self, master, command=None):
        super().__init__(master, fg_color=COLORS['bg_card'], corner_radius=12)
        self._command = command
        self._pages = {}
        self._current = None
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.top_bar = ctk.CTkFrame(self, fg_color='transparent')
        self.top_bar.grid(row=0, column=0, sticky='ew', padx=10, pady=(6, 4))

        self._left_actions = ctk.CTkFrame(self.top_bar, fg_color='transparent')
        self._left_actions.pack(side='left')

        self._right_actions = ctk.CTkFrame(self.top_bar, fg_color='transparent')
        self._right_actions.pack(side='right')

        self._bar = ctk.CTkSegmentedButton(
            self._right_actions,
            values=[],
            command=self.set,
            width=280,
            height=34,
            border_width=3,
            corner_radius=10,
            font=ctk.CTkFont(size=12, weight='bold'),
            fg_color=COLORS['bg_section'],
            selected_color=COLORS['accent'],
            selected_hover_color=COLORS['accent_hover'],
            unselected_color=COLORS['bg_section'],
            unselected_hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
        )
        self._bar.pack(side='left', padx=(0, 8))

        self._side = self._right_actions
        self._stack = ctk.CTkFrame(self, fg_color='transparent')
        self._stack.grid(row=1, column=0, sticky='nsew', padx=4, pady=(0, 4))
        self._stack.grid_rowconfigure(0, weight=1)
        self._stack.grid_columnconfigure(0, weight=1)

    def add_refresh_action(self, text, command):
        btn = ctk.CTkButton(
            self._right_actions,
            text=text,
            command=command,
            width=88,
            height=34,
            corner_radius=10,
            font=ctk.CTkFont(size=12, weight='bold'),
            fg_color=COLORS['bg_section'],
            hover_color=COLORS['bg_card_hover'],
            border_width=1,
            border_color=COLORS['border'],
            text_color=COLORS['text'],
        )
        btn.pack(side='left', padx=(0, 8), before=self._bar)
        return btn

    def add_action(self, text, command):
        btn = ctk.CTkButton(
            self._side,
            text=text,
            command=command,
            width=88,
            height=34,
            font=ctk.CTkFont(size=12, weight='bold'),
            fg_color=COLORS['btn_warning'],
            hover_color=COLORS['btn_warning_hover'],
            text_color=COLORS['text'],
            text_color_disabled=COLORS['text_muted'],
        )
        btn.pack(side='left')
        return btn

    def add(self, name):
        page = ctk.CTkFrame(self._stack, fg_color=COLORS['bg_card'], corner_radius=0)
        self._pages[name] = page
        self._bar.configure(values=list(self._pages))
        page.grid(row=0, column=0, sticky='nsew')
        if len(self._pages) > 1:
            page.grid_remove()
        else:
            self._current = name
        return page

    def set(self, name):
        if name not in self._pages:
            return
        self._current = name
        for p_name, page in self._pages.items():
            if p_name == name:
                page.grid(row=0, column=0, sticky='nsew')
                page.tkraise()
            else:
                page.grid_remove()
        self._bar.set(name)
        if self._command:
            self.after(10, self._command)

    def get(self):
        return self._current


EMAIL_PROVIDERS = [
    ('cloudflare_gmail', 'Cloudflare Custom Domains + Gmail (5 Domains Auto-Rotate)'),
    ('hostinger', 'Hostinger (Custom Domain API / IMAP)'),
    ('godaddy', 'GoDaddy (Custom Domain M365 / IMAP)'),
    ('custom_imap', 'Custom Domain (Universal IMAP)'),
    ('tempmail_org', 'Temp-Mail.org (Live Web - Recommended)'),
    ('tempmail_io', 'Temp-Mail.io (Public API)'),
    ('mailtm', 'Mail.tm (Public API)'),
    ('maildrop', 'Maildrop (Public API)'),
    ('tenmin', '10MinuteMail (Public API)'),
    ('guerrilla', 'Guerrilla Mail (Public API)'),
    ('auto', 'Auto - rotate all APIs'),
]


def _provider_label(key):
    return dict(EMAIL_PROVIDERS).get(key, EMAIL_PROVIDERS[0][1])


def _provider_key(label):
    for key, text in EMAIL_PROVIDERS:
        if text == label:
            return key
    if 'Cloudflare' in label:
        return 'cloudflare_gmail'
    if 'Hostinger' in label:
        return 'hostinger'
    if 'GoDaddy' in label:
        return 'godaddy'
    if 'Custom Domain' in label:
        return 'custom_imap'
    if 'Firefox Relay' in label:
        return 'firefox_relay'
    return 'cloudflare_gmail'


def _resource_path(name):
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


class DolaCreatorApp(ctk.CTk):
    def __init__(self):
        if sys.platform == 'win32':
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('dolacreator.app')
            except Exception:
                pass
            try:
                p = psutil.Process()
                p.nice(getattr(psutil, 'ABOVE_NORMAL_PRIORITY_CLASS', 32768))
            except Exception:
                pass

        super().__init__()
        self.title('DolaCreator')
        self.after(300, self._apply_icon)
        self.geometry('1080x730')
        self.minsize(980, 660)
        self.configure(fg_color=COLORS['bg_dark'])

        self.cfg = load_config()
        saved_theme = self.cfg.get('appearance_mode', 'Dark')
        if saved_theme not in ('Light', 'Dark'):
            saved_theme = 'Dark'
        ctk.set_appearance_mode(saved_theme)
        self.appearance_var = ctk.StringVar(value=saved_theme)

        self.is_running = False
        self._stop_event = threading.Event()
        self.mail_service = None
        self.browser = None
        self.current_email = None
        self.current_otp = None
        self.active_profile_path = None

        profiles_dir = self.cfg.get('chrome_profiles_dir') or get_default_profiles_dir()
        chrome_bin = self.cfg.get('chrome_binary') or find_default_chrome_binary()
        self.chrome_mgr = ChromeProfileManager(profiles_dir=profiles_dir, chrome_binary=chrome_bin)

        self.total_accounts_target = 1
        self.current_account_index = 0
        self.thread_count = self.cfg.get('thread_count', 4)
        self.thread_statuses = {}
        self.thread_lock = threading.Lock()
        self.active_thread_browsers = {}
        self._thread_pause_events = {}
        self._proceed_events = {}
        self.browser_registry = {}
        self.thread_pause_buttons = {}
        self.thread_retry_buttons = {}
        self.saved_cookies_profiles = set()
        self._generated_cookies_cache = {}
        self.save_all_cookies_btn = None
        self.generate_cookies_btn = None
        self._thread_pool = None

        self.selected_profile_pids = set()
        self.profile_checkbox_vars = {}

        self.cred_mgr = default_credential_manager
        self.account_source_var = ctk.StringVar(value='Create New Account')
        self.profile_mapping_menus = {}

        self._ui_queue = queue.Queue()
        self._pending_log_lines = []
        self._log_flush_scheduled = False
        self._log_lock = threading.Lock()
        self._closing = False

        self._build_ui()
        self.after(150, lambda: self._style_button_contrast(self))
        self.after(60, self._drain_ui_queue)

    def _apply_icon(self):
        try:
            self.iconbitmap(_resource_path('app_icon.ico'))
        except Exception:
            pass

    def _build_ui(self):
        header_frame = ctk.CTkFrame(self, fg_color='transparent')
        header_frame.pack(fill='x', padx=12, pady=(6, 0))

        ctk.CTkLabel(
            header_frame,
            text='DolaCreator',
            font=ctk.CTkFont(size=16, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left')

        self.theme_picker = ctk.CTkSegmentedButton(
            header_frame,
            values=['Light', 'Dark'],
            variable=self.appearance_var,
            command=ctk.set_appearance_mode,
            width=110,
            height=26,
            border_width=2,
            fg_color=COLORS['bg_section'],
            selected_color=COLORS['accent'],
            selected_hover_color=COLORS['accent_hover'],
            unselected_color=COLORS['bg_section'],
            unselected_hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
        )
        self.theme_picker.pack(side='right')

        self._build_status_bar()
        self.tabview = TabHost(self, command=self._on_tab_change)
        self.tabview.pack(fill='both', expand=True, padx=10, pady=(6, 6))

        self.tab_creator = self.tabview.add('Create')
        self.tab_manager = self.tabview.add('Profiles')
        self.tab_settings = self.tabview.add('Settings')

        self.refresh_btn = self.tabview.add_refresh_action('🔄 Refresh', self._refresh_all_tool)
        self.close_all_btn = self.tabview.add_action('Close all', self._close_all_chrome)
        self.tabview.set('Create')

        self._build_creator_tab(self.tab_creator)
        self._build_manager_tab(self.tab_manager)
        self._build_settings_tab(self.tab_settings)

    def _build_creator_tab(self, parent):
        grid_frame = ctk.CTkFrame(parent, fg_color='transparent')
        grid_frame.pack(fill='both', expand=True, padx=6, pady=4)
        grid_frame.grid_columnconfigure(0, weight=6)
        grid_frame.grid_columnconfigure(1, weight=5, minsize=280)
        grid_frame.grid_rowconfigure(0, weight=1)

        left_shell = ctk.CTkFrame(grid_frame, fg_color=COLORS['bg_card'], corner_radius=10)
        left_shell.grid(row=0, column=0, sticky='nsew', padx=(0, 5))
        self._build_creator_actions(left_shell)

        left_col = ctk.CTkFrame(left_shell, fg_color='transparent')
        left_col.pack(fill='both', expand=True, padx=8, pady=(0, 8))
        self._creator_left_col = left_col
        self._build_creator_panel(left_col)

        right_col = ctk.CTkFrame(grid_frame, fg_color=COLORS['bg_card'], corner_radius=12)
        right_col.grid(row=0, column=1, sticky='nsew', padx=(5, 0))
        self._build_log_panel(right_col)

    def _build_creator_actions(self, parent):
        self.start_btn = ctk.CTkButton(
            self.tabview._left_actions,
            text='Start Creation',
            width=220,
            height=34,
            font=ctk.CTkFont(size=13, weight='bold'),
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            text_color='#ffffff',
            text_color_disabled=('#6b746e', '#a5afa8'),
            command=self._start_process,
        )
        self.start_btn.pack(side='left', padx=(0, 6))

        self.stop_btn = ctk.CTkButton(
            self.tabview._left_actions,
            text='Stop',
            width=85,
            height=34,
            font=ctk.CTkFont(size=13, weight='bold'),
            fg_color=COLORS['btn_danger_soft'],
            hover_color=COLORS['btn_danger_hover'],
            text_color=COLORS['text'],
            text_color_disabled=COLORS['text_muted'],
            state='disabled',
            command=self._stop_process,
        )
        self.stop_btn.pack(side='left')

        self.progress = ctk.CTkProgressBar(
            parent,
            fg_color=COLORS['bg_dark'],
            progress_color=COLORS['accent'],
            height=3,
        )
        self.progress.set(0)

    def _build_creator_panel(self, parent):
        setup_box = ctk.CTkFrame(parent, fg_color=COLORS['bg_section'])
        setup_box.pack(fill='x', pady=(0, 6))

        source_bar = ctk.CTkFrame(setup_box, fg_color='transparent')
        source_bar.pack(fill='x', padx=10, pady=(6, 2))
        ctk.CTkLabel(
            source_bar,
            text='Account Source:',
            font=ctk.CTkFont(size=11, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left', padx=(0, 8))

        self.source_selector = ctk.CTkSegmentedButton(
            source_bar,
            values=['Create New Account', 'Use Existing Gmail Account'],
            variable=self.account_source_var,
            command=self._on_account_source_change,
            height=26,
            font=ctk.CTkFont(size=11, weight='bold'),
            selected_color=COLORS['accent'],
            selected_hover_color=COLORS['accent_hover'],
        )
        self.source_selector.pack(side='left', fill='x', expand=True)

        self.create_new_panel = ctk.CTkFrame(setup_box, fg_color='transparent')
        self.create_new_panel.pack(fill='x', padx=10, pady=(4, 6))
        self.account_count_var = ctk.StringVar(value=str(self.cfg.get('account_count', 4)))
        self.thread_count_var = ctk.StringVar(value=str(self.thread_count))
        self._build_stepper(
            self.create_new_panel,
            'Accounts',
            self.account_count_var,
            self._decrement_account_count,
            self._increment_account_count,
        )
        ctk.CTkFrame(self.create_new_panel, fg_color='transparent', width=14, height=1).pack(side='left')
        self._build_stepper(
            self.create_new_panel,
            'Threads',
            self.thread_count_var,
            self._decrement_thread_count,
            self._increment_thread_count,
        )
        self.thread_count_var.trace_add('write', self._on_thread_count_var_change)

        self.existing_gmail_panel = ctk.CTkFrame(setup_box, fg_color='transparent')
        self._build_existing_gmail_ui(self.existing_gmail_panel)

        self.thread_status_frame = ctk.CTkFrame(parent, fg_color=COLORS['bg_section'])
        self.thread_status_frame.pack(fill='both', expand=True)

        header = ctk.CTkFrame(self.thread_status_frame, fg_color='transparent')
        header.pack(fill='x', padx=10, pady=(8, 2))
        ctk.CTkLabel(
            header,
            text='Threads',
            font=ctk.CTkFont(size=12, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left')

        self.proceed_btn = ctk.CTkButton(
            header,
            text='Proceed to Dola',
            width=150,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['btn_warning'],
            hover_color=COLORS['btn_warning_hover'],
            text_color=COLORS['text'],
            text_color_disabled=COLORS['text_muted'],
            state='normal',
            command=self._proceed_all_threads,
        )
        self.proceed_btn.pack(side='right')

        actions = ctk.CTkFrame(self.thread_status_frame, fg_color='transparent')
        actions.pack(fill='x', padx=10, pady=(2, 4))
        for col in range(5):
            actions.grid_columnconfigure(col, weight=1, uniform='thread_actions')

        def _action_btn(col, text, command, attr, fg=None, hover=None):
            btn = ctk.CTkButton(
                actions,
                text=text,
                height=28,
                command=command,
                font=ctk.CTkFont(size=11, weight='bold'),
                fg_color=fg or COLORS['btn_warning'],
                hover_color=hover or COLORS['btn_warning_hover'],
                text_color=COLORS['text'],
            )
            btn.grid(row=0, column=col, sticky='ew', padx=(0 if col == 0 else 4, 0))
            setattr(self, attr, btn)

        _action_btn(0, 'Refresh Dola', self._refresh_all_dola, 'refresh_all_btn')
        _action_btn(
            1,
            'Generate Cookies',
            self._generate_all_cookies,
            'generate_cookies_btn',
            COLORS['accent'],
            COLORS['accent_hover'],
        )
        _action_btn(
            2,
            'Save All Cookies (0)',
            self._save_all_cookies,
            'save_all_cookies_btn',
            COLORS['bg_card'],
            COLORS['bg_card'],
        )
        _action_btn(3, 'Pause all', self._pause_all_threads, 'pause_all_btn')
        _action_btn(4, 'Resume all', self._resume_all_threads, 'resume_all_btn')
        self.save_all_cookies_btn.configure(state='disabled')

        self.threads_progress_frame = ctk.CTkFrame(self.thread_status_frame, fg_color='transparent')
        self.threads_progress_frame.pack(fill='x', padx=10, pady=(4, 2))
        prog_top = ctk.CTkFrame(self.threads_progress_frame, fg_color='transparent')
        prog_top.pack(fill='x', pady=(0, 2))

        self.threads_progress_label = ctk.CTkLabel(
            prog_top,
            text='Ready',
            font=ctk.CTkFont(size=11, weight='bold'),
            text_color=COLORS['text_dim'],
        )
        self.threads_progress_label.pack(side='left')

        self.threads_progress_percent = ctk.CTkLabel(
            prog_top,
            text='',
            font=ctk.CTkFont(size=11),
            text_color=COLORS['accent'],
        )
        self.threads_progress_percent.pack(side='right')

        self.open_folder_btn = ctk.CTkButton(
            prog_top,
            text='📂 Open Folder',
            width=85,
            height=20,
            font=ctk.CTkFont(size=10, weight='bold'),
            fg_color=COLORS['btn_warning'],
            hover_color=COLORS['btn_warning_hover'],
            command=self._open_cookie_folder,
        )
        self.open_folder_btn.pack(side='right', padx=(0, 6))

        self.threads_progress_bar = ctk.CTkProgressBar(
            self.threads_progress_frame,
            fg_color=COLORS['bg_card'],
            progress_color=COLORS['accent'],
            height=6,
            corner_radius=3,
        )
        self.threads_progress_bar.set(0)
        self.threads_progress_bar.pack(fill='x')

        self.thread_cards_container = ctk.CTkScrollableFrame(
            self.thread_status_frame,
            fg_color='transparent',
            scrollbar_button_color=COLORS['border'],
            scrollbar_button_hover_color=COLORS['accent'],
        )
        self.thread_cards_container.pack(fill='both', expand=True, padx=4, pady=(0, 6))
        self.thread_card_labels = {}
        self.thread_card_frames = {}

        self.first_name_var = ctk.StringVar()
        self.last_name_var = ctk.StringVar()
        self.password_var = ctk.StringVar()

    def _build_existing_gmail_ui(self, parent):
        row_btns = ctk.CTkFrame(parent, fg_color='transparent')
        row_btns.pack(fill='x', pady=(2, 3))

        ctk.CTkButton(
            row_btns,
            text='Open Accounts TXT',
            width=145,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color='#1f538d',
            hover_color='#14375e',
            text_color='#ffffff',
            command=self._open_accounts_txt_file,
        ).pack(side='left', padx=(0, 6))

        ctk.CTkButton(
            row_btns,
            text='Sync TXT',
            width=85,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            text_color='#ffffff',
            command=self._sync_txt_accounts,
        ).pack(side='left', padx=(0, 6))

        acc_count = len(self.cred_mgr.list_accounts())
        self.manage_accounts_btn = ctk.CTkButton(
            row_btns,
            text=f'Accounts ({acc_count})',
            width=120,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['bg_card'],
            hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
            command=self._open_account_manager_dialog,
        )
        self.manage_accounts_btn.pack(side='left')

        stats = self.cred_mgr.get_summary_stats()
        self.vault_stats_pill = ctk.CTkLabel(
            row_btns,
            text=f"✅ Done: {stats['completed']}  |  ⏳ Pending: {stats['pending']}",
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color='#182c20' if stats['completed'] > 0 else COLORS['bg_card'],
            text_color='#7bf1a8' if stats['completed'] > 0 else COLORS['text_dim'],
            corner_radius=6,
            padx=10,
            pady=3,
        )
        self.vault_stats_pill.pack(side='left', padx=(8, 0))

        row_threads = ctk.CTkFrame(parent, fg_color='transparent')
        row_threads.pack(fill='x', pady=(2, 3))
        self._build_stepper(
            row_threads,
            'Profiles / Threads:',
            self.thread_count_var,
            self._decrement_thread_count,
            self._increment_thread_count,
        )

        acc_cnt = len(self.cred_mgr.list_accounts())
        self.bulk_all_btn = ctk.CTkButton(
            row_threads,
            text=f'All Accounts ({acc_cnt})',
            width=130,
            height=26,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['accent_2'] if acc_cnt else COLORS['border'],
            hover_color=COLORS['accent_hover'],
            command=self._set_threads_to_all_accounts,
        )
        self.bulk_all_btn.pack(side='left', padx=(12, 0))

        map_header = ctk.CTkFrame(parent, fg_color='transparent')
        map_header.pack(fill='x', pady=(2, 1))
        ctk.CTkLabel(
            map_header,
            text='Profile ↔ Gmail Mapping:',
            font=ctk.CTkFont(size=11, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left')
        ctk.CTkButton(
            map_header,
            text='Auto-Map',
            width=70,
            height=22,
            font=ctk.CTkFont(size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
            command=self._auto_assign_mappings,
        ).pack(side='right', padx=(4, 0))
        ctk.CTkButton(
            map_header,
            text='Reset',
            width=50,
            height=22,
            font=ctk.CTkFont(size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
            command=self._clear_all_mappings,
        ).pack(side='right')

        self.mappings_container = ctk.CTkScrollableFrame(
            parent,
            height=135,
            fg_color='transparent',
            scrollbar_button_color=COLORS['border'],
            scrollbar_button_hover_color=COLORS['accent'],
        )
        self.mappings_container._parent_frame.configure(height=135)
        self.mappings_container._parent_frame.grid_propagate(False)
        self.mappings_container.pack(fill='x', pady=(2, 4))
        self._refresh_mappings_container()

    def _on_account_source_change(self, _value=None):
        mode = self.account_source_var.get()
        if 'Existing' in mode:
            self.create_new_panel.pack_forget()
            self.existing_gmail_panel.pack(fill='x', padx=10, pady=(4, 6))
            self.start_btn.configure(text='Start Login Accounts')
            self._refresh_mappings_container()
            acc_count = len(self.cred_mgr.list_accounts())
            self.manage_accounts_btn.configure(text=f'Accounts ({acc_count})')
        else:
            self.existing_gmail_panel.pack_forget()
            self.create_new_panel.pack(fill='x', padx=10, pady=(4, 6))
            self.start_btn.configure(text='Start Creation')
        self._refresh_proceed_btn()

    def _open_accounts_txt_file(self):
        try:
            txt_p = os.path.join(os.getcwd(), 'google_accounts.txt')
            if not os.path.exists(txt_p):
                txt_p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'google_accounts.txt')
            if not os.path.exists(txt_p):
                with open(txt_p, 'w', encoding='utf-8') as f:
                    f.write('# Format: email:password (one account per line)\n')
            os.startfile(txt_p)
            self._log('[Accounts] Opened google_accounts.txt in Notepad.')
        except Exception as e:
            self._log(f'[Accounts] Error opening file: {e}')

    def _refresh_all_tool(self):
        try:
            self._set_status('Refreshing tool...')
            self.cred_mgr.sync_from_txt_file()
            acc_cnt = len(self.cred_mgr.list_accounts())
            if hasattr(self, 'manage_accounts_btn') and self.manage_accounts_btn:
                self.manage_accounts_btn.configure(text=f'Vault Accounts ({acc_cnt})')
            if hasattr(self, 'bulk_all_btn') and self.bulk_all_btn:
                self.bulk_all_btn.configure(
                    text=f'All Accounts ({acc_cnt})',
                    fg_color=COLORS['accent_2'] if acc_cnt else COLORS['border'],
                )
            self._mappings_sig = None
            self._refresh_mappings_container()
            self._auto_assign_mappings()
            self.chrome_mgr._load_registry()
            self._manager_signature = None
            self._refresh_manager_list()
            if not self.is_running:
                self._stop_event.clear()
                self._batch_thread = None
                self.start_btn.configure(state='normal')
                self.stop_btn.configure(state='disabled')
            self._set_status(
                f'Tool refreshed: {acc_cnt} accounts, {len(self.chrome_mgr.profiles)} profiles.'
            )
            self._log(
                f'🔄 [Refresh] Tool refreshed successfully! '
                f'({acc_cnt} accounts in vault, {len(self.chrome_mgr.profiles)} profiles)'
            )
        except Exception as e:
            self._log(f'⚠️ [Refresh] Error during refresh: {e}')

    def _update_vault_stats_ui(self):
        if not hasattr(self, 'manage_accounts_btn') or not hasattr(self, 'cred_mgr'):
            return
        stats = self.cred_mgr.get_summary_stats()
        self.manage_accounts_btn.configure(text=f"Accounts ({stats['total']})")
        if hasattr(self, 'vault_stats_pill'):
            c_txt = '#7bf1a8' if stats['completed'] > 0 else COLORS['text_dim']
            c_bg = '#182c20' if stats['completed'] > 0 else COLORS['bg_card']
            self.vault_stats_pill.configure(
                text=f"✅ Done: {stats['completed']}  |  ⏳ Pending: {stats['pending']}",
                text_color=c_txt,
                fg_color=c_bg,
            )
        if hasattr(self, 'bulk_all_btn'):
            if stats['pending'] > 0 and stats['completed'] > 0:
                self.bulk_all_btn.configure(text=f"All Pending ({stats['pending']})")
            else:
                self.bulk_all_btn.configure(text=f"All Accounts ({stats['total']})")

    def _sync_txt_accounts(self):
        self.cred_mgr.sync_from_txt_file()
        stats = self.cred_mgr.get_summary_stats()
        self._update_vault_stats_ui()
        self._refresh_mappings_container()
        self._auto_assign_mappings()
        self._log(
            f"[Vault] 🔄 Synced google_accounts.txt — Total: {stats['total']}, "
            f"Done: {stats['completed']}, Pending: {stats['pending']}"
        )
        self._set_status(
            f"Vault synced: {stats['total']} accounts ({stats['pending']} pending)."
        )

    def _add_gmail_account(self):
        em = self.new_gmail_email_var.get().strip()
        pw = self.new_gmail_pwd_var.get().strip()
        if not em or not pw:
            messagebox.showwarning('Incomplete', 'Please enter both Email and Password.')
            return
        if '@' not in em:
            messagebox.showwarning('Invalid Email', 'Please enter a valid Gmail address.')
            return
        self.cred_mgr.save_account(em, pw)
        self.new_gmail_email_var.set('')
        self.new_gmail_pwd_var.set('')
        acc_cnt = len(self.cred_mgr.list_accounts())
        self.manage_accounts_btn.configure(text=f'Accounts ({acc_cnt})')
        self._refresh_mappings_container()
        self._log(f'Saved account to protected vault: {em}')
        self._set_status(f'Saved {em} to credential vault.')

    def _open_account_manager_dialog(self):
        dlg = ctk.CTkToplevel(self)
        dlg.title('Stored Gmail Accounts (Protected Vault)')
        dlg.geometry('820x520')
        dlg.minsize(740, 440)
        dlg.transient(self)
        dlg.grab_set()

        top_bar = ctk.CTkFrame(dlg, fg_color='transparent')
        top_bar.pack(fill='x', padx=16, pady=(12, 2))
        ctk.CTkLabel(
            top_bar,
            text='Protected Gmail Credential Vault',
            font=ctk.CTkFont(size=15, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left')
        vault_count_label = ctk.CTkLabel(
            top_bar,
            text='',
            font=ctk.CTkFont(size=12, weight='bold'),
            text_color=COLORS['accent'],
        )
        vault_count_label.pack(side='right')

        ctk.CTkLabel(
            dlg,
            text='Passwords encrypted via Windows DPAPI. Real-time Status: [Login Status] and [Cookies Status].',
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text_dim'],
        ).pack(padx=16, pady=(0, 8), anchor='w')

        list_frame = ctk.CTkScrollableFrame(
            dlg,
            fg_color=COLORS['bg_card'],
            scrollbar_button_color=COLORS['border'],
            scrollbar_button_hover_color=COLORS['accent'],
        )
        list_frame.pack(fill='both', expand=True, padx=16, pady=(0, 10))

        def _refresh_list():
            for w in list_frame.winfo_children():
                w.destroy()
            accounts = self.cred_mgr.list_accounts()
            stats = self.cred_mgr.get_summary_stats()
            vault_count_label.configure(
                text=f"Total: {stats['total']}  |  ✅ Completed: {stats['completed']}  |  ⏳ Pending: {stats['pending']}"
            )
            self._update_vault_stats_ui()
            if not accounts:
                ctk.CTkLabel(
                    list_frame,
                    text="No Gmail accounts stored in vault.\nAdd accounts to google_accounts.txt and click 'Sync TXT'.",
                    font=ctk.CTkFont(size=12),
                    text_color=COLORS['text_muted'],
                    justify='center',
                ).pack(pady=60)
                return

            for item in accounts:
                row = ctk.CTkFrame(list_frame, fg_color=COLORS['bg_section'], corner_radius=8, height=44)
                row.pack(fill='x', pady=3, padx=4)
                row.pack_propagate(False)
                em = item['email']
                l_st = item.get('login_status', 'PENDING').upper()
                c_st = item.get('cookies_status', 'PENDING').upper()

                lbl_mail = ctk.CTkLabel(
                    row,
                    text=em,
                    font=ctk.CTkFont(size=12, weight='bold'),
                    text_color=COLORS['text'],
                    anchor='w',
                )
                lbl_mail.pack(side='left', padx=(12, 8), fill='x', expand=True)

                if l_st in ('LOGGED_IN', 'SUCCESS', 'OK'):
                    b_l_txt = '✅ Logged In'
                    bl_fg, bl_txt = '#144d29', '#7bf1a8'
                elif l_st in ('ERROR', 'FAILED'):
                    b_l_txt = '❌ Login Error'
                    bl_fg, bl_txt = '#5c191d', '#ff9999'
                elif l_st in ('2FA', 'REVIEW'):
                    b_l_txt = '⚠️ 2FA / Review'
                    bl_fg, bl_txt = '#543805', '#ffd166'
                else:
                    b_l_txt = '⏳ Login Pending'
                    bl_fg, bl_txt = COLORS['border'], COLORS['text_dim']

                ctk.CTkLabel(
                    row,
                    text=b_l_txt,
                    font=ctk.CTkFont(size=10, weight='bold'),
                    fg_color=bl_fg,
                    text_color=bl_txt,
                    corner_radius=6,
                    padx=8,
                    pady=2,
                ).pack(side='left', padx=4)

                if c_st == 'SAVED':
                    b_c_txt = '🍪 Cookies Saved'
                    bc_fg, bc_txt = '#144d29', '#7bf1a8'
                else:
                    b_c_txt = '⏳ Cookies Pending'
                    bc_fg, bc_txt = COLORS['border'], COLORS['text_dim']

                ctk.CTkLabel(
                    row,
                    text=b_c_txt,
                    font=ctk.CTkFont(size=10, weight='bold'),
                    fg_color=bc_fg,
                    text_color=bc_txt,
                    corner_radius=6,
                    padx=8,
                    pady=2,
                ).pack(side='left', padx=4)

                ctk.CTkLabel(
                    row,
                    text='🔒 DPAPI',
                    font=ctk.CTkFont(size=10),
                    text_color=COLORS['pill_ok_fg'],
                ).pack(side='left', padx=6)

                def _del(target=em):
                    if messagebox.askyesno(
                        'Delete Account',
                        f'Delete {target} from credential vault AND google_accounts.txt?',
                    ):
                        self.cred_mgr.delete_account(target, remove_from_txt=True)
                        _refresh_list()
                        self._refresh_mappings_container()
                        self._update_vault_stats_ui()
                        self._log(f'🗑 Deleted {target} from vault and accounts file.')

                ctk.CTkButton(
                    row,
                    text='🗑 Delete',
                    width=68,
                    height=26,
                    font=ctk.CTkFont(size=10, weight='bold'),
                    fg_color=COLORS['btn_danger'],
                    hover_color=COLORS['btn_danger_hover'],
                    text_color='#ffffff',
                    command=_del,
                ).pack(side='right', padx=(4, 10))

        bottom_bar = ctk.CTkFrame(dlg, fg_color='transparent')
        bottom_bar.pack(fill='x', padx=16, pady=(0, 12))

        def _del_all():
            accs = self.cred_mgr.list_accounts()
            if not accs:
                messagebox.showinfo('Empty Vault', 'Vault is already empty.')
                return
            if messagebox.askyesno(
                'Delete All Accounts',
                f'Are you sure you want to delete ALL {len(accs)} accounts from credential vault AND google_accounts.txt?',
            ):
                self.cred_mgr.clear_all_accounts(clear_txt=True)
                _refresh_list()
                self._refresh_mappings_container()
                self._update_vault_stats_ui()
                self._log('🗑 Deleted ALL accounts from credential vault and google_accounts.txt.')
                self._set_status('All accounts deleted.')

        def _del_completed():
            completed = self.cred_mgr.delete_completed_accounts(remove_from_txt=True)
            if not completed:
                messagebox.showinfo(
                    'No Completed Accounts',
                    'No accounts currently have both Login and Cookies completed.',
                )
                return
            _refresh_list()
            self._refresh_mappings_container()
            self._update_vault_stats_ui()
            self._log(f'🧹 Removed {len(completed)} completed accounts from vault and google_accounts.txt.')
            self._set_status(f'Removed {len(completed)} completed accounts.')

        def _sync_here():
            self._sync_txt_accounts()
            _refresh_list()

        ctk.CTkButton(
            bottom_bar,
            text='🗑 Delete All Accounts',
            width=155,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color='#c92a2a',
            hover_color='#a61e1e',
            text_color='#ffffff',
            command=_del_all,
        ).pack(side='left', padx=(0, 6))
        ctk.CTkButton(
            bottom_bar,
            text='🧹 Delete Completed',
            width=145,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color='#d97706',
            hover_color='#b45309',
            text_color='#ffffff',
            command=_del_completed,
        ).pack(side='left', padx=(0, 6))
        ctk.CTkButton(
            bottom_bar,
            text='🔄 Sync TXT',
            width=95,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            text_color='#ffffff',
            command=_sync_here,
        ).pack(side='left', padx=(0, 6))
        ctk.CTkButton(
            bottom_bar,
            text='📂 Open TXT',
            width=95,
            height=28,
            font=ctk.CTkFont(size=11),
            command=self._open_accounts_txt_file,
        ).pack(side='left')
        ctk.CTkButton(
            bottom_bar,
            text='Close',
            width=75,
            height=28,
            font=ctk.CTkFont(size=11),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            command=dlg.destroy,
        ).pack(side='right')

        _refresh_list()

    def _refresh_mappings_container(self):
        if not hasattr(self, 'mappings_container'):
            return
        accounts = [a['email'] for a in self.cred_mgr.list_accounts()]
        try:
            t_cnt_chk = int(self.thread_count_var.get())
        except Exception:
            t_cnt_chk = self.thread_count
        t_cnt_chk = max(1, t_cnt_chk)
        curr_maps = tuple(self.cred_mgr.get_mapping(i) for i in range(1, t_cnt_chk + 1))
        map_sig = (t_cnt_chk, tuple(accounts), curr_maps)
        if getattr(self, '_mappings_sig', None) == map_sig and self.profile_mapping_menus:
            return
        self._mappings_sig = map_sig

        for w in self.mappings_container.winfo_children():
            w.destroy()
        self.profile_mapping_menus.clear()
        account_options = ['(Unassigned)'] + accounts
        if hasattr(self, 'bulk_all_btn'):
            self.bulk_all_btn.configure(text=f'All Accounts ({len(accounts)})')

        try:
            t_cnt = int(self.thread_count_var.get())
        except Exception:
            t_cnt = self.thread_count
        t_cnt = max(1, t_cnt)

        fixed_height = 135
        try:
            self.mappings_container.configure(height=fixed_height)
            self.mappings_container._parent_frame.configure(height=fixed_height)
            self.mappings_container._parent_frame.grid_propagate(False)
        except Exception:
            pass

        grid = ctk.CTkFrame(self.mappings_container, fg_color='transparent')
        grid.pack(fill='x')
        for idx in range(1, t_cnt + 1):
            row = ctk.CTkFrame(grid, fg_color='transparent')
            row.pack(fill='x', pady=2)
            ctk.CTkLabel(
                row,
                text=f'Profile {idx}:',
                width=65,
                anchor='w',
                font=ctk.CTkFont(size=11, weight='bold'),
                text_color=COLORS['accent_2'],
            ).pack(side='left', padx=(4, 6))
            current_val = self.cred_mgr.get_mapping(idx)
            if not current_val or current_val not in accounts:
                current_val = '(Unassigned)'
            var = ctk.StringVar(value=current_val)
            menu = ctk.CTkOptionMenu(
                row,
                values=account_options,
                variable=var,
                height=26,
                font=ctk.CTkFont(size=11),
                command=lambda val, p=idx: self._on_mapping_select(p, val),
            )
            menu.pack(side='left', fill='x', expand=True, padx=(0, 4))
            self.profile_mapping_menus[idx] = (var, menu)

    def _on_mapping_select(self, tid, val):
        if val == '(Unassigned)':
            self.cred_mgr.set_mapping(tid, '')
        else:
            self.cred_mgr.set_mapping(tid, val)
        self._log(f'Profile {tid} mapped to: {val}')

    def _set_threads_to_all_accounts(self):
        accounts = self.cred_mgr.list_accounts()
        if not accounts:
            self._log('⚠️ No accounts in vault. Please add accounts or sync google_accounts.txt first.')
            return
        n = max(1, len(accounts))
        self._set_thread_count(n)
        self._auto_assign_mappings()
        self._log(f'[Bulk] Configured {n} profiles & threads for all {n} accounts in vault.')
        self._set_status(f'Bulk setup: {n} profiles ready.')

    def _auto_assign_mappings(self):
        all_accs = self.cred_mgr.list_accounts()
        pending = [a['email'] for a in all_accs if not a['is_completed']]
        completed = [a['email'] for a in all_accs if a['is_completed']]
        assign_queue = pending + completed
        try:
            t_cnt = int(self.thread_count_var.get())
        except Exception:
            t_cnt = self.thread_count
        for idx in range(1, t_cnt + 1):
            if (idx - 1) < len(assign_queue):
                self.cred_mgr.set_mapping(idx, assign_queue[idx - 1])
            else:
                self.cred_mgr.set_mapping(idx, '')
        self._refresh_mappings_container()
        if pending:
            self._log(
                f'Profile mappings auto-assigned to {min(t_cnt, len(pending))} pending accounts '
                f'(skipped {len(completed)} completed).'
            )
        else:
            self._log('Profile mappings auto-assigned (all accounts in vault are completed).')

    def _clear_all_mappings(self):
        self.cred_mgr.clear_mappings()
        self._refresh_mappings_container()
        self._log('Profile mappings reset.')

    def _build_stepper(self, parent, label, var, on_minus, on_plus):
        box = ctk.CTkFrame(parent, fg_color='transparent')
        box.pack(side='left')
        ctk.CTkLabel(
            box,
            text=label,
            font=ctk.CTkFont(size=11, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left', padx=(0, 6))
        for text, cmd, is_entry in (('−', on_minus, False), (None, None, True), ('+', on_plus, False)):
            if is_entry:
                ctk.CTkEntry(
                    box,
                    textvariable=var,
                    width=44,
                    height=28,
                    justify='center',
                    font=ctk.CTkFont(size=12, weight='bold'),
                    fg_color=COLORS['input_bg'],
                    border_color=COLORS['border'],
                ).pack(side='left', padx=3)
            else:
                ctk.CTkButton(
                    box,
                    text=text,
                    width=28,
                    height=28,
                    command=cmd,
                    font=ctk.CTkFont(size=14, weight='bold'),
                    fg_color=COLORS['border'],
                    hover_color=COLORS['bg_card_hover'],
                    text_color=COLORS['text'],
                ).pack(side='left')

    def _build_settings_tab(self, parent):
        scroll = ctk.CTkScrollableFrame(
            parent,
            fg_color='transparent',
            scrollbar_button_color=COLORS['border'],
            scrollbar_button_hover_color=COLORS['accent'],
        )
        scroll.pack(fill='both', expand=True, padx=4, pady=4)
        card = ctk.CTkFrame(scroll, fg_color=COLORS['bg_section'])
        card.pack(fill='x', padx=4, pady=(0, 10))
        card.grid_columnconfigure(1, weight=1)
        self._build_settings_content(card)
        self._build_domain_settings_card(scroll)

    def _style_button_contrast(self, parent):
        for widget in parent.winfo_children():
            if isinstance(widget, ctk.CTkButton):
                background = widget.cget('fg_color')
                if background == COLORS['border'] or background == COLORS['bg_card_hover']:
                    widget.configure(text_color=COLORS['text'], text_color_disabled=COLORS['text_muted'])
            elif not (isinstance(widget, ctk.CTkLabel) and widget.cget('fg_color') == 'transparent'):
                self._style_button_contrast(widget)

    def _settings_label(self, parent, row, text):
        ctk.CTkLabel(
            parent,
            text=text,
            anchor='w',
            width=110,
            font=ctk.CTkFont(size=12, weight='bold'),
            text_color=COLORS['text'],
        ).grid(row=row, column=0, sticky='w', padx=(12, 8), pady=7)

    def _settings_path_row(self, parent, row, label, var, command):
        self._settings_label(parent, row, label)
        entry = ctk.CTkEntry(
            parent,
            textvariable=var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
        )
        entry.grid(row=row, column=1, sticky='ew', pady=7)
        ctk.CTkButton(
            parent,
            text='Browse',
            width=76,
            height=30,
            command=command,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['bg_card_hover'],
            hover_color=COLORS['border'],
            text_color=COLORS['text'],
        ).grid(row=row, column=2, padx=(8, 12), pady=7)
        return entry

    def _build_settings_content(self, card):
        default_cf_domains = (
            'exampledomain1.com, exampledomain2.com, exampledomain3.com, '
            'exampledomain4.com, exampledomain5.com'
        )
        self.cloudflare_domains_var = ctk.StringVar(
            value=self.cfg.get('cloudflare_domains', default_cf_domains)
        )
        self.hostinger_token_var = ctk.StringVar(value=self.cfg.get('hostinger_api_token', ''))
        self.hostinger_domain_var = ctk.StringVar(value=self.cfg.get('hostinger_domain', ''))
        self.hostinger_email_var = ctk.StringVar(value=self.cfg.get('hostinger_email', ''))
        self.hostinger_pass_var = ctk.StringVar(value=self.cfg.get('hostinger_password', ''))
        self.hostinger_catch_all_var = ctk.BooleanVar(
            value=bool(self.cfg.get('hostinger_catch_all', True))
        )

        self.godaddy_domain_var = ctk.StringVar(value=self.cfg.get('godaddy_domain', ''))
        self.godaddy_email_var = ctk.StringVar(value=self.cfg.get('godaddy_email', ''))
        self.godaddy_pass_var = ctk.StringVar(value=self.cfg.get('godaddy_password', ''))
        self.godaddy_server_type_var = ctk.StringVar(
            value=self.cfg.get('godaddy_server_type', 'm365')
        )
        self.godaddy_api_key_var = ctk.StringVar(value=self.cfg.get('godaddy_api_key', ''))
        self.godaddy_api_secret_var = ctk.StringVar(value=self.cfg.get('godaddy_api_secret', ''))
        self.godaddy_catch_all_var = ctk.BooleanVar(
            value=bool(self.cfg.get('godaddy_catch_all', True))
        )

        self.custom_imap_host_var = ctk.StringVar(value=self.cfg.get('custom_imap_host', ''))
        self.custom_imap_port_var = ctk.StringVar(value=str(self.cfg.get('custom_imap_port', 993)))
        self.custom_domain_var = ctk.StringVar(value=self.cfg.get('custom_domain', ''))
        self.custom_email_var = ctk.StringVar(value=self.cfg.get('custom_email', ''))
        self.custom_pass_var = ctk.StringVar(value=self.cfg.get('custom_password', ''))
        self.custom_catch_all_var = ctk.BooleanVar(
            value=bool(self.cfg.get('custom_catch_all', True))
        )

        self._settings_label(card, 0, 'Email provider')
        self.provider_var = ctk.StringVar(
            value=_provider_label(self.cfg.get('email_provider', 'cloudflare_gmail'))
        )
        self.provider_menu = ctk.CTkOptionMenu(
            card,
            variable=self.provider_var,
            height=30,
            values=[label for _, label in EMAIL_PROVIDERS],
            command=self._on_provider_change,
            font=ctk.CTkFont(size=12),
            dropdown_font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            text_color=COLORS['text'],
            button_color=COLORS['bg_card_hover'],
            button_hover_color=COLORS['border'],
            dropdown_fg_color=COLORS['bg_card'],
            dropdown_text_color=COLORS['text'],
            dropdown_hover_color=COLORS['bg_card_hover'],
        )
        self.provider_menu.grid(row=0, column=1, columnspan=2, sticky='ew', padx=(0, 12), pady=7)

        self.relay_token_var = ctk.StringVar(value=self.cfg.get('firefox_relay_token', ''))
        self.gmail_user_var = ctk.StringVar(value=self.cfg.get('gmail_user', ''))
        self.gmail_pass_var = ctk.StringVar(value=self.cfg.get('gmail_app_password', ''))

        default_folder = self.cfg.get(
            'cookie_save_folder', os.path.join(os.path.expanduser('~'), 'Downloads')
        )
        self.folder_var = ctk.StringVar(value=default_folder)
        self.folder_entry = self._settings_path_row(
            card, 1, 'Cookies folder', self.folder_var, self._browse_cookie_folder
        )

        self._settings_label(card, 2, 'Cookie format')
        fmt_row = ctk.CTkFrame(card, fg_color='transparent')
        fmt_row.grid(row=2, column=1, columnspan=2, sticky='ew', padx=(0, 12), pady=7)
        saved_fmt = self.cfg.get('cookie_format', 'json').lower()
        if saved_fmt not in ('json', 'text', 'both'):
            saved_fmt = 'json'
        self.cookie_format_var = ctk.StringVar(value=saved_fmt)
        self._fmt_pills = {}

        def _select_format(key):
            self.cookie_format_var.set(key)
            for k, btn in self._fmt_pills.items():
                active = k == key
                btn.configure(
                    fg_color=COLORS['accent'] if active else COLORS['bg_card_hover'],
                    hover_color=COLORS['accent_hover'] if active else COLORS['border'],
                    text_color='#ffffff' if active else COLORS['text'],
                )

        pill_row = ctk.CTkFrame(fmt_row, fg_color='transparent')
        pill_row.pack(side='left')
        for key, text in (('json', 'JSON'), ('text', 'TXT'), ('both', 'Both')):
            btn = ctk.CTkButton(
                pill_row,
                text=text,
                width=58,
                height=30,
                corner_radius=8,
                font=ctk.CTkFont(size=12, weight='bold'),
                command=lambda k=key: _select_format(k),
            )
            btn.pack(side='left', padx=(0, 6))
            self._fmt_pills[key] = btn
        _select_format(saved_fmt)

        self.auto_save_cookies_var = ctk.BooleanVar(
            value=bool(self.cfg.get('auto_save_cookies', False))
        )
        self.auto_save_cookies_switch = ctk.CTkSwitch(
            fmt_row,
            text='Auto-save cookies',
            variable=self.auto_save_cookies_var,
            height=30,
            font=ctk.CTkFont(size=12),
            text_color=COLORS['text'],
            progress_color=COLORS['accent'],
            button_color=COLORS['accent_2'],
            button_hover_color=COLORS['accent_hover'],
        )
        self.auto_save_cookies_switch.pack(side='right')

        self.chrome_dir_var = ctk.StringVar(value=self.chrome_mgr.profiles_dir)
        self.chrome_dir_entry = self._settings_path_row(
            card, 3, 'Profiles folder', self.chrome_dir_var, self._browse_chrome_dir
        )
        self.chrome_bin_var = ctk.StringVar(value=self.chrome_mgr.chrome_binary)
        self.browser_var = ctk.StringVar(value='chrome')

        self._settings_label(card, 4, 'Options')
        opts = ctk.CTkFrame(card, fg_color='transparent')
        opts.grid(row=4, column=1, columnspan=2, sticky='ew', padx=(0, 12), pady=(7, 12))

        def _opt_entry(label, var):
            ctk.CTkLabel(
                opts,
                text=label,
                font=ctk.CTkFont(size=12),
                text_color=COLORS['text_dim'],
            ).pack(side='left', padx=(0, 6))
            ctk.CTkEntry(
                opts,
                textvariable=var,
                width=46,
                height=28,
                justify='center',
                font=ctk.CTkFont(size=12),
                fg_color=COLORS['input_bg'],
                border_color=COLORS['border'],
                text_color=COLORS['text'],
            ).pack(side='left', padx=(0, 16))

        self.timeout_var = ctk.StringVar(value=str(self.cfg.get('otp_timeout', 120)))
        _opt_entry('OTP timeout (s)', self.timeout_var)
        self.incognito_var = ctk.BooleanVar(value=bool(self.cfg.get('incognito_mode', False)))
        ctk.CTkSwitch(
            opts,
            text='Incognito',
            variable=self.incognito_var,
            font=ctk.CTkFont(size=12),
            text_color=COLORS['text'],
            progress_color=COLORS['accent'],
            button_color=COLORS['accent_2'],
            button_hover_color=COLORS['accent_hover'],
        ).pack(side='left')

    def _on_provider_change(self, choice):
        if not hasattr(self, 'domain_tab_var'):
            return
        if 'Cloudflare' in choice:
            self.domain_tab_var.set('Cloudflare (5 Domains)')
            self._switch_domain_subtab('Cloudflare (5 Domains)')
        elif 'Hostinger' in choice:
            self.domain_tab_var.set('Hostinger')
            self._switch_domain_subtab('Hostinger')
        elif 'GoDaddy' in choice:
            self.domain_tab_var.set('GoDaddy')
            self._switch_domain_subtab('GoDaddy')
        elif 'Custom Domain' in choice:
            self.domain_tab_var.set('Universal IMAP')
            self._switch_domain_subtab('Universal IMAP')

    def _build_domain_settings_card(self, parent):
        card = ctk.CTkFrame(parent, fg_color=COLORS['bg_section'], corner_radius=10)
        card.pack(fill='x', padx=4, pady=(0, 10))

        header = ctk.CTkFrame(card, fg_color='transparent')
        header.pack(fill='x', padx=12, pady=(10, 6))
        title_box = ctk.CTkFrame(header, fg_color='transparent')
        title_box.pack(side='left')
        ctk.CTkLabel(
            title_box,
            text='🌐 Custom Domain Email & API Settings',
            font=ctk.CTkFont(size=13, weight='bold'),
            text_color=COLORS['text'],
        ).pack(anchor='w')
        ctk.CTkLabel(
            title_box,
            text='Cloudflare (5 Domains Auto-Rotate)  ·  Hostinger  ·  GoDaddy  ·  Universal IMAP',
            font=ctk.CTkFont(size=10),
            text_color=COLORS['text_dim'],
        ).pack(anchor='w')
        ctk.CTkButton(
            header,
            text='📖 Setup Guide (English)',
            height=30,
            width=180,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            text_color='#ffffff',
            command=self._show_domain_guide,
        ).pack(side='right')

        sel_row = ctk.CTkFrame(card, fg_color='transparent')
        sel_row.pack(fill='x', padx=12, pady=(4, 8))
        self.domain_tab_var = ctk.StringVar(value='Cloudflare (5 Domains)')
        seg = ctk.CTkSegmentedButton(
            sel_row,
            values=['Cloudflare (5 Domains)', 'Hostinger', 'GoDaddy', 'Universal IMAP'],
            variable=self.domain_tab_var,
            command=self._switch_domain_subtab,
            font=ctk.CTkFont(size=11, weight='bold'),
            selected_color=COLORS['accent'],
            selected_hover_color=COLORS['accent_hover'],
        )
        seg.pack(side='left')

        self.domain_subframes_container = ctk.CTkFrame(card, fg_color='transparent')
        self.domain_subframes_container.pack(fill='x', padx=12, pady=(0, 10))
        self.cf_frame = ctk.CTkFrame(self.domain_subframes_container, fg_color='transparent')
        self.hostinger_frame = ctk.CTkFrame(self.domain_subframes_container, fg_color='transparent')
        self.godaddy_frame = ctk.CTkFrame(self.domain_subframes_container, fg_color='transparent')
        self.custom_imap_frame = ctk.CTkFrame(self.domain_subframes_container, fg_color='transparent')

        self._build_cloudflare_subframe(self.cf_frame)
        self._build_hostinger_subframe(self.hostinger_frame)
        self._build_godaddy_subframe(self.godaddy_frame)
        self._build_custom_imap_subframe(self.custom_imap_frame)

        saved_prov = self.cfg.get('email_provider', '')
        if saved_prov == 'hostinger':
            self.domain_tab_var.set('Hostinger')
            self._switch_domain_subtab('Hostinger')
        elif saved_prov == 'godaddy':
            self.domain_tab_var.set('GoDaddy')
            self._switch_domain_subtab('GoDaddy')
        elif saved_prov == 'custom_imap':
            self.domain_tab_var.set('Universal IMAP')
            self._switch_domain_subtab('Universal IMAP')
        else:
            self.domain_tab_var.set('Cloudflare (5 Domains)')
            self._switch_domain_subtab('Cloudflare (5 Domains)')

    def _switch_domain_subtab(self, value):
        self.cf_frame.pack_forget()
        self.hostinger_frame.pack_forget()
        self.godaddy_frame.pack_forget()
        self.custom_imap_frame.pack_forget()
        if value == 'Hostinger':
            self.hostinger_frame.pack(fill='x')
        elif value == 'GoDaddy':
            self.godaddy_frame.pack(fill='x')
        elif value == 'Universal IMAP':
            self.custom_imap_frame.pack(fill='x')
        else:
            self.cf_frame.pack(fill='x')

    def _build_cloudflare_subframe(self, frame):
        frame.grid_columnconfigure(1, weight=1)
        self._settings_label(frame, 0, '5 Domains List')
        ctk.CTkEntry(
            frame,
            textvariable=self.cloudflare_domains_var,
            height=30,
            font=ctk.CTkFont(size=11),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='e.g. exampledomain1.com, exampledomain2.com, exampledomain3.com...',
        ).grid(row=0, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 1, 'Forward Gmail')
        g_row = ctk.CTkFrame(frame, fg_color='transparent')
        g_row.grid(row=1, column=1, sticky='ew', pady=4)
        g_row.grid_columnconfigure(0, weight=1)
        g_row.grid_columnconfigure(1, weight=1)
        ctk.CTkEntry(
            g_row,
            textvariable=self.gmail_user_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='Destination Gmail address (e.g. yourgmail@gmail.com)',
        ).grid(row=0, column=0, sticky='ew', padx=(0, 4))
        ctk.CTkEntry(
            g_row,
            textvariable=self.gmail_pass_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='Gmail App Password (16 chars)',
            show='•',
        ).grid(row=0, column=1, sticky='ew', padx=(4, 0))

        self._settings_label(frame, 2, 'How it works')
        ctk.CTkLabel(
            frame,
            text='✨ Automatically rotates across your 5 domains! Cloudflare forwards all OTPs to your Gmail.',
            font=ctk.CTkFont(size=11, weight='bold'),
            text_color=COLORS['accent'],
            anchor='w',
        ).grid(row=2, column=1, sticky='w', pady=2)

        action_row = ctk.CTkFrame(frame, fg_color='transparent')
        action_row.grid(row=3, column=1, sticky='ew', pady=(8, 4))
        self.cf_test_btn = ctk.CTkButton(
            action_row,
            text='Test Gmail Connection',
            height=30,
            width=190,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['bg_card_hover'],
            hover_color=COLORS['border'],
            text_color=COLORS['text'],
            command=self._test_cloudflare_connection,
        )
        self.cf_test_btn.pack(side='left', padx=(0, 10))
        self.cf_status_label = ctk.CTkLabel(
            action_row,
            text='Status: Ready',
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text_dim'],
        )
        self.cf_status_label.pack(side='left', fill='x', expand=True)

    def _test_cloudflare_connection(self):
        self.cf_status_label.configure(
            text='⏳ Testing Gmail connection...', text_color=COLORS['warning']
        )

        def _worker():
            srv = CloudflareDomainGmailService(
                domains=self.cloudflare_domains_var.get().strip(),
                gmail_user=self.gmail_user_var.get().strip(),
                gmail_app_pass=self.gmail_pass_var.get().strip(),
                log_callback=lambda msg: self._log(msg),
            )
            ok, msg = srv.test_connection()
            color = COLORS['success'] if ok else COLORS['error']
            icon = '✅' if ok else '❌'
            self._dispatch_ui(
                lambda: self.cf_status_label.configure(text=f'{icon} {msg[:65]}', text_color=color)
            )
            self._log(f'[Cloudflare+Gmail Test] {icon} {msg}')

        threading.Thread(target=_worker, daemon=True).start()

    def _build_hostinger_subframe(self, frame):
        frame.grid_columnconfigure(1, weight=1)
        self._settings_label(frame, 0, 'Hostinger API Token')
        ctk.CTkEntry(
            frame,
            textvariable=self.hostinger_token_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='Paste Hostinger Mail API Bearer token here...',
        ).grid(row=0, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 1, 'Domain Name')
        ctk.CTkEntry(
            frame,
            textvariable=self.hostinger_domain_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='e.g. yourdomain.com',
        ).grid(row=1, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 2, 'Mailbox Email')
        ctk.CTkEntry(
            frame,
            textvariable=self.hostinger_email_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='e.g. admin@yourdomain.com (primary or catch-all inbox)',
        ).grid(row=2, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 3, 'Mail Password')
        ctk.CTkEntry(
            frame,
            textvariable=self.hostinger_pass_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='Mailbox password (required for IMAP fallback)',
            show='•',
        ).grid(row=3, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 4, 'Catch-All')
        catch_row = ctk.CTkFrame(frame, fg_color='transparent')
        catch_row.grid(row=4, column=1, sticky='ew', pady=4)
        ctk.CTkSwitch(
            catch_row,
            text='Auto-generate unique emails (dola_xxxx@domain) per account',
            variable=self.hostinger_catch_all_var,
            height=28,
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text'],
            progress_color=COLORS['accent'],
            button_color=COLORS['accent_2'],
        ).pack(side='left')

        action_row = ctk.CTkFrame(frame, fg_color='transparent')
        action_row.grid(row=5, column=1, sticky='ew', pady=(8, 4))
        self.hostinger_test_btn = ctk.CTkButton(
            action_row,
            text='Test Hostinger Connection',
            height=30,
            width=190,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['bg_card_hover'],
            hover_color=COLORS['border'],
            text_color=COLORS['text'],
            command=self._test_hostinger_connection,
        )
        self.hostinger_test_btn.pack(side='left', padx=(0, 10))
        self.hostinger_status_label = ctk.CTkLabel(
            action_row,
            text='Status: Ready',
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text_dim'],
        )
        self.hostinger_status_label.pack(side='left', fill='x', expand=True)

    def _build_godaddy_subframe(self, frame):
        frame.grid_columnconfigure(1, weight=1)
        self._settings_label(frame, 0, 'Domain Name')
        ctk.CTkEntry(
            frame,
            textvariable=self.godaddy_domain_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='e.g. yourdomain.com',
        ).grid(row=0, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 1, 'GoDaddy Email')
        ctk.CTkEntry(
            frame,
            textvariable=self.godaddy_email_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='e.g. admin@yourdomain.com',
        ).grid(row=1, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 2, 'Password')
        ctk.CTkEntry(
            frame,
            textvariable=self.godaddy_pass_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='Email password or Microsoft 365 App Password',
            show='•',
        ).grid(row=2, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 3, 'Server Type')
        srv_frame = ctk.CTkFrame(frame, fg_color='transparent')
        srv_frame.grid(row=3, column=1, sticky='ew', pady=4)
        ctk.CTkOptionMenu(
            srv_frame,
            variable=self.godaddy_server_type_var,
            height=30,
            width=130,
            values=['m365', 'workspace'],
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            text_color=COLORS['text'],
            button_color=COLORS['bg_card_hover'],
            button_hover_color=COLORS['border'],
            dropdown_fg_color=COLORS['bg_card'],
            dropdown_text_color=COLORS['text'],
        ).pack(side='left', padx=(0, 10))
        ctk.CTkLabel(
            srv_frame,
            text='(m365 = outlook.office365.com  ·  workspace = imap.secureserver.net)',
            font=ctk.CTkFont(size=10),
            text_color=COLORS['text_dim'],
        ).pack(side='left')

        self._settings_label(frame, 4, 'API Key / Secret')
        api_row = ctk.CTkFrame(frame, fg_color='transparent')
        api_row.grid(row=4, column=1, sticky='ew', pady=4)
        api_row.grid_columnconfigure(0, weight=1)
        api_row.grid_columnconfigure(1, weight=1)
        ctk.CTkEntry(
            api_row,
            textvariable=self.godaddy_api_key_var,
            height=30,
            font=ctk.CTkFont(size=11),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='GoDaddy API Key (Optional)',
        ).grid(row=0, column=0, sticky='ew', padx=(0, 4))
        ctk.CTkEntry(
            api_row,
            textvariable=self.godaddy_api_secret_var,
            height=30,
            font=ctk.CTkFont(size=11),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='GoDaddy API Secret (Optional)',
            show='•',
        ).grid(row=0, column=1, sticky='ew', padx=(4, 0))

        self._settings_label(frame, 5, 'Catch-All')
        catch_row = ctk.CTkFrame(frame, fg_color='transparent')
        catch_row.grid(row=5, column=1, sticky='ew', pady=4)
        ctk.CTkSwitch(
            catch_row,
            text='Auto-generate unique emails (dola_xxxx@domain) per account',
            variable=self.godaddy_catch_all_var,
            height=28,
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text'],
            progress_color=COLORS['accent'],
            button_color=COLORS['accent_2'],
        ).pack(side='left')

        action_row = ctk.CTkFrame(frame, fg_color='transparent')
        action_row.grid(row=6, column=1, sticky='ew', pady=(8, 4))
        self.godaddy_test_btn = ctk.CTkButton(
            action_row,
            text='Test GoDaddy Connection',
            height=30,
            width=190,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['bg_card_hover'],
            hover_color=COLORS['border'],
            text_color=COLORS['text'],
            command=self._test_godaddy_connection,
        )
        self.godaddy_test_btn.pack(side='left', padx=(0, 10))
        self.godaddy_status_label = ctk.CTkLabel(
            action_row,
            text='Status: Ready',
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text_dim'],
        )
        self.godaddy_status_label.pack(side='left', fill='x', expand=True)

    def _build_custom_imap_subframe(self, frame):
        frame.grid_columnconfigure(1, weight=1)
        self._settings_label(frame, 0, 'IMAP Server')
        hp_row = ctk.CTkFrame(frame, fg_color='transparent')
        hp_row.grid(row=0, column=1, sticky='ew', pady=4)
        hp_row.grid_columnconfigure(0, weight=3)
        hp_row.grid_columnconfigure(1, weight=1)
        ctk.CTkEntry(
            hp_row,
            textvariable=self.custom_imap_host_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='IMAP Host e.g. imap.yourdomain.com',
        ).grid(row=0, column=0, sticky='ew', padx=(0, 4))
        ctk.CTkEntry(
            hp_row,
            textvariable=self.custom_imap_port_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='Port (993)',
        ).grid(row=0, column=1, sticky='ew', padx=(4, 0))

        self._settings_label(frame, 1, 'Domain Name')
        ctk.CTkEntry(
            frame,
            textvariable=self.custom_domain_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='e.g. yourdomain.com',
        ).grid(row=1, column=1, sticky='ew', pady=4)

        self._settings_label(frame, 2, 'Email & Pass')
        ep_row = ctk.CTkFrame(frame, fg_color='transparent')
        ep_row.grid(row=2, column=1, sticky='ew', pady=4)
        ep_row.grid_columnconfigure(0, weight=1)
        ep_row.grid_columnconfigure(1, weight=1)
        ctk.CTkEntry(
            ep_row,
            textvariable=self.custom_email_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='e.g. admin@yourdomain.com',
        ).grid(row=0, column=0, sticky='ew', padx=(0, 4))
        ctk.CTkEntry(
            ep_row,
            textvariable=self.custom_pass_var,
            height=30,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            text_color=COLORS['text'],
            placeholder_text='Mailbox Password',
            show='•',
        ).grid(row=0, column=1, sticky='ew', padx=(4, 0))

        self._settings_label(frame, 3, 'Catch-All')
        catch_row = ctk.CTkFrame(frame, fg_color='transparent')
        catch_row.grid(row=3, column=1, sticky='ew', pady=4)
        ctk.CTkSwitch(
            catch_row,
            text='Auto-generate unique emails (dola_xxxx@domain) per account',
            variable=self.custom_catch_all_var,
            height=28,
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text'],
            progress_color=COLORS['accent'],
            button_color=COLORS['accent_2'],
        ).pack(side='left')

        action_row = ctk.CTkFrame(frame, fg_color='transparent')
        action_row.grid(row=4, column=1, sticky='ew', pady=(8, 4))
        self.custom_test_btn = ctk.CTkButton(
            action_row,
            text='Test IMAP Connection',
            height=30,
            width=190,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['bg_card_hover'],
            hover_color=COLORS['border'],
            text_color=COLORS['text'],
            command=self._test_custom_imap_connection,
        )
        self.custom_test_btn.pack(side='left', padx=(0, 10))
        self.custom_status_label = ctk.CTkLabel(
            action_row,
            text='Status: Ready',
            font=ctk.CTkFont(size=11),
            text_color=COLORS['text_dim'],
        )
        self.custom_status_label.pack(side='left', fill='x', expand=True)

    def _test_hostinger_connection(self):
        self.hostinger_status_label.configure(
            text='⏳ Testing connection...', text_color=COLORS['warning']
        )

        def _worker():
            srv = HostingerMailService(
                api_token=self.hostinger_token_var.get().strip(),
                domain=self.hostinger_domain_var.get().strip(),
                email_user=self.hostinger_email_var.get().strip(),
                password=self.hostinger_pass_var.get().strip(),
                catch_all=self.hostinger_catch_all_var.get(),
                log_callback=lambda msg: self._log(msg),
            )
            ok, msg = srv.test_connection()
            color = COLORS['success'] if ok else COLORS['error']
            icon = '✅' if ok else '❌'
            self._dispatch_ui(
                lambda: self.hostinger_status_label.configure(
                    text=f'{icon} {msg[:65]}', text_color=color
                )
            )
            self._log(f'[Hostinger Test] {icon} {msg}')

        threading.Thread(target=_worker, daemon=True).start()

    def _test_godaddy_connection(self):
        self.godaddy_status_label.configure(
            text='⏳ Testing connection...', text_color=COLORS['warning']
        )

        def _worker():
            srv = GoDaddyMailService(
                domain=self.godaddy_domain_var.get().strip(),
                email_user=self.godaddy_email_var.get().strip(),
                password=self.godaddy_pass_var.get().strip(),
                server_type=self.godaddy_server_type_var.get().strip(),
                api_key=self.godaddy_api_key_var.get().strip(),
                api_secret=self.godaddy_api_secret_var.get().strip(),
                catch_all=self.godaddy_catch_all_var.get(),
                log_callback=lambda msg: self._log(msg),
            )
            ok, msg = srv.test_connection()
            color = COLORS['success'] if ok else COLORS['error']
            icon = '✅' if ok else '❌'
            self._dispatch_ui(
                lambda: self.godaddy_status_label.configure(
                    text=f'{icon} {msg[:65]}', text_color=color
                )
            )
            self._log(f'[GoDaddy Test] {icon} {msg}')

        threading.Thread(target=_worker, daemon=True).start()

    def _test_custom_imap_connection(self):
        self.custom_status_label.configure(
            text='⏳ Testing connection...', text_color=COLORS['warning']
        )

        def _worker():
            srv = CustomDomainIMAPService(
                imap_host=self.custom_imap_host_var.get().strip(),
                imap_port=self.custom_imap_port_var.get().strip(),
                domain=self.custom_domain_var.get().strip(),
                email_user=self.custom_email_var.get().strip(),
                password=self.custom_pass_var.get().strip(),
                catch_all=self.custom_catch_all_var.get(),
                log_callback=lambda msg: self._log(msg),
            )
            ok, msg = srv.test_connection()
            color = COLORS['success'] if ok else COLORS['error']
            icon = '✅' if ok else '❌'
            self._dispatch_ui(
                lambda: self.custom_status_label.configure(
                    text=f'{icon} {msg[:65]}', text_color=color
                )
            )
            self._log(f'[Custom IMAP Test] {icon} {msg}')

        threading.Thread(target=_worker, daemon=True).start()

    def _show_domain_guide(self):
        win = ctk.CTkToplevel(self)
        win.title('Custom Domain & API Setup Guide (English)')
        win.geometry('820x600')
        win.minsize(700, 500)
        win.transient(self)

        top = ctk.CTkFrame(win, fg_color=COLORS['bg_card'], corner_radius=0)
        top.pack(fill='x', padx=0, pady=0)
        ctk.CTkLabel(
            top,
            text='📖 Custom Domain & API Setup Guide',
            font=ctk.CTkFont(size=14, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left', padx=16, pady=12)

        def _copy_guide():
            try:
                g_path = _resource_path('DOMAIN_AND_API_SETUP_GUIDE.md')
                if os.path.exists(g_path):
                    with open(g_path, 'r', encoding='utf-8') as f:
                        text = f.read()
                else:
                    text = 'Guide file not found on disk.'
                self.clipboard_clear()
                self.clipboard_append(text)
                messagebox.showinfo('Copied', 'Full guide text copied to clipboard!', parent=win)
            except Exception as e:
                messagebox.showerror('Error', f'Failed to copy guide: {e}', parent=win)

        ctk.CTkButton(
            top,
            text='📋 Copy Guide Text',
            width=140,
            height=28,
            font=ctk.CTkFont(size=11, weight='bold'),
            fg_color=COLORS['bg_card_hover'],
            hover_color=COLORS['border'],
            text_color=COLORS['text'],
            command=_copy_guide,
        ).pack(side='right', padx=12, pady=12)

        textbox = ctk.CTkTextbox(
            win,
            font=ctk.CTkFont(family='Segoe UI', size=12),
            fg_color=COLORS['bg_dark'],
            text_color=COLORS['text'],
            wrap='word',
        )
        textbox.pack(fill='both', expand=True, padx=14, pady=12)

        g_path = _resource_path('DOMAIN_AND_API_SETUP_GUIDE.md')
        if os.path.exists(g_path):
            try:
                with open(g_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                textbox.insert('1.0', content)
            except Exception as e:
                textbox.insert('1.0', f'Error reading guide file: {e}')
        else:
            textbox.insert('1.0', 'Guide file DOMAIN_AND_API_SETUP_GUIDE.md not found.')
        textbox.configure(state='disabled')

        bot = ctk.CTkFrame(win, fg_color='transparent')
        bot.pack(fill='x', padx=14, pady=(0, 12))
        ctk.CTkButton(
            bot,
            text='Close Guide',
            width=100,
            height=32,
            font=ctk.CTkFont(size=12, weight='bold'),
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            text_color='#ffffff',
            command=win.destroy,
        ).pack(side='right')

    def _on_clean_cache(self):
        import glob
        import shutil

        self._log('[Cleaner] Scanning and cleaning temporary Chrome cache...')
        temp_dir = os.environ.get('TEMP', '')
        if not temp_dir or not os.path.exists(temp_dir):
            self._log('[Cleaner] TEMP directory not found.')
            return

        cleaned_count = 0
        cleaned_bytes = 0
        patterns = ('scoped_dir*', 'undetected_chromedriver*', 'chrome_BITS_*', 'chrome_url_fetcher_*')
        for pat in patterns:
            for p in glob.glob(os.path.join(temp_dir, pat)):
                try:
                    if os.path.isdir(p):
                        for root, _dirs, files in os.walk(p):
                            for f in files:
                                try:
                                    cleaned_bytes += os.path.getsize(os.path.join(root, f))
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

        mb = cleaned_bytes / 1048576
        self._log(f'[Cleaner] Successfully cleaned {cleaned_count} temporary folders ({mb:.1f} MB freed)!')

    def _on_save_log(self):
        try:
            text = self.log_box.get('1.0', 'end').strip()
            if not text:
                self._log('[Log] Log is empty, nothing to save.')
                return
            logs_dir = os.path.join(os.getcwd(), 'logs')
            os.makedirs(logs_dir, exist_ok=True)
            stamp = time.strftime('%Y%m%d_%H%M%S')
            filename = f'activity_log_{stamp}.txt'
            filepath = os.path.join(logs_dir, filename)
            with open(filepath, 'w', encoding='utf-8') as f:
                f.write(text)
            self._log(f'[Log] Logs successfully saved to: logs/{filename}')
        except Exception as e:
            self._log(f'[Log] Error saving logs: {e}')

    def _build_log_panel(self, parent):
        header = ctk.CTkFrame(parent, fg_color='transparent')
        header.pack(fill='x', padx=12, pady=(10, 4))
        ctk.CTkLabel(
            header,
            text='Live Activity Log',
            font=ctk.CTkFont(size=12, weight='bold'),
            text_color=COLORS['text'],
        ).pack(side='left')
        ctk.CTkButton(
            header,
            text='Clear',
            height=24,
            width=50,
            font=ctk.CTkFont(size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            command=lambda: self.log_box.delete('1.0', 'end'),
        ).pack(side='right', padx=(4, 0))
        ctk.CTkButton(
            header,
            text='Clean Cache',
            height=24,
            width=80,
            font=ctk.CTkFont(size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            command=self._on_clean_cache,
        ).pack(side='right', padx=(4, 0))
        ctk.CTkButton(
            header,
            text='Save Log',
            height=24,
            width=65,
            font=ctk.CTkFont(size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            command=self._on_save_log,
        ).pack(side='right', padx=(4, 0))

        self.log_box = ctk.CTkTextbox(
            parent,
            font=ctk.CTkFont(family='Consolas', size=12),
            fg_color=COLORS['bg_dark'],
            text_color=COLORS['text'],
            corner_radius=8,
            wrap='word',
        )
        self.log_box.pack(fill='both', expand=True, padx=8, pady=(0, 10))

    def _build_manager_tab(self, parent):
        top_bar = ctk.CTkFrame(
            parent,
            fg_color=COLORS['input_bg'],
            corner_radius=8,
            border_width=1,
            border_color=COLORS['border'],
        )
        top_bar.pack(fill='x', padx=10, pady=(6, 4))
        top_inner = ctk.CTkFrame(top_bar, fg_color='transparent')
        top_inner.pack(fill='x', padx=10, pady=5)

        left_box = ctk.CTkFrame(top_inner, fg_color='transparent')
        left_box.pack(side='left', fill='x', expand=True)
        self.manager_path_label = ctk.CTkLabel(
            left_box,
            text=f'Storage: {self.chrome_mgr.profiles_dir}',
            font=ctk.CTkFont(family='Segoe UI', size=11, weight='bold'),
            text_color=COLORS['text'],
            anchor='w',
        )
        self.manager_path_label.pack(side='left', padx=(0, 10))
        self.manager_stats_badge = ctk.CTkLabel(
            left_box,
            text='0 Profiles',
            font=ctk.CTkFont(family='Segoe UI', size=10),
            text_color=COLORS['accent_2'],
            fg_color=COLORS['bg_card'],
            corner_radius=6,
            padx=8,
            pady=2,
        )
        self.manager_stats_badge.pack(side='left')

        top_actions = ctk.CTkFrame(top_inner, fg_color='transparent')
        top_actions.pack(side='right')
        ctk.CTkButton(
            top_actions,
            text='Folder',
            width=65,
            height=26,
            font=ctk.CTkFont(family='Segoe UI', size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
            command=lambda: self.chrome_mgr.open_folder(self.chrome_mgr.profiles_dir),
        ).pack(side='left', padx=3)
        ctk.CTkButton(
            top_actions,
            text='Refresh',
            width=70,
            height=26,
            font=ctk.CTkFont(family='Segoe UI', size=10, weight='bold'),
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            command=self._refresh_manager_list,
        ).pack(side='left', padx=3)

        toolbar = ctk.CTkFrame(
            parent,
            fg_color=COLORS['bg_card'],
            corner_radius=8,
            border_width=1,
            border_color=COLORS['border'],
        )
        toolbar.pack(fill='x', padx=10, pady=(0, 6))
        tool_row = ctk.CTkFrame(toolbar, fg_color='transparent')
        tool_row.pack(fill='x', padx=8, pady=5)

        search_entry = ctk.CTkEntry(
            tool_row,
            placeholder_text='Search profiles...',
            placeholder_text_color=COLORS['text_muted'],
            text_color=COLORS['text'],
            width=140,
            height=28,
            font=ctk.CTkFont(family='Segoe UI', size=11),
            fg_color=COLORS['input_bg'],
            border_color=COLORS['border'],
            corner_radius=8,
        )
        search_entry.pack(side='left', padx=(0, 6))
        search_entry.bind('<KeyRelease>', lambda _e: self._refresh_manager_list())
        self.search_var = type('SearchValue', (), {'get': staticmethod(lambda: search_entry.get())})()

        self.filter_var = ctk.StringVar(value='All')
        ctk.CTkOptionMenu(
            tool_row,
            variable=self.filter_var,
            values=['All', 'With Cookies', 'Without Cookies'],
            width=115,
            height=28,
            font=ctk.CTkFont(family='Segoe UI', size=10),
            fg_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
            button_color=COLORS['bg_card_hover'],
            button_hover_color=COLORS['border'],
            dropdown_fg_color=COLORS['bg_card'],
            dropdown_text_color=COLORS['text'],
            dropdown_hover_color=COLORS['bg_card_hover'],
            command=lambda *_: self._refresh_manager_list(),
        ).pack(side='left', padx=(0, 6))

        ctk.CTkButton(
            tool_row,
            text='Select All',
            width=68,
            height=28,
            font=ctk.CTkFont(family='Segoe UI', size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
            command=self._select_all_profiles,
        ).pack(side='left', padx=2)
        ctk.CTkButton(
            tool_row,
            text='Clear',
            width=50,
            height=28,
            font=ctk.CTkFont(family='Segoe UI', size=10),
            fg_color=COLORS['border'],
            hover_color=COLORS['bg_card_hover'],
            text_color=COLORS['text'],
            command=self._deselect_all_profiles,
        ).pack(side='left', padx=2)

        self.selection_count_label = ctk.CTkLabel(
            tool_row,
            text='0 selected',
            font=ctk.CTkFont(family='Segoe UI', size=10),
            text_color=COLORS['text_dim'],
        )
        self.selection_count_label.pack(side='left', padx=6)

        bulk_box = ctk.CTkFrame(tool_row, fg_color='transparent')
        bulk_box.pack(side='right')
        self.bulk_open_btn = ctk.CTkButton(
            bulk_box,
            text='Open Selected',
            height=28,
            font=ctk.CTkFont(family='Segoe UI', size=11, weight='bold'),
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            command=self._open_selected_profiles,
        )
        self.bulk_open_btn.pack(side='left', padx=3)
        self.bulk_delete_btn = ctk.CTkButton(
            bulk_box,
            text='Delete',
            height=28,
            font=ctk.CTkFont(family='Segoe UI', size=11),
            fg_color=COLORS['btn_danger'],
            text_color=COLORS['text'],
            hover_color=COLORS['btn_danger_hover'],
            command=self._delete_selected_profiles,
        )
        self.bulk_delete_btn.pack(side='left', padx=3)

        self.profiles_scroll = ctk.CTkScrollableFrame(
            parent,
            fg_color=COLORS['input_bg'],
            corner_radius=8,
            border_width=1,
            border_color=COLORS['border'],
            scrollbar_button_color=COLORS['border'],
            scrollbar_button_hover_color=COLORS['accent'],
        )
        self.profiles_scroll.pack(fill='both', expand=True, padx=10, pady=(0, 6))
        self.after(350, self._refresh_manager_list)

    def _copy_to_clipboard(self, text, label='Text'):
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self._set_status(f'📋 Copied {label}: {text}')
        except Exception as e:
            self._log(f'Clipboard copy error: {e}')

    def _update_selection_ui(self):
        count = len(self.selected_profile_pids)
        if hasattr(self, 'selection_count_label') and self.selection_count_label:
            if count > 0:
                self.selection_count_label.configure(
                    text=f'{count} selected', text_color=COLORS['accent_2']
                )
            else:
                self.selection_count_label.configure(text='0 selected', text_color=COLORS['text_dim'])
        if hasattr(self, 'bulk_open_btn') and self.bulk_open_btn:
            self.bulk_open_btn.configure(text=f'Open ({count})' if count > 0 else 'Open Selected')
        if hasattr(self, 'bulk_delete_btn') and self.bulk_delete_btn:
            self.bulk_delete_btn.configure(text=f'Delete ({count})' if count > 0 else 'Delete')

    def _refresh_manager_list(self):
        total_p = len(self.chrome_mgr.profiles)
        with_cookies = sum(1 for p in self.chrome_mgr.profiles if p.get('has_cookies'))
        self.manager_path_label.configure(text=f'Storage: {self.chrome_mgr.profiles_dir}')
        self.manager_stats_badge.configure(text=f'{total_p} Profiles ({with_cookies} Cookies)')

        search = self.search_var.get()
        f_status = self.filter_var.get()
        matching = self.chrome_mgr.get_profiles(search_query=search, filter_status=f_status)
        signature = (
            search,
            f_status,
            tuple((p.get('id'), p.get('email'), bool(p.get('has_cookies'))) for p in matching),
        )
        if signature == getattr(self, '_manager_signature', None):
            return
        self._manager_signature = signature

        for widget in self.profiles_scroll.winfo_children():
            widget.destroy()
        self.profile_checkbox_vars.clear()

        valid_pids = {p.get('id') for p in self.chrome_mgr.profiles}
        self.selected_profile_pids = {pid for pid in self.selected_profile_pids if pid in valid_pids}

        if not matching:
            ctk.CTkLabel(
                self.profiles_scroll,
                text='No Chrome profiles found.\nCreate accounts from the Create tab or pick another folder.',
                font=ctk.CTkFont(size=12),
                text_color=COLORS['text_dim'],
                justify='center',
            ).pack(pady=30)
            self._update_selection_ui()
            return

        self._render_gen = getattr(self, '_render_gen', 0) + 1
        gen = self._render_gen

        def _render_batch(start=0):
            if gen != self._render_gen or self._closing:
                return
            for p in matching[start:start + 8]:
                self._render_profile_card(p)
            if (start + 8) < len(matching):
                self.after(12, lambda: _render_batch(start + 8))
            else:
                self._update_selection_ui()

        _render_batch()

    def _render_profile_card(self, p):
        pid = p.get('id')
        email = p.get('email', 'unknown')
        name = p.get('name', 'Account')
        pwd = p.get('password', '')
        has_cookies = p.get('has_cookies', False)
        profile_path = p.get('profile_path', '')
        cookies_file = p.get('cookies_file', '')

        card = ctk.CTkFrame(
            self.profiles_scroll,
            fg_color=COLORS['bg_card'],
            corner_radius=8,
            border_width=1,
            border_color=COLORS['border'],
        )
        card.pack(fill='x', padx=4, pady=3)
        card.grid_columnconfigure(2, weight=1)

        chk_var = ctk.BooleanVar(value=(pid in self.selected_profile_pids))
        self.profile_checkbox_vars[pid] = chk_var
        ctk.CTkCheckBox(
            card,
            text='',
            variable=chk_var,
            width=20,
            checkbox_width=18,
            checkbox_height=18,
            corner_radius=5,
            border_width=2,
            fg_color=COLORS['accent'],
            hover_color=COLORS['accent_hover'],
            border_color=COLORS['text_muted'],
            checkmark_color='#ffffff',
            command=lambda p_id=pid, v=chk_var: self._on_checkbox_toggle(p_id, v),
        ).grid(row=0, column=0, padx=(12, 4), pady=9)

        ctk.CTkLabel(
            card,
            text=f'#{pid:02d}',
            width=34,
            anchor='w',
            font=ctk.CTkFont(size=11, weight='bold'),
            text_color=COLORS['accent_2'],
        ).grid(row=0, column=1, padx=(4, 6))

        info = ctk.CTkFrame(card, fg_color='transparent')
        info.grid(row=0, column=2, sticky='ew', padx=(0, 8), pady=7)
        email_lbl = ctk.CTkLabel(
            info,
            text=email,
            anchor='w',
            cursor='hand2',
            font=ctk.CTkFont(size=12, weight='bold'),
            text_color=COLORS['text'],
        )
        email_lbl.pack(fill='x')
        email_lbl.bind('<Button-1>', lambda _e, em=email: self._copy_to_clipboard(em, 'Email'))

        sub_lbl = ctk.CTkLabel(
            info,
            text=f'{name}   ·   Pass: {pwd}',
            anchor='w',
            cursor='hand2',
            font=ctk.CTkFont(size=10),
            text_color=COLORS['text_dim'],
        )
        sub_lbl.pack(fill='x', pady=(1, 0))
        sub_lbl.bind('<Button-1>', lambda _e, pw=pwd: self._copy_to_clipboard(pw, 'Password'))

        if has_cookies:
            ctk.CTkLabel(
                card,
                text='Cookies saved',
                width=88,
                height=22,
                corner_radius=6,
                font=ctk.CTkFont(size=10, weight='bold'),
                text_color=COLORS['pill_ok_fg'],
                fg_color=COLORS['pill_ok_bg'],
            ).grid(row=0, column=3, padx=(0, 10))
        else:
            ctk.CTkFrame(card, fg_color='transparent', width=88, height=22).grid(
                row=0, column=3, padx=(0, 10)
            )

        actions = ctk.CTkFrame(card, fg_color='transparent')
        actions.grid(row=0, column=4, padx=(0, 10))

        def _btn(text, width, command, primary=False, enabled=True):
            return ctk.CTkButton(
                actions,
                text=text,
                width=width,
                height=28,
                command=command,
                font=ctk.CTkFont(size=11, weight='bold' if primary else 'normal'),
                fg_color=COLORS['accent'] if primary else COLORS['bg_card_hover'],
                hover_color=COLORS['accent_hover'] if primary else COLORS['border'],
                text_color='#ffffff' if primary else COLORS['text'],
                text_color_disabled=COLORS['text_muted'],
                state='normal' if enabled else 'disabled',
            )

        _btn('Open', 56, lambda pth=profile_path: self._open_single_profile(pth), primary=True).pack(
            side='left', padx=2
        )
        _btn('Folder', 56, lambda pth=profile_path: self.chrome_mgr.open_folder(pth)).pack(
            side='left', padx=2
        )
        _btn(
            'Cookies',
            64,
            lambda cf=cookies_file: self._open_cookie_file(cf),
            enabled=bool(has_cookies and cookies_file),
        ).pack(side='left', padx=2)
        _btn('✕', 30, lambda p_id=pid, pth=profile_path: self._delete_single_profile(p_id, pth)).pack(
            side='left', padx=2
        )

    def _on_checkbox_toggle(self, pid, var):
        if var.get():
            self.selected_profile_pids.add(pid)
        else:
            self.selected_profile_pids.discard(pid)
        self._update_selection_ui()

    def _select_all_profiles(self):
        for pid, var in self.profile_checkbox_vars.items():
            var.set(True)
            self.selected_profile_pids.add(pid)
        self._update_selection_ui()

    def _deselect_all_profiles(self):
        for var in self.profile_checkbox_vars.values():
            var.set(False)
        self.selected_profile_pids.clear()
        self._update_selection_ui()

    def _open_single_profile(self, profile_path):
        try:
            self._log(f'Launching Real Chrome with profile: {profile_path}')
            self.chrome_mgr.open_profile(profile_path, geometry=compute_layout(1)[0])
            self._set_status('Real Chrome opened with saved profile!')
        except Exception as e:
            messagebox.showerror('Chrome Launch Error', str(e))
            self._log(f'❌ Error launching Chrome: {e}')

    def _open_cookie_file(self, cookie_file):
        if os.path.exists(cookie_file):
            self.chrome_mgr.open_folder(cookie_file)
        else:
            messagebox.showwarning('Cookies File', 'Cookies file not found on disk.')

    def _delete_single_profile(self, pid, path):
        confirm = messagebox.askyesno(
            'Delete Profile',
            f'Are you sure you want to delete profile #{pid}?\nFolder: {os.path.basename(path)}',
        )
        if not confirm:
            return
        self._set_status(f'Deleting profile #{pid}...')

        def _worker():
            success = self.chrome_mgr.delete_profile(pid, delete_files=True)

            def _done():
                if success:
                    self.selected_profile_pids.discard(pid)
                    self._refresh_manager_list()
                    self._log(f'🗑 Deleted profile #{pid}')
                    self._set_status(f'Profile #{pid} deleted.')
                else:
                    self._set_status('Delete failed.')
                    messagebox.showerror(
                        'Error', 'Could not delete profile. Please ensure Chrome is closed.'
                    )

            self._dispatch_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_selected_profiles(self):
        if not self.selected_profile_pids:
            messagebox.showinfo('Select Profiles', 'Please select at least 1 profile first.')
            return
        selected_paths = [
            p['profile_path']
            for p in self.chrome_mgr.profiles
            if p.get('id') in self.selected_profile_pids
        ]
        self._log(f'🚀 Opening {len(selected_paths)} selected profiles in Real Chrome...')
        self.chrome_mgr.open_bulk_profiles(
            selected_paths, delay=1.0, callback=lambda msg: self._log(f'🌐 {msg}')
        )
        self._set_status(f'Opening {len(selected_paths)} Chrome profiles...')

    def _delete_selected_profiles(self):
        if not self.selected_profile_pids:
            messagebox.showinfo('Select Profiles', 'Please select profiles to delete.')
            return
        targets = list(self.selected_profile_pids)
        confirm = messagebox.askyesno(
            'Delete Selected Profiles',
            f'Delete {len(targets)} selected profiles and their data folders?',
        )
        if not confirm:
            return
        self._set_status(f'Deleting {len(targets)} profiles in background...')

        def _worker():
            count = self.chrome_mgr.delete_bulk_profiles(targets, delete_files=True)

            def _done():
                for pid in targets:
                    self.selected_profile_pids.discard(pid)
                self._refresh_manager_list()
                self._log(f'🗑 Deleted {count} profiles.')
                self._set_status(f'Deleted {count} profiles.')
                messagebox.showinfo('Success', f'{count} profiles deleted successfully.')

            self._dispatch_ui(_done)

        threading.Thread(target=_worker, daemon=True).start()

    def _build_status_bar(self):
        status_frame = ctk.CTkFrame(self, fg_color=COLORS['bg_card'], height=24, corner_radius=0)
        status_frame.pack(fill='x', side='bottom')
        status_frame.pack_propagate(False)
        self.status_label = ctk.CTkLabel(
            status_frame,
            text='Ready',
            font=ctk.CTkFont(size=10),
            text_color=COLORS['text_dim'],
        )
        self.status_label.pack(side='left', padx=12)
        self.resource_label = ctk.CTkLabel(
            status_frame,
            text='',
            font=ctk.CTkFont(size=10),
            text_color=COLORS['text_muted'],
        )
        self.resource_label.pack(side='right', padx=8)

    def _on_tab_change(self):
        current_tab = self.tabview.get()
        if current_tab and current_tab.strip() == 'Profiles':
            self.after(10, self._refresh_manager_list)

    def _increment_account_count(self):
        try:
            val = int(self.account_count_var.get())
        except ValueError:
            val = 2
        val = max(1, val + 1)
        self.account_count_var.set(str(val))

    def _decrement_account_count(self):
        try:
            val = int(self.account_count_var.get())
        except ValueError:
            val = 2
        val = max(1, val - 1)
        self.account_count_var.set(str(val))

    def _browse_chrome_dir(self):
        folder = filedialog.askdirectory(title='Select Chrome Profiles Storage Folder')
        if folder:
            self.chrome_dir_var.set(folder)
            self.chrome_mgr.set_profiles_dir(folder)
            self._refresh_manager_list()
            self._log(f'Chrome Profiles path updated: {folder}')

    def _browse_chrome_binary(self):
        fpath = filedialog.askopenfilename(
            title='Locate chrome.exe',
            filetypes=[('Chrome Executable', 'chrome.exe'), ('All Files', '*.*')],
        )
        if fpath:
            self.chrome_bin_var.set(fpath)
            self.chrome_mgr.set_chrome_binary(fpath)
            self._log(f'Chrome binary set to: {fpath}')

    def _browse_cookie_folder(self):
        folder = filedialog.askdirectory(title='Select Cookie Save Folder')
        if folder:
            self.folder_var.set(folder)

    def _dispatch_ui(self, callback):
        if not self._closing:
            self._ui_queue.put(callback)

    def _drain_ui_queue(self):
        if self._closing:
            return
        for _ in range(100):
            try:
                callback = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except Exception:
                self.report_callback_exception(*sys.exc_info())
        if not self._closing:
            try:
                self.after(60, self._drain_ui_queue)
            except Exception:
                pass

    def _read_timeout(self):
        try:
            value = int(self.timeout_var.get())
            if value > 0:
                return value
        except (ValueError, TypeError):
            pass
        self.timeout_var.set('120')
        return 120

    def _log(self, message):
        timestamp = datetime.now().strftime('%H:%M:%S')
        safe_msg = default_credential_manager.redact_secrets(str(message))
        line = f'[{timestamp}] {safe_msg}\n'
        try:
            base_dir = (
                os.path.dirname(sys.executable)
                if getattr(sys, 'frozen', False)
                else os.path.dirname(os.path.abspath(__file__))
            )
            log_path = os.path.join(base_dir, 'dolacreator.log')
            with open(log_path, 'a', encoding='utf-8') as fh:
                fh.write(line)
        except Exception:
            pass
        with self._log_lock:
            self._pending_log_lines.append(line)
            if not self._log_flush_scheduled:
                self._log_flush_scheduled = True
                self._dispatch_ui(self._schedule_log_flush)

    def _schedule_log_flush(self):
        try:
            self.after(80, self._flush_log_buffer)
        except Exception:
            self._flush_log_buffer()

    def _flush_log_buffer(self):
        with self._log_lock:
            if not self._pending_log_lines:
                self._log_flush_scheduled = False
                return
            chunk = ''.join(self._pending_log_lines)
            added_count = len(self._pending_log_lines)
            self._pending_log_lines.clear()
            self._log_flush_scheduled = False
        try:
            self.log_box.insert('end', chunk)
            self._log_line_count = getattr(self, '_log_line_count', 0) + added_count
            if self._log_line_count > 1500:
                trim = self._log_line_count - 1000
                self.log_box.delete('1.0', f'{trim}.0')
                self._log_line_count = 1000
            self.log_box.see('end')
        except Exception:
            pass

    def _set_status(self, text):
        self._dispatch_ui(lambda: self.status_label.configure(text=text))

    def _set_progress(self, value):
        def _apply():
            if value <= 0:
                self.progress.set(0)
                self.progress.pack_forget()
                return
            if not self.progress.winfo_ismapped():
                left_col = getattr(self, '_creator_left_col', None)
                if left_col is not None:
                    self.progress.pack(fill='x', padx=10, pady=(0, 6), before=left_col)
                else:
                    self.progress.pack(fill='x', padx=10, pady=(0, 6))
            self.progress.set(value)
            if value >= 1:
                self.after(
                    2000,
                    lambda: self.progress.pack_forget() if self.progress.get() >= 1 else None,
                )

        self._dispatch_ui(_apply)

    def _increment_thread_count(self):
        try:
            val = int(self.thread_count_var.get())
        except ValueError:
            val = 2
        val = max(1, val + 1)
        self._set_thread_count(val)

    def _decrement_thread_count(self):
        try:
            val = int(self.thread_count_var.get())
        except ValueError:
            val = 2
        val = max(1, val - 1)
        self._set_thread_count(val)

    def _on_thread_count_var_change(self, *_args):
        try:
            val = int(self.thread_count_var.get())
            if val >= 1:
                self.thread_count = val
                self._update_thread_info(val)
                if hasattr(self, 'account_source_var') and 'Existing' in self.account_source_var.get():
                    self._refresh_mappings_container()
        except ValueError:
            pass

    def _set_thread_count(self, n):
        self.thread_count = n
        self.thread_count_var.set(str(n))
        self._update_thread_info(n)

    def _update_thread_info(self, n):
        try:
            avail_mb = psutil.virtual_memory().available // 1048576
            if (n * 350) > (avail_mb * 0.8):
                self._set_status(f'⚠ {n} Chrome windows may exceed free RAM ({avail_mb}MB free)')
        except Exception:
            pass

    def _update_resource_monitor(self):
        if not self.is_running:
            return

        def _fetch():
            try:
                cpu = psutil.cpu_percent(interval=None)
                ram = psutil.virtual_memory()
                active = len([s for s in self.thread_statuses.values() if s.get('running')])
                self._dispatch_ui(
                    lambda: self.resource_label.configure(
                        text=f'CPU {cpu:.0f}%  ·  RAM {ram.percent:.0f}%  ·  Active {active}/{self.thread_count}'
                    )
                )
            except Exception:
                pass
            if self.is_running:
                self.after(2500, self._update_resource_monitor)

        threading.Thread(target=_fetch, daemon=True).start()

    def _update_thread_card(self, tid, status_text, color=None):
        if color is None:
            color = COLORS['text_dim']
        status_text = _clean_status(status_text)

        def _do():
            if tid not in self.thread_card_labels:
                card = ctk.CTkFrame(
                    self.thread_cards_container,
                    fg_color=COLORS['bg_card'],
                    corner_radius=8,
                    height=38,
                )
                card.pack(fill='x', padx=4, pady=2)
                card.pack_propagate(False)
                lbl = ctk.CTkLabel(
                    card,
                    text=status_text,
                    font=ctk.CTkFont(family='Consolas', size=11),
                    text_color=color,
                    anchor='w',
                )
                lbl.pack(side='left', fill='x', expand=True, padx=8)
                self.thread_card_labels[tid] = lbl
                self.thread_card_frames[tid] = card

                pause_btn = ctk.CTkButton(
                    card,
                    text='Pause',
                    width=65,
                    height=28,
                    font=ctk.CTkFont(size=11, weight='bold'),
                    fg_color=COLORS['btn_warning'],
                    text_color=COLORS['text'],
                    hover_color=COLORS['btn_warning_hover'],
                    command=lambda t=tid: self._toggle_thread_pause(t),
                )
                pause_btn._is_pause_btn = True
                pause_btn.pack(side='right', padx=(2, 4))
                self.thread_pause_buttons[tid] = pause_btn

                retry_btn = ctk.CTkButton(
                    card,
                    text='Retry',
                    width=65,
                    height=28,
                    font=ctk.CTkFont(size=11, weight='bold'),
                    fg_color=COLORS['btn_warning'],
                    text_color=COLORS['text'],
                    hover_color=COLORS['btn_warning_hover'],
                    command=lambda t=tid: self._retry_single_thread(t),
                )
                retry_btn._is_retry_btn = True
                retry_btn.pack(side='right', padx=(2, 4))
                self.thread_retry_buttons[tid] = retry_btn
                return

            lbl = self.thread_card_labels[tid]
            if getattr(lbl, '_cached_text', None) == status_text and getattr(lbl, '_cached_color', None) == color:
                return
            lbl._cached_text = status_text
            lbl._cached_color = color
            lbl.configure(text=status_text, text_color=color)

        self._dispatch_ui(_do)

    def _check_pause(self, tid):
        if not self.is_running:
            return False
        evt = self._thread_pause_events.get(tid)
        if evt and not evt.is_set():
            self._update_thread_card(tid, f'T{tid:02d}  ⏸️ PAUSED', COLORS['warning'])
            while not evt.is_set():
                if not self.is_running:
                    return False
                evt.wait(timeout=0.3)
            self._update_thread_card(tid, f'T{tid:02d}  ▶️ Resumed...', COLORS['success'])
        return self.is_running

    def _toggle_thread_pause(self, tid):
        evt = self._thread_pause_events.get(tid)
        btn = self.thread_pause_buttons.get(tid)
        if not evt:
            return
        if evt.is_set():
            evt.clear()
            if btn:
                try:
                    btn.configure(
                        text='Resume',
                        fg_color=COLORS['btn_success'],
                        text_color='#ffffff',
                        hover_color=COLORS['btn_success_hover'],
                    )
                except Exception:
                    pass
            self._update_thread_card(tid, f'T{tid:02d}  ⏸️ PAUSED', COLORS['warning'])
            self._log(f'[T{tid}] ⏸️ Paused by user.')
        else:
            evt.set()
            if btn:
                try:
                    btn.configure(
                        text='Pause',
                        fg_color=COLORS['btn_warning'],
                        text_color=COLORS['text'],
                        hover_color=COLORS['btn_warning_hover'],
                    )
                except Exception:
                    pass
            self._update_thread_card(tid, f'T{tid:02d}  ▶️ Resumed...', COLORS['accent'])
            self._log(f'[T{tid}] ▶️ Resumed by user.')

    def _pause_all_threads(self):
        count = 0
        for tid, evt in list(self._thread_pause_events.items()):
            if evt.is_set():
                evt.clear()
                count += 1
                btn = self.thread_pause_buttons.get(tid)
                if btn:
                    try:
                        btn.configure(
                            text='Resume',
                            fg_color=COLORS['btn_success'],
                            text_color='#ffffff',
                            hover_color=COLORS['btn_success_hover'],
                        )
                    except Exception:
                        pass
                self._update_thread_card(tid, f'T{tid:02d}  ⏸️ PAUSED', COLORS['warning'])
        if count > 0:
            self._log(f'⏸️ Paused all {count} active thread(s).')
        else:
            self._log('No active threads to pause.')

    def _clear_thread_cards(self):
        def _do():
            for w in self.thread_cards_container.winfo_children():
                w.destroy()
            self.thread_card_labels.clear()
            self.thread_card_frames.clear()
            self.thread_pause_buttons.clear()
            for evt in self._thread_pause_events.values():
                evt.set()
            self._thread_pause_events.clear()
            for evt in self._proceed_events.values():
                evt.set()
            self._proceed_events.clear()
            self._refresh_proceed_btn()

        self._dispatch_ui(_do)

    def _resume_all_threads(self):
        count = 0
        for tid, evt in list(self._thread_pause_events.items()):
            if not evt.is_set():
                evt.set()
                count += 1
                btn = self.thread_pause_buttons.get(tid)
                if btn:
                    try:
                        btn.configure(
                            text='Pause',
                            fg_color=COLORS['btn_warning'],
                            text_color=COLORS['text'],
                            hover_color=COLORS['btn_warning_hover'],
                        )
                    except Exception:
                        pass
                self._update_thread_card(tid, f'T{tid:02d}  Resumed', COLORS['accent'])
        self._log(f'Resumed {count} paused thread(s).' if count else 'No paused threads to resume.')

    def _refresh_proceed_btn(self):
        n = len(self._proceed_events)
        if n:
            self.proceed_btn.configure(
                text=f'Proceed to Dola ({n})',
                state='normal',
                fg_color=COLORS['accent'],
                hover_color=COLORS['accent_hover'],
                text_color='#ffffff',
            )
        else:
            self.proceed_btn.configure(
                text='Proceed to Dola',
                state='normal',
                fg_color=COLORS['btn_warning'],
                hover_color=COLORS['btn_warning_hover'],
                text_color=COLORS['text'],
            )

    def _wait_for_proceed(self, tid):
        evt = threading.Event()
        self._proceed_events[tid] = evt
        self._dispatch_ui(self._refresh_proceed_btn)
        self._update_thread_card(
            tid, f'T{tid:02d}  Accept Terms in Chrome, then press Proceed', COLORS['warning']
        )
        self._log(
            f"[T{tid}] Waiting at Terms page. Accept manually, then press 'Proceed to Dola'."
        )
        while not evt.is_set():
            if not self.is_running:
                break
            evt.wait(timeout=0.3)
        self._proceed_events.pop(tid, None)
        self._dispatch_ui(self._refresh_proceed_btn)
        return self.is_running

    def _proceed_all_threads(self):
        waiting = list(self._proceed_events.values())
        for evt in waiting:
            evt.set()

        browsers = self._idle_browsers()
        seen_bids = {id(m['browser']) for m in browsers if m.get('browser')}
        for tid, b in list(self.active_thread_browsers.items()):
            if b and getattr(b, 'driver', None) and id(b) not in seen_bids:
                seen_bids.add(id(b))
                browsers.append(
                    {
                        'label': f'T{tid}',
                        'tid': tid,
                        'browser': b,
                        'profile_path': getattr(b, 'user_data_dir', ''),
                        'profile_data': {'id': f'profile_{tid}', 'name': f'Profile {tid}'},
                    }
                )

        if not browsers:
            if waiting:
                self._log(f'Proceeding to Dola in {len(waiting)} window(s)...')
            else:
                self._log('No active browser window found for Proceed to Dola.')
            return

        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._log(
            f'🚀 PROCEED TO DOLA: Launching automated Dola login in parallel for {len(browsers)} profile(s)...'
        )
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        with self.thread_lock:
            self.saved_cookies_profiles.clear()
        self._update_cookies_progress(0.0, f'Dola login in progress ({len(browsers)} profiles)...')

        folder = self.folder_var.get().strip() or os.path.join(os.path.expanduser('~'), 'Downloads')
        fmt = self.cookie_format_var.get()  # noqa: F841

        def _proceed_single_dola(meta):
            tid = meta.get('tid', 1)
            b = meta.get('browser')
            label = meta.get('label', f'T{tid}')
            prof_data = meta.get('profile_data', {})

            email = None
            with self.thread_lock:
                if tid in self.thread_statuses:
                    email = self.thread_statuses[tid].get('email')
            if not email:
                email = self.cred_mgr.get_mapping(tid)
            if not email and hasattr(self, 'chrome_mgr') and prof_data.get('id'):
                p = self.chrome_mgr.get_profile_by_id(prof_data.get('id'))
                if p:
                    email = p.get('email')
            if email and b:
                b.email = email

            stagger_sec = ((tid - 1) % 10) * 0.8
            if stagger_sec > 0:
                self._update_thread_card(
                    tid, f'T{tid:02d}  ⏳ Stagger ({stagger_sec:.1f}s)...', COLORS['accent']
                )
                time.sleep(stagger_sec)

            self._update_thread_card(tid, f'T{tid:02d}  🌐 Dola Page Load (5s)...', COLORS['accent'])
            self._log(f"[{label}] 🌐 Starting automated Dola login ({email or 'Account'})...")
            try:
                for _ in range(20):
                    if getattr(b, 'stop_requested', False):
                        return False
                    st = b.driver.execute_script('return document.readyState;')
                    if st in ('interactive', 'complete'):
                        break
                    time.sleep(0.5)
            except Exception:
                pass

            login_ok = b.dola_continue_with_gmail()
            if not login_ok:
                self._log(f'[{label}] ⏳ Re-checking Dola login verification...')
                login_ok = b.verify_dola_login(timeout=15)

            if login_ok:
                if email:
                    self.cred_mgr.update_account_login_status(email, 'LOGGED_IN')
                    self._update_vault_stats_ui()
                self._log(f"[{label}] ✅ Dola account confirmed successfully ({email or ''})!")
                self._update_thread_card(tid, f'T{tid:02d}  ✅ Dola Ready', COLORS['success'])
                with self.thread_lock:
                    if tid in self.thread_statuses:
                        self.thread_statuses[tid]['dola_ready'] = True
                        self.thread_statuses[tid]['running'] = False
                return True

            self._log(
                f"[{label}] ⚠️ Dola login could not be automatically confirmed. "
                f"Use 'Retry' button once ready."
            )
            self._update_thread_card(tid, f'T{tid:02d}  ⚠️ Dola Login Incomplete', COLORS['warning'])
            with self.thread_lock:
                if tid in self.thread_statuses:
                    self.thread_statuses[tid]['running'] = False
            return False

        def _run_all_dola_parallel():
            with ThreadPoolExecutor(max_workers=len(browsers)) as pool:
                results = list(pool.map(_proceed_single_dola, browsers))
            succ = sum(1 for r in results if r)
            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
            self._log(f'🎉 DOLA BATCH PROCEED COMPLETE! Verified & Saved: {succ}/{len(browsers)}')
            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')

        threading.Thread(target=_run_all_dola_parallel, daemon=True).start()

    def _idle_browsers(self):
        items = []
        seen_bids = set()
        for _tid, meta in list(self.browser_registry.items()):
            b = meta.get('browser')
            if b and getattr(b, 'driver', None) and id(b) not in seen_bids:
                try:
                    if b.driver.window_handles:
                        items.append(meta)
                        seen_bids.add(id(b))
                except Exception:
                    pass
        for tid, b in list(self.active_thread_browsers.items()):
            if b and getattr(b, 'driver', None) and id(b) not in seen_bids:
                try:
                    if b.driver.window_handles:
                        seen_bids.add(id(b))
                        items.append(
                            {
                                'label': f'T{tid}',
                                'tid': tid,
                                'browser': b,
                                'profile_path': getattr(b, 'user_data_dir', ''),
                                'profile_data': {'id': f'profile_{tid}', 'name': f'Profile {tid}'},
                            }
                        )
                except Exception:
                    pass
        return items

    def _extract_cookies_sync(self, meta, fmt, folder):
        browser = meta['browser']
        tid = meta['tid']
        label = meta['label']
        try:
            cur_check = ''
            try:
                cur_check = (browser.driver.current_url or '').lower()
            except Exception:
                pass
            if 'auth/callback' in cur_check or 'accounts.google.com' in cur_check or not browser.verify_dola_login(timeout=4):
                self._log(
                    f'[{label}] ⚠️ Cannot save cookies: Dola login is not completed yet! '
                    f'Please finish login on browser first.'
                )
                self._update_thread_card(tid, f'T{tid:02d}  ⚠️ Login Incomplete', COLORS['warning'])
                return False

            self._log(f'[{label}] 🍪 Starting cookie extraction ({fmt.upper()})...')
            self._update_thread_card(
                tid, f'T{tid:02d}  🍪 Getting {fmt.upper()} cookies...', COLORS['warning']
            )
            path = browser.extract_dola_cookies(
                save_folder=folder, profile_folder=meta['profile_path'], cookie_format=fmt
            )
            if not path and folder and os.path.exists(folder):
                now = time.time()
                for fn in os.listdir(folder):
                    if ('cookie' in fn.lower() or 'dola' in fn.lower()) and fn.endswith(('.json', '.txt')):
                        fp = os.path.join(folder, fn)
                        try:
                            if os.path.exists(fp) and (now - os.path.getmtime(fp)) < 20:
                                path = fp
                                break
                        except Exception:
                            pass

            if path:
                self._log(f'[{label}] 🍪 Cookies saved ({fmt.upper()}): {path}')
                try:
                    with self.thread_lock:
                        self.saved_cookies_profiles.add(tid)
                    target_email = getattr(browser, 'email', None) or self.cred_mgr.get_mapping(tid)
                    if target_email:
                        try:
                            self.cred_mgr.update_account_cookies_status(target_email, 'SAVED', path)
                            self._update_vault_stats_ui()
                        except Exception:
                            pass
                    try:
                        p_data = meta.get('profile_data')
                        p_id = p_data.get('id') if isinstance(p_data, dict) else None
                        if p_id:
                            self.chrome_mgr.update_profile_cookies(p_id, path)
                    except Exception:
                        pass

                    try:
                        tcount_str = self.thread_count_var.get()
                        tcount = int(tcount_str) if (tcount_str and tcount_str.isdigit()) else 2
                    except Exception:
                        tcount = 2
                    total_profiles = max(
                        1,
                        len(self._idle_browsers()) or len(self.active_thread_browsers) or tcount,
                    )
                    done_count = len(self.saved_cookies_profiles)
                    progress_ratio = min(1.0, done_count / total_profiles)
                    self._update_thread_card(
                        tid, f'T{tid:02d}  ✅ {fmt.upper()} saved', COLORS['success']
                    )
                    self._update_cookies_progress(
                        progress_ratio,
                        f'[{label}] ✅ Cookies saved ({done_count}/{total_profiles} profiles - {int(progress_ratio * 100)}%)',
                    )
                    self._dispatch_ui(self._refresh_manager_list)
                except Exception as meta_sync_err:
                    self._log(f'[{label}] ⚠️ Notice: {meta_sync_err}')
                return True

            self._log(f'[{label}] ⚠️ No cookies returned for dola.com.')
            self._update_thread_card(tid, f'T{tid:02d}  ⚠️ No cookies', COLORS['warning'])
        except Exception as e:
            saved_disk_file = None
            try:
                if folder and os.path.exists(folder):
                    now = time.time()
                    for fn in os.listdir(folder):
                        if ('cookie' in fn.lower() or 'dola' in fn.lower()) and fn.endswith(('.json', '.txt')):
                            fp = os.path.join(folder, fn)
                            if os.path.exists(fp) and (now - os.path.getmtime(fp)) < 25:
                                saved_disk_file = fp
                                break
            except Exception:
                pass
            if saved_disk_file:
                self._log(f'[{label}] 🍪 Cookies saved ({fmt.upper()}): {saved_disk_file}')
                self._update_thread_card(tid, f'T{tid:02d}  ✅ {fmt.upper()} saved', COLORS['success'])
                return True
            self._log(f'[{label}] ❌ Cookie error: {e}')
            self._update_thread_card(tid, f'T{tid:02d}  Cookie error', COLORS['error'])
        return False

    def _refresh_all_dola(self):
        items = self._idle_browsers()
        if not items:
            self._log('No open Chrome window is ready to refresh.')
            return
        self._log(f'Refreshing Dola in {len(items)} window(s)...')

        def _one(meta):
            ok = meta['browser'].refresh_dola()
            self._log(f"[{meta['label']}] Dola refreshed." if ok else f"[{meta['label']}] Refresh failed.")

        for meta in items:
            threading.Thread(target=_one, args=(meta,), daemon=True).start()

    def _open_cookie_folder(self):
        folder = self.folder_var.get().strip() or os.path.join(os.path.expanduser('~'), 'Downloads')
        os.makedirs(folder, exist_ok=True)
        try:
            os.startfile(folder)
            self._log(f'📂 Opened cookie folder: {folder}')
        except Exception as e:
            self._log(f'📂 Could not open folder: {e}')

    def _generate_all_cookies(self):
        items = self._idle_browsers()
        if not items:
            self._log('⚠️ No active Chrome browser windows found to generate cookies from.')
            return

        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._log(f'🔍 SCANNING {len(items)} BROWSER WINDOWS FOR AUTHENTIC DOLA SESSIONS...')
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._update_cookies_progress(0.1, f'Scanning {len(items)} windows...')

        def _verify_meta(meta):
            label = meta['label']
            tid = meta['tid']
            b = meta['browser']
            p_path = meta.get('profile_path', '')
            p_data = meta.get('profile_data', {})
            email = getattr(b, 'email', None) or self.cred_mgr.get_mapping(tid)
            if not email and p_data.get('id') and hasattr(self, 'chrome_mgr'):
                p = self.chrome_mgr.get_profile_by_id(p_data.get('id'))
                if p:
                    email = p.get('email')

            try:
                cur_u = ''
                try:
                    cur_u = (b.driver.current_url or '').lower()
                except Exception:
                    pass
                if 'accounts.google.com' in cur_u:
                    self._log(f'[{label}] ⚠️ Still on Google login page. Profile skipped.')
                    return None
                if not b.has_dola_session_cookies():
                    self._log(
                        f'[{label}] ⚠️ No Dola session cookies found (sessionid/uid_tt_ss missing). '
                        f'Profile skipped.'
                    )
                    self._update_thread_card(tid, f'T{tid:02d}  ⚠️ Not Logged In', COLORS['warning'])
                    return None
                has_login_modal = False
                try:
                    has_login_modal = b.driver.execute_script(
                        "return (document.body ? document.body.innerText : '').toLowerCase().includes('log in to unlock');"
                    )
                except Exception:
                    pass
                if has_login_modal:
                    self._log(f'[{label}] ⚠️ Dola login modal still visible. Profile skipped.')
                    self._update_thread_card(tid, f'T{tid:02d}  ⚠️ Incomplete Login', COLORS['warning'])
                    return None
                raw_cookies = b.driver.get_cookies()
                if not raw_cookies:
                    return None
                self._log(
                    f"[{label}] ✅ Authentic Dola session verified for {email or 'Account'} "
                    f"({len(raw_cookies)} cookies)."
                )
                self._update_thread_card(tid, f'T{tid:02d}  ✅ Cookies Generated', COLORS['success'])
                return (
                    tid,
                    {
                        'tid': tid,
                        'label': label,
                        'browser': b,
                        'email': email or f'profile_{tid}',
                        'profile_path': p_path,
                        'profile_data': p_data,
                        'cookies': raw_cookies,
                    },
                )
            except Exception as ex:
                self._log(f'[{label}] ❌ Verification error: {ex}')
                return None

        def _run():
            verified_map = {}
            with ThreadPoolExecutor(max_workers=min(len(items), 10)) as pool:
                results = list(pool.map(_verify_meta, items))
            for r in results:
                if r:
                    tid, val = r
                    verified_map[tid] = val
            count = len(verified_map)
            total = len(items)
            skipped = total - count
            with self.thread_lock:
                self._generated_cookies_cache = verified_map
            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
            self._log('🎉 COOKIE GENERATION AUDIT:')
            self._log(f'   ✅ Verified Profiles: {count}/{total}')
            self._log(f'   ⚠️ Skipped (Incomplete/Guest): {skipped}/{total}')
            if count > 0:
                self._log(
                    f"   💾 Ready! Click 'Save All Cookies ({count})' to save verified files."
                )
            else:
                self._log('   ❌ No authentic Dola profiles found. Complete login and re-generate.')
            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')

            def _update_ui():
                if count > 0:
                    self.save_all_cookies_btn.configure(
                        state='normal',
                        text=f'Save All Cookies ({count})',
                        fg_color=COLORS['success'],
                        hover_color=COLORS.get('success_hover', '#27ae60'),
                        text_color='#ffffff',
                    )
                    self._update_cookies_progress(
                        1.0, f'✅ {count}/{total} Cookies Generated & Ready to Save'
                    )
                else:
                    self.save_all_cookies_btn.configure(
                        state='disabled',
                        text='Save All Cookies (0)',
                        fg_color=COLORS['bg_card'],
                        text_color=COLORS['text_dim'],
                    )
                    self._update_cookies_progress(0.0, f'⚠️ 0/{total} Logged in')

            self._dispatch_ui(_update_ui)

        threading.Thread(target=_run, daemon=True).start()

    def _save_all_cookies(self):
        if not getattr(self, '_generated_cookies_cache', None):
            self._log("⚠️ No generated cookies in cache. Click 'Generate Cookies' first!")
            return
        folder = self.folder_var.get().strip() or os.path.join(os.path.expanduser('~'), 'Downloads')
        os.makedirs(folder, exist_ok=True)
        fmt = self.cookie_format_var.get()
        cache = dict(self._generated_cookies_cache)
        total = len(cache)
        self._log(f"💾 Saving {total} verified cookie files to '{folder}'...")

        def _run():
            saved_count = 0
            all_batch_data = []
            for tid, data in cache.items():
                b = data['browser']
                label = data['label']
                email = data['email']
                cookies = data['cookies']
                p_path = data.get('profile_path', '')
                try:
                    path = b.extract_dola_cookies(
                        save_folder=folder, profile_folder=p_path, cookie_format=fmt
                    )
                    if path:
                        saved_count += 1
                        all_batch_data.append({'email': email, 'cookies': cookies})
                        if email and '@' in email:
                            try:
                                self.cred_mgr.update_account_cookies_status(email, 'SAVED', path)
                            except Exception:
                                pass
                        self._log(f'[{label}] 💾 Saved cookies for {email} -> {os.path.basename(path)}')
                        self._update_thread_card(tid, f'T{tid:02d}  💾 Cookies Saved', COLORS['success'])
                except Exception as err:
                    self._log(f'[{label}] ❌ Save error: {err}')

            try:
                master_ts = datetime.now().strftime('%Y%m%d_%H%M%S')
                master_json_path = os.path.join(
                    folder, f'all_dola_cookies_batch_{master_ts}.json'
                )
                with open(master_json_path, 'w', encoding='utf-8') as jf:
                    json.dump(all_batch_data, jf, indent=2)
                self._log(f'📑 Master batch file created: {os.path.basename(master_json_path)}')
            except Exception:
                pass

            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
            self._log('🎉 COOKIES SAVED SUCCESSFULLY!')
            self._log(f'   📁 Folder: {folder}')
            self._log(f'   📄 Saved: {saved_count}/{total} files (+ Master Batch JSON)')
            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
            self._dispatch_ui(
                lambda: self._update_cookies_progress(
                    1.0, f'✅ All {saved_count} Cookies Saved to Disk'
                )
            )
            self._dispatch_ui(self._update_vault_stats_ui)

        threading.Thread(target=_run, daemon=True).start()

    def _add_get_cookies_button(
        self, tid, browser=None, save_folder=None, profile_path=None, profile_data=None
    ):
        def _cleanup():
            card = self.thread_card_frames.get(tid)
            if card:
                for child in card.winfo_children():
                    if hasattr(child, '_is_cookie_btn'):
                        child.destroy()

        self._dispatch_ui(_cleanup)

    def _save_current_config(self):
        provider_key = _provider_key(self.provider_var.get())
        try:
            cnt = int(self.account_count_var.get() or 2)
        except ValueError:
            cnt = 2
        try:
            t_cnt = int(self.thread_count_var.get() or 2)
        except ValueError:
            t_cnt = 2

        cfg_data = {
            'appearance_mode': self.appearance_var.get(),
            'email_provider': provider_key,
            'firefox_relay_token': self.relay_token_var.get().strip(),
            'gmail_user': self.gmail_user_var.get().strip(),
            'gmail_app_password': self.gmail_pass_var.get().strip(),
            'cookie_save_folder': self.folder_var.get().strip(),
            'cookie_format': self.cookie_format_var.get(),
            'auto_save_cookies': self.auto_save_cookies_var.get(),
            'otp_timeout': self._read_timeout(),
            'incognito_mode': self.incognito_var.get(),
            'browser_name': self.browser_var.get(),
            'chrome_profiles_dir': self.chrome_dir_var.get().strip(),
            'chrome_binary': self.chrome_bin_var.get().strip(),
            'account_count': cnt,
            'thread_count': t_cnt,
            'cloudflare_domains': self.cloudflare_domains_var.get().strip(),
            'hostinger_api_token': self.hostinger_token_var.get().strip(),
            'hostinger_domain': self.hostinger_domain_var.get().strip(),
            'hostinger_email': self.hostinger_email_var.get().strip(),
            'hostinger_password': self.hostinger_pass_var.get().strip(),
            'hostinger_catch_all': self.hostinger_catch_all_var.get(),
            'godaddy_domain': self.godaddy_domain_var.get().strip(),
            'godaddy_email': self.godaddy_email_var.get().strip(),
            'godaddy_password': self.godaddy_pass_var.get().strip(),
            'godaddy_server_type': self.godaddy_server_type_var.get().strip(),
            'godaddy_api_key': self.godaddy_api_key_var.get().strip(),
            'godaddy_api_secret': self.godaddy_api_secret_var.get().strip(),
            'godaddy_catch_all': self.godaddy_catch_all_var.get(),
            'custom_imap_host': self.custom_imap_host_var.get().strip(),
            'custom_imap_port': self.custom_imap_port_var.get().strip(),
            'custom_domain': self.custom_domain_var.get().strip(),
            'custom_email': self.custom_email_var.get().strip(),
            'custom_password': self.custom_pass_var.get().strip(),
            'custom_catch_all': self.custom_catch_all_var.get(),
        }
        save_config(cfg_data)

    def _start_process(self):
        if self.is_running:
            return
        old = getattr(self, '_batch_thread', None)
        if old is not None and old.is_alive():
            old.join(timeout=0.2)
            if old.is_alive():
                self._batch_thread = None

        self._stop_event.clear()
        if 'Existing' in self.account_source_var.get():
            self._start_existing_gmail_process()
            return

        save_folder = self.folder_var.get().strip()
        if not save_folder:
            messagebox.showwarning('Warning', 'Please select a cookie save folder!')
            return

        try:
            self.total_accounts_target = max(1, int(self.account_count_var.get()))
        except ValueError:
            self.total_accounts_target = 2
        try:
            self.thread_count = max(1, int(self.thread_count_var.get()))
        except ValueError:
            self.thread_count = 2

        c_dir = self.chrome_dir_var.get().strip()
        c_bin = self.chrome_bin_var.get().strip()
        if c_dir:
            self.chrome_mgr.set_profiles_dir(c_dir)
        if c_bin:
            self.chrome_mgr.set_chrome_binary(c_bin)
        self._save_current_config()

        self.is_running = True
        self.current_account_index = 0
        self.thread_statuses.clear()
        self.active_thread_browsers.clear()
        self.start_btn.configure(state='disabled')
        self.stop_btn.configure(state='normal')
        self._set_progress(0)
        self._clear_thread_cards()
        self.after(500, self._update_resource_monitor)
        self._batch_thread = threading.Thread(target=self._run_concurrent_batch, daemon=True)
        self._batch_thread.start()

    def _start_existing_gmail_process(self):
        accounts = self.cred_mgr.list_accounts()
        if not accounts:
            messagebox.showwarning('No Accounts', 'Please add a Gmail account first (Protected Vault)!')
            return
        c_dir = self.chrome_dir_var.get().strip()
        c_bin = self.chrome_bin_var.get().strip()
        if c_dir:
            self.chrome_mgr.set_profiles_dir(c_dir)
        if c_bin:
            self.chrome_mgr.set_chrome_binary(c_bin)
        self._save_current_config()

        self.is_running = True
        self.thread_statuses.clear()
        self.active_thread_browsers.clear()
        self.start_btn.configure(state='disabled')
        self.stop_btn.configure(state='normal')
        self._set_progress(0)
        self._clear_thread_cards()
        self.after(500, self._update_resource_monitor)
        self._batch_thread = threading.Thread(target=self._run_existing_gmail_batch, daemon=True)
        self._batch_thread.start()

    def _run_existing_gmail_batch(self):
        accounts = self.cred_mgr.list_accounts()
        if not accounts:
            self.is_running = False
            self._dispatch_ui(lambda: self.start_btn.configure(state='normal'))
            self._dispatch_ui(lambda: self.stop_btn.configure(state='disabled'))
            return
        try:
            t_cnt = int(self.thread_count_var.get())
        except Exception:
            t_cnt = self.thread_count
        self.thread_count = max(1, t_cnt)

        assigned_targets = []
        for tid in range(1, self.thread_count + 1):
            mapped_email = self.cred_mgr.get_mapping(tid)
            if not mapped_email and (tid - 1) < len(accounts):
                mapped_email = accounts[tid - 1]['email']
            if mapped_email:
                assigned_targets.append((tid, mapped_email))

        if not assigned_targets:
            self._log('❌ No Gmail accounts assigned to active threads.')
            self.is_running = False
            self._dispatch_ui(lambda: self.start_btn.configure(state='normal'))
            self._dispatch_ui(lambda: self.stop_btn.configure(state='disabled'))
            return

        total = len(assigned_targets)
        successful = 0
        failed = 0
        results_lock = threading.Lock()

        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._dispatch_ui(lambda: self.proceed_btn.configure(state='normal', text='Proceed to Dola'))
        self._log('🚀 EXISTING GMAIL ACCOUNT LOGIN BATCH START')
        self._log(f'   Target Accounts: {total}  |  Threads: {len(assigned_targets)}')
        for tid, em in assigned_targets:
            self._log(f'   Profile {tid} → {em}')
            self._update_thread_card(tid, f'T{tid:02d}  ⏳ Queued ({em})', COLORS['text_dim'])
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')

        self._window_slots = compute_layout(total)

        def _worker(tid, email):
            nonlocal successful, failed
            if self._stop_event.is_set() or not self.is_running:
                return False
            if total > 1 and tid > 1:
                stagger_secs = 0.6 * (tid - 1)
                for _ in range(int(stagger_secs / 0.1)):
                    if self._stop_event.is_set() or not self.is_running:
                        return False
                    time.sleep(0.1)
            if self._stop_event.is_set() or not self.is_running:
                return False

            with self.thread_lock:
                self.thread_statuses[tid] = {'running': True, 'step': 'Gmail Login', 'email': email}
            self._update_thread_card(tid, f'T{tid:02d}  🌐 Starting Chrome...', COLORS['warning'])

            stagger_start = ((tid - 1) % 10) * 1.0
            if stagger_start > 0:
                self._update_thread_card(
                    tid, f'T{tid:02d}  ⏳ Launching ({stagger_start:.1f}s)...', COLORS['accent']
                )
                time.sleep(stagger_start)

            pwd = self.cred_mgr.get_account_password(email)
            if not pwd:
                self._log(f'[T{tid}] ❌ Could not decrypt password for {email}.')
                with results_lock:
                    failed += 1
                self._update_thread_card(tid, f'T{tid:02d}  ❌ Decryption Error', COLORS['error'])
                return False

            with self.thread_lock:
                profile_data, profile_path = self.chrome_mgr.create_new_profile(
                    email=email, name=email.split('@')[0].capitalize(), password=''
                )

            slots = getattr(self, '_window_slots', None) or compute_layout(1)
            win_x, win_y, win_w, win_h = slots[(tid - 1) % len(slots)]
            thread_browser = BrowserAutomation(
                headless=False,
                browser_name='chrome',
                chrome_binary=self.chrome_bin_var.get().strip() or None,
                user_data_dir=profile_path,
                window_width=win_w,
                window_height=win_h,
                window_x=win_x,
                window_y=win_y,
                incognito=self.incognito_var.get(),
                initial_url='https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fconsole.cloud.google.com%2F',
                log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
            )
            with self.thread_lock:
                self.active_thread_browsers[tid] = thread_browser
                self.browser_registry[tid] = {
                    'label': f'T{tid}',
                    'tid': tid,
                    'browser': thread_browser,
                    'profile_path': profile_path,
                    'profile_data': profile_data,
                }

            try:
                thread_browser.start_browser()
            except Exception as e:
                try:
                    thread_browser.close_browser()
                except Exception:
                    pass
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=profile_data.get('id'),
                    profile_path=profile_path,
                    current_step='Existing Gmail Chrome Launch',
                    last_successful_step='Init Profile',
                    exception=e,
                    browser=thread_browser,
                )
                self._show_thread_retry_button(tid, email)
                with results_lock:
                    failed += 1
                return False

            self._update_thread_card(tid, f'T{tid:02d}  🔑 Logging into Google...', COLORS['accent'])
            last_err = [None]

            def _st_cb(msg, t=tid):
                self._update_thread_card(t, f'T{t:02d}  {msg[:28]}', COLORS['accent'])
                m_low = msg.lower()
                if 'wrong' in m_low or 'incorrect' in m_low:
                    last_err[0] = 'Wrong Password'
                elif '2-step' in m_low or 'verify' in m_low:
                    last_err[0] = '2FA Required'

            login_ok = thread_browser.login_existing_google_account(
                email=email, password=pwd, status_callback=_st_cb
            )
            if self._stop_event.is_set() or not self.is_running:
                with self.thread_lock:
                    if tid in self.thread_statuses:
                        self.thread_statuses[tid]['running'] = False
                return False

            if login_ok:
                with self.thread_lock:
                    if tid in self.thread_statuses:
                        self.thread_statuses[tid]['logged_in'] = True
                        self.thread_statuses[tid]['step'] = 'Dola Signup'
                self.cred_mgr.update_account_status(
                    email, 'LOGGED_IN', 'Google Cloud Login Success'
                )
                self._update_thread_card(
                    tid, f'T{tid:02d}  🌐 Step: Dola Login...', COLORS['accent']
                )
                self._log(
                    f'[T{tid}] ✅ Google login success ({email}). Now proceeding directly to Dola.com automation...'
                )
                if self._stop_event.is_set() or not self.is_running:
                    return False

                thread_browser.email = email
                dola_ok = thread_browser.dola_continue_with_gmail()
                if not dola_ok:
                    self._log(f'[T{tid}] ⏳ Re-checking Dola login verification...')
                    dola_ok = thread_browser.verify_dola_login(timeout=15)

                if dola_ok:
                    with results_lock:
                        successful += 1
                    with self.thread_lock:
                        if tid in self.thread_statuses:
                            self.thread_statuses[tid]['dola_ready'] = True
                    self.cred_mgr.update_account_login_status(email, 'LOGGED_IN')
                    self._update_vault_stats_ui()
                    self._log(f'[T{tid}] 🎉 Dola account confirmed successfully ({email})!')
                    self._update_thread_card(tid, f'T{tid:02d}  ✅ Dola Ready', COLORS['success'])
                else:
                    with results_lock:
                        failed += 1
                    self._log(
                        f"[T{tid}] ⚠️ Dola login could not be automatically confirmed. "
                        f"Browser kept open. Click 'Retry'."
                    )
                    self._update_thread_card(
                        tid, f'T{tid:02d}  ⚠️ Dola Incomplete', COLORS['warning']
                    )
                    self._show_thread_retry_button(tid, email)
            else:
                with results_lock:
                    failed += 1
                err_txt = last_err[0] or 'Review / Verification Needed'
                st_code = 'ERROR' if 'Password' in err_txt else 'REVIEW'
                self.cred_mgr.update_account_status(email, st_code, err_txt)
                self._update_thread_card(
                    tid, f'T{tid:02d}  ⚠️ {err_txt[:18]} ({email})', COLORS['warning']
                )
                self._show_thread_retry_button(tid, email)
                self._log(
                    f"[T{tid}] ⚠️ Login incomplete or pending verification ({err_txt}). "
                    f"Click 'Retry' to re-run this profile."
                )

            with self.thread_lock:
                if tid in self.thread_statuses:
                    self.thread_statuses[tid]['running'] = False
            self._log(f'[T{tid}] Profile finished. Browser kept open.')
            return True

        with ThreadPoolExecutor(max_workers=min(self.thread_count, total)) as executor:
            self._thread_pool = executor
            futures = [executor.submit(_worker, tid, em) for tid, em in assigned_targets]
            for future in as_completed(futures):
                if self._stop_event.is_set() or not self.is_running:
                    break
                try:
                    future.result()
                except Exception as e:
                    self._log(f'❌ Thread exception: {e}')

        self._thread_pool = None
        self.is_running = False
        for tid, em in assigned_targets:
            with self.thread_lock:
                st = self.thread_statuses.get(tid, {})
                is_done = st.get('logged_in', False)
            if not is_done:
                self._show_thread_retry_button(tid, em)

        self._dispatch_ui(lambda: self.start_btn.configure(state='normal'))
        self._dispatch_ui(lambda: self.stop_btn.configure(state='disabled'))
        self._set_progress(1.0)
        self._set_status(f'Finished  ·  {successful}/{total} logged in')
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._log('🎉 BATCH AUTOMATION COMPLETE!')
        self._log(f'   ✅ Dola Verified: {successful}/{total}')
        self._log(f'   ⚠️ Review / Pending: {failed}/{total}')
        self._log("   🍪 Click 'Generate Cookies' then 'Save All Cookies' to save verified cookies.")
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')

    def _show_thread_retry_button(self, tid, email=None):
        def _apply():
            btn = self.thread_pause_buttons.get(tid)
            if btn and hasattr(btn, 'configure'):
                btn.configure(
                    text='Retry',
                    state='normal',
                    fg_color=COLORS['accent'],
                    hover_color=COLORS['accent_hover'],
                    text_color='#ffffff',
                    command=lambda t=tid, em=email: self._retry_single_thread(t, em),
                )

        self._dispatch_ui(_apply)

    def _show_thread_pause_button(self, tid):
        def _apply():
            btn = self.thread_pause_buttons.get(tid)
            if btn and hasattr(btn, 'configure'):
                btn.configure(
                    text='Pause',
                    state='normal',
                    fg_color=COLORS['btn_warning'],
                    hover_color=COLORS['btn_warning_hover'],
                    text_color=COLORS['text'],
                    command=lambda t=tid: self._toggle_thread_pause(t),
                )

        self._dispatch_ui(_apply)

    def _update_cookies_progress(self, val, msg=''):
        def _apply():
            if not hasattr(self, 'threads_progress_bar'):
                return
            val_clamped = max(0.0, min(1.0, val))
            self.threads_progress_bar.set(val_clamped)
            pct = int(val_clamped * 100)
            if hasattr(self, 'threads_progress_percent'):
                self.threads_progress_percent.configure(text=f'{pct}%' if val > 0 else '')
            if msg and hasattr(self, 'threads_progress_label'):
                color = COLORS['success'] if val_clamped >= 1.0 else COLORS['accent']
                self.threads_progress_label.configure(text=msg, text_color=color)
            if val_clamped >= 1.0:
                self.threads_progress_bar.configure(progress_color=COLORS['success'])
            else:
                self.threads_progress_bar.configure(progress_color=COLORS['accent'])

        self._dispatch_ui(_apply)

    def _retry_single_thread(self, tid, email=None):
        if not email:
            email = self.cred_mgr.get_mapping(tid)
        if not email and tid in self.thread_statuses:
            email = self.thread_statuses[tid].get('email')
        if not email:
            accounts = self.cred_mgr.list_accounts()
            if (tid - 1) < len(accounts):
                email = accounts[tid - 1]['email']

        b = None
        with self.thread_lock:
            meta = self.browser_registry.get(tid)
            if meta:
                b = meta.get('browser')
            if not b:
                b = self.active_thread_browsers.get(tid)

        has_driver = False
        try:
            if b and getattr(b, 'driver', None) and b.driver.window_handles:
                has_driver = True
        except Exception:
            has_driver = False

        if has_driver:
            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
            self._log(
                f"[T{tid}] 🔄 SMART RETRY: Browser is active! Resuming from current page state ({email or 'Account'})..."
            )
            self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
            self._update_thread_card(tid, f'T{tid:02d}  🔄 Resuming...', COLORS['accent'])
            folder = self.folder_var.get().strip() or os.path.join(
                os.path.expanduser('~'), 'Downloads'
            )
            fmt = self.cookie_format_var.get()  # noqa: F841
            if email and hasattr(b, 'email'):
                b.email = email

            def _resume_worker():
                try:
                    driver = b.driver
                    cur_url = ''
                    try:
                        cur_url = (driver.current_url or '').lower()
                    except Exception:
                        pass
                    self._log(f'[T{tid}] Current page: {cur_url[:65]}')

                    if 'dola.com' in cur_url and b.has_dola_session_cookies() and b.verify_dola_login(timeout=5):
                        self._log(f'[T{tid}] ✅ Already on Dola! Account verified.')
                        self._update_thread_card(tid, f'T{tid:02d}  ✅ Dola Ready', COLORS['success'])
                        meta = self.browser_registry.get(tid) or {
                            'label': f'T{tid}',
                            'tid': tid,
                            'browser': b,
                            'profile_path': getattr(b, 'user_data_dir', ''),
                            'profile_data': {'id': f'profile_{tid}', 'name': f'Profile {tid}'},
                        }
                        self._log(
                            f"[T{tid}] 🟢 Ready! Click 'Get Cookies' or 'Get all cookies' to save."
                        )
                        self._add_get_cookies_button(
                            tid, b, folder, meta.get('profile_path'), meta.get('profile_data')
                        )
                        return

                    if 'accounts.google.com' in cur_url and 'myaccount.google.com' not in cur_url:
                        self._log(f'[T{tid}] 👤 Resuming Google OAuth from current screen...')
                        b._handle_google_oauth(timeout=60)
                        b._handle_dola_onboarding(max_steps=4, wait_first=10)
                    elif (
                        'auth/callback' in cur_url
                        or 'birthday' in (driver.page_source or '')[:25000].lower()
                    ):
                        self._log(
                            f'[T{tid}] 🎂 Detected Birthday screen on Retry — filling date & clicking Next...'
                        )
                        b._handle_dola_birthday()
                        b._handle_dola_onboarding(max_steps=4, wait_first=5)
                    elif 'dola.com' in cur_url:
                        self._log(f'[T{tid}] 🌐 Triggering Google Login on Dola...')
                        b._trigger_dola_google_login(max_wait=45)
                        b._handle_google_oauth(timeout=60)
                        b._handle_dola_onboarding(max_steps=4, wait_first=15)
                    else:
                        self._log(f'[T{tid}] 🚀 Navigating to Dola and running full login flow...')
                        b.dola_continue_with_gmail()

                    ok = b.verify_dola_login(timeout=25)
                    if ok:
                        self._log(f'[T{tid}] 🎉 Retry SUCCESSFUL: Dola account confirmed!')
                        self._update_thread_card(tid, f'T{tid:02d}  ✅ Dola Ready', COLORS['success'])
                        meta = self.browser_registry.get(tid) or {
                            'label': f'T{tid}',
                            'tid': tid,
                            'browser': b,
                            'profile_path': getattr(b, 'user_data_dir', ''),
                            'profile_data': {'id': f'profile_{tid}', 'name': f'Profile {tid}'},
                        }
                        self._log(
                            f"[T{tid}] 🟢 Ready! Click 'Get Cookies' or 'Get all cookies' to save."
                        )
                        self._add_get_cookies_button(
                            tid, b, folder, meta.get('profile_path'), meta.get('profile_data')
                        )
                    else:
                        self._log(
                            f'[T{tid}] ⚠️ Dola login could not be confirmed automatically. Browser kept open.'
                        )
                        self._update_thread_card(
                            tid, f'T{tid:02d}  ⚠️ Dola Manual Review', COLORS['warning']
                        )
                        meta = self.browser_registry.get(tid) or {
                            'label': f'T{tid}',
                            'tid': tid,
                            'browser': b,
                            'profile_path': getattr(b, 'user_data_dir', ''),
                            'profile_data': {'id': f'profile_{tid}', 'name': f'Profile {tid}'},
                        }
                        self._add_get_cookies_button(
                            tid, b, folder, meta.get('profile_path'), meta.get('profile_data')
                        )
                except Exception as e:
                    self._log(f'[T{tid}] Retry error: {e}')
                    self._update_thread_card(tid, f'T{tid:02d}  Retry Error', COLORS['error'])

            threading.Thread(target=_resume_worker, daemon=True).start()
            return

        if not email:
            self._log(f'[T{tid}] ❌ No Gmail account assigned to retry.')
            return

        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._log(f'[T{tid}] 🔄 RETRY TRIGGERED: Launching fresh browser for {email}')
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._update_thread_card(tid, f'T{tid:02d}  🔄 Launching Chrome...', COLORS['warning'])
        with self.thread_lock:
            old_b = self.active_thread_browsers.pop(tid, None)
            if tid in self.browser_registry:
                self.browser_registry.pop(tid, None)
        if old_b:
            try:
                old_b.close_browser()
            except Exception:
                pass

        threading.Thread(
            target=lambda: self._run_single_existing_gmail_thread(tid, email), daemon=True
        ).start()

    def _run_single_existing_gmail_thread(self, tid, email):
        with self.thread_lock:
            self.thread_statuses[tid] = {'running': True, 'step': 'Gmail Login', 'email': email}

        pwd = self.cred_mgr.get_account_password(email)
        if not pwd:
            self._log(f'[T{tid}] ❌ Could not decrypt password for {email}.')
            self._update_thread_card(tid, f'T{tid:02d}  ❌ Decryption Error', COLORS['error'])
            self._show_thread_retry_button(tid, email)
            return False

        with self.thread_lock:
            profile_data, profile_path = self.chrome_mgr.create_new_profile(
                email=email, name=email.split('@')[0].capitalize(), password=''
            )

        slots = getattr(self, '_window_slots', None) or compute_layout(max(tid, self.thread_count))
        win_x, win_y, win_w, win_h = slots[(tid - 1) % len(slots)]
        thread_browser = BrowserAutomation(
            headless=False,
            browser_name='chrome',
            chrome_binary=self.chrome_bin_var.get().strip() or None,
            user_data_dir=profile_path,
            window_width=win_w,
            window_height=win_h,
            window_x=win_x,
            window_y=win_y,
            incognito=self.incognito_var.get(),
            initial_url='https://accounts.google.com/ServiceLogin?continue=https%3A%2F%2Fconsole.cloud.google.com%2F',
            log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
        )
        with self.thread_lock:
            self.active_thread_browsers[tid] = thread_browser
            self.browser_registry[tid] = {
                'label': f'T{tid}',
                'tid': tid,
                'browser': thread_browser,
                'profile_path': profile_path,
                'profile_data': profile_data,
            }

        try:
            thread_browser.start_browser()
        except Exception as e:
            try:
                thread_browser.close_browser()
            except Exception:
                pass
            self._log_workflow_failure(
                tid=tid,
                profile_id=profile_data.get('id'),
                profile_path=profile_path,
                current_step='Existing Gmail Chrome Launch (Retry)',
                last_successful_step='Init Profile',
                exception=e,
                browser=thread_browser,
            )
            self._show_thread_retry_button(tid, email)
            return False

        self._update_thread_card(tid, f'T{tid:02d}  🔑 Logging into Google...', COLORS['accent'])
        last_err = [None]

        def _st_cb(msg, t=tid):
            self._update_thread_card(t, f'T{t:02d}  {msg[:28]}', COLORS['accent'])
            m_low = msg.lower()
            if 'wrong' in m_low or 'incorrect' in m_low:
                last_err[0] = 'Wrong Password'
            elif '2-step' in m_low or 'verify' in m_low:
                last_err[0] = '2FA Required'

        login_ok = thread_browser.login_existing_google_account(
            email=email, password=pwd, status_callback=_st_cb
        )
        if login_ok:
            self.cred_mgr.update_account_status(email, 'LOGGED_IN', 'Google Cloud Login Success')
            self._update_thread_card(tid, f'T{tid:02d}  ✅ Logged in ({email})', COLORS['success'])
            self._log(
                f'[T{tid}] ✅ Logged in successfully ({email}). Automated flow stopped. Complete Dola signup manually.'
            )
        else:
            err_txt = last_err[0] or 'Review / Verification Needed'
            st_code = 'ERROR' if 'Password' in err_txt else 'REVIEW'
            self.cred_mgr.update_account_status(email, st_code, err_txt)
            self._update_thread_card(
                tid, f'T{tid:02d}  ⚠️ {err_txt[:18]} ({email})', COLORS['warning']
            )
            self._show_thread_retry_button(tid, email)
            self._log(f"[T{tid}] ⚠️ Login incomplete ({err_txt}). Click 'Retry' to try again.")

        with self.thread_lock:
            if tid in self.thread_statuses:
                self.thread_statuses[tid]['running'] = False
        return login_ok

    def _close_all_chrome(self):
        self.is_running = False
        self._stop_event.set()
        with self.thread_lock:
            for b in list(self.active_thread_browsers.values()):
                b.stop_requested = True
            for m in list(self.browser_registry.values()):
                m['browser'].stop_requested = True

        if getattr(self, '_thread_pool', None):
            try:
                self._thread_pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            self._thread_pool = None

        old_batch = getattr(self, '_batch_thread', None)
        self._batch_thread = None
        self.close_all_btn.configure(state='disabled', text='Closing...')
        self._set_status('Closing all Chrome windows...')
        browsers = [m['browser'] for m in self.browser_registry.values()] + list(
            self.active_thread_browsers.values()
        )

        def _work():
            if old_batch and old_batch.is_alive():
                old_batch.join(timeout=0.2)
            closed = self.chrome_mgr.close_all_profile_chromes()
            threads = []
            seen = set()
            for b in browsers:
                if id(b) in seen:
                    continue
                seen.add(id(b))
                t = threading.Thread(target=b.close_browser, daemon=True)
                t.start()
                threads.append(t)
            for t in threads:
                t.join(timeout=1.5)

            def _done():
                with self.thread_lock:
                    self.browser_registry.clear()
                    self.active_thread_browsers.clear()
                    self.thread_statuses.clear()
                self._clear_thread_cards()
                self._set_progress(0)
                self.start_btn.configure(state='normal')
                self.stop_btn.configure(state='disabled')
                self.close_all_btn.configure(state='normal', text='Close all')
                self._set_status('All Chrome windows closed. Ready for new work.')
                self._log(f'Closed {closed} Chrome window(s). Ready for new work.')
                self._stop_event.clear()

            self._dispatch_ui(_done)

        threading.Thread(target=_work, daemon=True).start()

    def _stop_process(self):
        self.is_running = False
        self._stop_event.set()
        self._log('⬛ Process stopped by user — stopping all threads immediately...')
        self._set_status('Stopping...')
        if getattr(self, '_thread_pool', None):
            try:
                self._thread_pool.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass
            self._thread_pool = None

        old_batch = getattr(self, '_batch_thread', None)
        self._batch_thread = None

        with self.thread_lock:
            for tid, browser in list(self.active_thread_browsers.items()):
                try:
                    browser.stop_requested = True
                    browser.close_browser()
                    self._update_thread_card(tid, f'T{tid:02d}  ⬛ STOPPED', COLORS['text_muted'])
                except Exception:
                    pass
            self.active_thread_browsers.clear()

        if self.browser:
            self.browser.stop_requested = True
            self.browser.close_browser()
        if old_batch and old_batch.is_alive():
            threading.Thread(target=lambda: old_batch.join(timeout=0.2), daemon=True).start()

        self._stop_event.clear()
        self.start_btn.configure(state='normal')
        self.stop_btn.configure(state='disabled')
        self._set_status('Stopped')

    def _log_workflow_failure(
        self,
        tid,
        profile_id,
        profile_path,
        current_step,
        last_successful_step,
        exception,
        browser=None,
    ):
        import traceback

        tb = traceback.format_exc() if sys.exc_info()[0] else ''
        exc_class = type(exception).__name__
        exc_msg = str(exception)
        chrome_pid = None
        chrome_poll = None
        driver_status = 'NOT INITIALIZED'
        cur_url = 'N/A'
        win_handles = 'N/A'
        cdp_port = 'N/A'

        if browser:
            if hasattr(browser, 'chrome_process') and browser.chrome_process:
                chrome_pid = getattr(browser.chrome_process, 'pid', None)
                chrome_poll = browser.chrome_process.poll()
            if hasattr(browser, 'cdp_port') and browser.cdp_port:
                cdp_port = browser.cdp_port
            if getattr(browser, 'driver', None):
                driver_status = 'INITIALIZED'
                try:
                    cur_url = browser.driver.current_url
                except Exception:
                    cur_url = 'Error reading URL'
                try:
                    win_handles = browser.driver.window_handles
                except Exception:
                    win_handles = 'Error reading handles'

        step_display = str(current_step)[:25]
        self._update_thread_card(tid, f'T{tid:02d}  ❌ FAILED — {step_display}', COLORS['error'])
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._log(f'❌ [T{tid:02d} WORKFLOW STEP FAILURE DIAGNOSTICS]:')
        self._log(f'   • Thread ID: T{tid:02d}')
        self._log(f'   • Profile ID: {profile_id}')
        self._log(f'   • Current Workflow Step: {current_step}')
        self._log(f'   • Last Successful Step: {last_successful_step}')
        self._log(f'   • Exception Class: {exc_class}')
        self._log(f'   • Exception Message: {exc_msg}')
        self._log(f'   • Chrome PID: {chrome_pid}  |  Process Status (Poll): {chrome_poll}')
        self._log(f'   • WebDriver Status: {driver_status}')
        self._log(f'   • Current URL: {cur_url}')
        self._log(f'   • Window Handles: {win_handles}')
        self._log(f'   • Profile Directory: {profile_path}')
        self._log(f'   • CDP Port: {cdp_port}')
        if tb and 'NoneType' not in tb:
            self._log(f'   • Traceback:\n{tb}')
        if driver_status == 'INITIALIZED':
            self._log('   🌐 Browser left open for visual inspection and debugging.')
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')

    def _run_concurrent_batch(self):
        total = self.total_accounts_target
        try:
            t_cnt = int(self.thread_count_var.get())
        except (ValueError, TypeError):
            t_cnt = self.thread_count
        self.thread_count = max(1, t_cnt)
        max_workers = min(self.thread_count, total)
        successful = 0
        failed = 0
        results_lock = threading.Lock()

        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._log('🚀 CONCURRENT BATCH START')
        self._log(f'   Accounts: {total}  |  Parallel Threads: {max_workers}')
        self._log(f'   📁 Profiles: {self.chrome_mgr.profiles_dir}')
        try:
            ram = psutil.virtual_memory()
            self._log(
                f'   💾 RAM Available: {ram.available // 1048576}MB / {ram.total // 1048576}MB ({ram.percent}% used)'
            )
            self._log(f'   🖥️ CPU Cores: {psutil.cpu_count(logical=True)}')
        except Exception:
            pass
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')

        start_time = time.time()
        self._window_slots = compute_layout(total)

        def _thread_worker(acc_index):
            nonlocal successful, failed
            tid = acc_index
            pause_evt = threading.Event()
            pause_evt.set()
            self._thread_pause_events[tid] = pause_evt
            with self.thread_lock:
                self.thread_statuses[tid] = {'running': True, 'step': 'Init', 'email': ''}
            self._update_thread_card(tid, f'T{tid:02d}  ⏳ Starting...', COLORS['warning'])

            stagger_delay = (acc_index - 1) * 1.5 if acc_index <= max_workers else 0
            if stagger_delay > 0:
                self._update_thread_card(
                    tid, f'T{tid:02d}  ⏳ Stagger wait {stagger_delay:.0f}s...', COLORS['text_dim']
                )
                for _ in range(int(stagger_delay / 0.1)):
                    if self._stop_event.is_set() or not self.is_running:
                        return False
                    time.sleep(0.1)

            if not self.is_running:
                return False

            try:
                result = self._run_single_account_threaded(tid, total)
                with results_lock:
                    if result:
                        successful += 1
                        em = self.thread_statuses.get(tid, {}).get('email', '?')
                        self._update_thread_card(tid, f'T{tid:02d}  ✅ SUCCESS — {em}', COLORS['success'])
                        self._log(f'✅ Thread {tid}: Account created successfully!')
                    else:
                        failed += 1
                return result
            except Exception as e:
                with results_lock:
                    failed += 1
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=None,
                    profile_path=None,
                    current_step='Thread Worker Execution',
                    last_successful_step='Init',
                    exception=e,
                    browser=self.active_thread_browsers.get(tid),
                )
                return False
            finally:
                def _cleanup_pause_btn():
                    if tid in self.thread_pause_buttons:
                        try:
                            self.thread_pause_buttons[tid].destroy()
                        except Exception:
                            pass
                        self.thread_pause_buttons.pop(tid, None)

                self._dispatch_ui(_cleanup_pause_btn)
                self._thread_pause_events.pop(tid, None)
                with self.thread_lock:
                    if tid in self.thread_statuses:
                        self.thread_statuses[tid]['running'] = False
                has_active_browser = (
                    tid in self.active_thread_browsers
                    and getattr(self.active_thread_browsers[tid], 'driver', None) is not None
                )
                if has_active_browser:
                    self._log(f'[T{tid}] Browser kept open for visual debugging (not auto-closed).')
                else:
                    self._log(f'[T{tid}] Browser session completed.')
                with results_lock:
                    done = successful + failed
                    self._set_progress(done / total)
                    self._set_status(
                        f'Progress {done}/{total}  ·  Done {successful}  ·  Failed {failed}'
                    )

        self._log(f'\n🧵 Launching {max_workers} parallel threads...')
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            self._thread_pool = executor
            futures = {}
            for idx in range(1, total + 1):
                if not self.is_running:
                    break
                future = executor.submit(_thread_worker, idx)
                futures[future] = idx
            for future in as_completed(futures):
                if self._stop_event.is_set() or not self.is_running:
                    break
                acc_idx = futures[future]
                try:
                    future.result()
                except Exception as e:
                    self._log(f'❌ Thread {acc_idx} exception: {e}')

        elapsed = time.time() - start_time
        self._thread_pool = None
        self._dispatch_ui(self._refresh_manager_list)
        self.is_running = False
        self._dispatch_ui(lambda: self.start_btn.configure(state='normal'))
        self._dispatch_ui(lambda: self.stop_btn.configure(state='disabled'))
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._log('🎉 CONCURRENT BATCH COMPLETE!')
        self._log(f'   ✅ Successful: {successful}/{total}')
        self._log(f'   ❌ Failed: {failed}/{total}')
        self._log(f'   🧵 Threads Used: {max_workers}')
        self._log(f'   ⏱️ Total Time: {elapsed:.1f} seconds ({elapsed / 60:.1f} min)')
        if successful > 0:
            self._log(f'   ⚡ Avg per account: {elapsed / successful:.1f}s')
        self._log(f'   📁 All profiles saved: {self.chrome_mgr.profiles_dir}')
        self._log('━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')
        self._set_status(f'Finished  ·  {successful}/{total} created  ·  {elapsed:.0f}s')
        self._set_progress(1.0)

    def _run_single_account_threaded(self, tid, _total_accounts):
        thread_browser = None
        thread_mail_service = None
        profile_data = {}
        profile_path = ''
        current_step = 'Init'
        last_successful_step = 'None'

        try:
            provider_choice = self.provider_var.get()
            is_tempmail_org = 'Temp-Mail.org' in provider_choice
            if not self._check_pause(tid):
                return False

            current_step = 'Step 1: Init profile'
            self._update_thread_card(
                tid, f'T{tid:02d}  🔧 Step 1/7: Init profile...', COLORS['warning']
            )
            self._log(f'[T{tid}] Step 1: Generating name & profile...')
            fn, ln = generate_name()
            pwd = generate_password()
            browser_choice = self.browser_var.get()
            with self.thread_lock:
                profile_data, profile_path = self.chrome_mgr.create_new_profile(
                    email='pending_generation', name=f'{fn} {ln}', password=pwd
                )
            self._log(f'[T{tid}] 📂 Profile created: {os.path.basename(profile_path)}')
            last_successful_step = 'Step 1: Init profile'
            if not self.is_running or not self._check_pause(tid):
                return False

            current_step = 'Step 2: Launch Browser'
            self._update_thread_card(
                tid, f'T{tid:02d}  🌐 Step 2/7: Launching Chrome...', COLORS['warning']
            )
            self._log(f'[T{tid}] Step 2: Launching {browser_choice.upper()}...')
            slots = getattr(self, '_window_slots', None) or compute_layout(1)
            win_x, win_y, win_w, win_h = slots[(tid - 1) % len(slots)]
            thread_browser = BrowserAutomation(
                headless=False,
                browser_name=browser_choice,
                chrome_binary=self.chrome_bin_var.get().strip() or None,
                user_data_dir=profile_path,
                window_width=win_w,
                window_height=win_h,
                window_x=win_x,
                window_y=win_y,
                incognito=self.incognito_var.get(),
                log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
            )
            with self.thread_lock:
                self.active_thread_browsers[tid] = thread_browser
                self.browser_registry[tid] = {
                    'label': f'T{tid}',
                    'tid': tid,
                    'browser': thread_browser,
                    'profile_path': profile_path,
                    'profile_data': profile_data,
                }
            try:
                thread_browser.start_browser()
                last_successful_step = 'Step 2: Launch Browser'
            except Exception as e:
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=profile_data.get('id'),
                    profile_path=profile_path,
                    current_step=current_step,
                    last_successful_step=last_successful_step,
                    exception=e,
                    browser=thread_browser,
                )
                return False

            if not self.is_running or not self._check_pause(tid):
                return False

            current_step = 'Step 3: Generate Email'
            self._update_thread_card(
                tid, f'T{tid:02d}  ✉️ Step 3/7: Generating email...', COLORS['accent_2']
            )
            current_email = None
            pkey = _provider_key(provider_choice)
            if is_tempmail_org:
                self._log(f'[T{tid}] Step 3: Getting Temp-Mail.org email...')
                current_email = thread_browser.get_tempmail_org_email()
            elif pkey == 'cloudflare_gmail' or 'Cloudflare' in provider_choice:
                self._log(
                    f'[T{tid}] Step 3: Generating Cloudflare Custom Domain email (rotating 5 domains)...'
                )
                thread_mail_service = CloudflareDomainGmailService(
                    domains=self.cloudflare_domains_var.get().strip(),
                    gmail_user=self.gmail_user_var.get().strip(),
                    gmail_app_pass=self.gmail_pass_var.get().strip(),
                    log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
                )
                current_email = thread_mail_service.get_email()
            elif 'Firefox Relay' in provider_choice:
                self._log(f'[T{tid}] Step 3: Creating Firefox Relay mask...')
                thread_mail_service = RelayAndGmailService(
                    relay_token=self.relay_token_var.get().strip(),
                    gmail_user=self.gmail_user_var.get().strip(),
                    gmail_app_pass=self.gmail_pass_var.get().strip(),
                    log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
                )
                current_email = thread_mail_service.get_email()
            elif pkey == 'hostinger' or 'Hostinger' in provider_choice:
                self._log(f'[T{tid}] Step 3: Generating Hostinger Custom Domain email...')
                thread_mail_service = HostingerMailService(
                    api_token=self.hostinger_token_var.get().strip(),
                    domain=self.hostinger_domain_var.get().strip(),
                    email_user=self.hostinger_email_var.get().strip(),
                    password=self.hostinger_pass_var.get().strip(),
                    catch_all=self.hostinger_catch_all_var.get(),
                    log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
                )
                current_email = thread_mail_service.get_email()
            elif pkey == 'godaddy' or 'GoDaddy' in provider_choice:
                self._log(f'[T{tid}] Step 3: Generating GoDaddy Custom Domain email...')
                thread_mail_service = GoDaddyMailService(
                    domain=self.godaddy_domain_var.get().strip(),
                    email_user=self.godaddy_email_var.get().strip(),
                    password=self.godaddy_pass_var.get().strip(),
                    server_type=self.godaddy_server_type_var.get().strip(),
                    api_key=self.godaddy_api_key_var.get().strip(),
                    api_secret=self.godaddy_api_secret_var.get().strip(),
                    catch_all=self.godaddy_catch_all_var.get(),
                    log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
                )
                current_email = thread_mail_service.get_email()
            elif pkey == 'custom_imap' or 'Custom Domain' in provider_choice:
                self._log(f'[T{tid}] Step 3: Generating Custom IMAP Domain email...')
                thread_mail_service = CustomDomainIMAPService(
                    imap_host=self.custom_imap_host_var.get().strip(),
                    imap_port=self.custom_imap_port_var.get().strip(),
                    domain=self.custom_domain_var.get().strip(),
                    email_user=self.custom_email_var.get().strip(),
                    password=self.custom_pass_var.get().strip(),
                    catch_all=self.custom_catch_all_var.get(),
                    log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
                )
                current_email = thread_mail_service.get_email()
            else:
                self._log(f'[T{tid}] Step 3: Generating temporary email via API...')
                thread_mail_service = TempMailService(
                    log_callback=lambda msg, t=tid: self._log(f'[T{t}] {msg}'),
                    provider=pkey,
                )
                current_email = thread_mail_service.get_email()

            if not current_email:
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=profile_data.get('id'),
                    profile_path=profile_path,
                    current_step=current_step,
                    last_successful_step=last_successful_step,
                    exception=RuntimeError(
                        f'Email generator returned empty email for provider {provider_choice}'
                    ),
                    browser=thread_browser,
                )
                return False

            with self.thread_lock:
                profile_data['email'] = current_email
                self.chrome_mgr._save_registry()
                self.thread_statuses[tid]['email'] = current_email
            self._update_thread_card(tid, f'T{tid:02d}  ✉️ {current_email}', COLORS['accent_2'])
            self._log(f'[T{tid}] ✅ Email: {current_email}  |  👤 {fn} {ln}')
            last_successful_step = 'Step 3: Generate Email'
            if not self.is_running or not self._check_pause(tid):
                return False

            current_step = 'Step 4: Google Cloud Signup'
            self._update_thread_card(
                tid, f'T{tid:02d}  📝 Step 4/7: Google signup...', COLORS['accent']
            )
            self._log(f'[T{tid}] Step 4: Google Cloud signup — entering email...')
            success = thread_browser.google_signup_enter_email(current_email)
            if not success:
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=profile_data.get('id'),
                    profile_path=profile_path,
                    current_step=current_step,
                    last_successful_step=last_successful_step,
                    exception=RuntimeError('Failed to enter email on Google Cloud signup page'),
                    browser=thread_browser,
                )
                return False
            last_successful_step = 'Step 4: Google Cloud Signup'
            if not self.is_running or not self._check_pause(tid):
                return False

            current_step = 'Step 5: Wait for OTP'
            self._update_thread_card(
                tid, f'T{tid:02d}  ⏳ Step 5/7: Waiting OTP...', COLORS['warning']
            )
            self._log(f'[T{tid}] Step 5: Waiting for OTP...')
            timeout = int(self.timeout_var.get() or 120)
            otp = None
            if is_tempmail_org:
                otp = thread_browser.wait_for_tempmail_org_otp(
                    timeout=timeout,
                    callback=lambda msg, t=tid: self._update_thread_card(
                        t, f'T{t:02d}  ⏳ {msg}', COLORS['warning']
                    ),
                )
            else:
                otp, _ = thread_mail_service.wait_for_otp(
                    timeout=timeout,
                    poll_interval=4,
                    callback=lambda msg, t=tid: self._update_thread_card(
                        t, f'T{t:02d}  ⏳ {msg}', COLORS['warning']
                    ),
                )

            if not self.is_running or not self._check_pause(tid):
                return False
            if not otp:
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=profile_data.get('id'),
                    profile_path=profile_path,
                    current_step=current_step,
                    last_successful_step=last_successful_step,
                    exception=TimeoutError('OTP timeout waiting for email verification code'),
                    browser=thread_browser,
                )
                return False
            self._log(f'[T{tid}] ✅ OTP Received: {otp}')
            last_successful_step = 'Step 5: OTP Received'

            current_step = 'Step 5: Submit OTP'
            self._update_thread_card(
                tid, f'T{tid:02d}  🔑 Step 5/7: Entering OTP...', COLORS['accent']
            )
            if not thread_browser.google_signup_enter_otp(otp):
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=profile_data.get('id'),
                    profile_path=profile_path,
                    current_step=current_step,
                    last_successful_step=last_successful_step,
                    exception=RuntimeError('Google Cloud signup OTP entry returned False'),
                    browser=thread_browser,
                )
                return False
            last_successful_step = 'Step 5: Submit OTP'
            if not self.is_running or not self._check_pause(tid):
                return False

            current_step = 'Step 6: Terms page'
            self._update_thread_card(
                tid, f'T{tid:02d}  Step 6/7: Terms (manual)', COLORS['accent']
            )
            if not self._wait_for_proceed(tid) or not self._check_pause(tid):
                return False
            last_successful_step = 'Step 6: Terms accepted'

            self._update_thread_card(
                tid, f'T{tid:02d}  Checking Google console...', COLORS['accent']
            )
            if not thread_browser.google_signup_finish_remaining(
                timeout=45, should_continue=lambda: self.is_running
            ) and not self.is_running:
                return False
            if not self.is_running or not self._check_pause(tid):
                return False

            self._update_thread_card(
                tid, f'T{tid:02d}  ⏳ Waiting 3s before Dola...', COLORS['text_dim']
            )
            thread_browser.wait_seconds(
                3,
                status_callback=lambda msg, t=tid: self._update_thread_card(
                    t, f'T{t:02d}  ⏳ {msg}', COLORS['text_dim']
                ),
                pause_check=lambda t=tid: self._check_pause(t),
            )
            if not self.is_running or not self._check_pause(tid):
                return False

            current_step = 'Step 6b: Dola Login'
            self._update_thread_card(
                tid, f'T{tid:02d}  🌐 Step 6/7: Dola.com login...', COLORS['accent']
            )
            self._log(f'[T{tid}] Step 6b: Navigating to Dola.com & completing Google OAuth login...')
            login_success = thread_browser.dola_continue_with_gmail()
            if not self.is_running or not self._check_pause(tid):
                return False
            if not login_success:
                self._log(f'[T{tid}] ⏳ Re-checking Dola login verification...')
                login_success = thread_browser.verify_dola_login(timeout=10)
            if not login_success:
                self._log_workflow_failure(
                    tid=tid,
                    profile_id=profile_data.get('id'),
                    profile_path=profile_path,
                    current_step=current_step,
                    last_successful_step=last_successful_step,
                    exception=RuntimeError('Dola login not verified. Browser kept open for manual review.'),
                    browser=thread_browser,
                )
                self._add_get_cookies_button(
                    tid, thread_browser, self.folder_var.get().strip(), profile_path, profile_data
                )
                return False
            self._log(f'[T{tid}] ✅ Dola account confirmed (session persists after reload).')
            self._update_thread_card(tid, f'T{tid:02d}  ✅ Login Verified', COLORS['success'])
            last_successful_step = 'Step 6b: Dola Login'
            if not self.is_running or not self._check_pause(tid):
                return False

            current_step = 'Step 7: Cookie Handling'
            save_folder = self.folder_var.get().strip()
            _chosen_format = self.cookie_format_var.get()  # noqa: F841
            self._log(
                f"[T{tid}] 🟢 Dola account ready! Click 'Get Cookies' or 'Get all cookies' to save."
            )
            self._update_thread_card(tid, f'T{tid:02d}  🟢 Dola Ready', COLORS['success'])
            self._add_get_cookies_button(tid, thread_browser, save_folder, profile_path, profile_data)
            last_successful_step = 'Step 7: Cookie Extraction'
            self._log(f"[T{tid}] 🟢 Done! Browser kept open. Click '🍪 Get Cookies' to save.")
            return True
        except Exception as e:
            self._log_workflow_failure(
                tid=tid,
                profile_id=profile_data.get('id') if isinstance(profile_data, dict) else None,
                profile_path=profile_path,
                current_step=current_step,
                last_successful_step=last_successful_step,
                exception=e,
                browser=thread_browser,
            )
            return False

    def on_closing(self):
        self.is_running = False
        self._closing = True
        try:
            self.withdraw()
        except Exception:
            pass
        try:
            self._save_current_config()
        except Exception:
            pass

        def _bg_cleanup():
            for meta in list(self.browser_registry.values()):
                try:
                    meta['browser'].close_browser()
                except Exception:
                    pass
            with self.thread_lock:
                for _tid, browser in list(self.active_thread_browsers.items()):
                    try:
                        browser.close_browser()
                    except Exception:
                        pass
                self.active_thread_browsers.clear()
            browser = self.browser
            if browser:
                try:
                    browser.close_browser()
                except Exception:
                    pass
            os._exit(0)

        threading.Thread(target=_bg_cleanup, daemon=True).start()
        try:
            self.destroy()
        except Exception:
            pass
        threading.Timer(0.8, lambda: os._exit(0)).start()


if __name__ == '__main__':
    try:
        if sys.stdout is not None and hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    app = DolaCreatorApp()
    app.protocol('WM_DELETE_WINDOW', app.on_closing)
    app.mainloop()
