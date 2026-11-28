# DolaCreator

Desktop automation tool and persistent Chrome profile manager for `dola.com` account setup, email verification OTP extraction, and session cookie export.

## Features

- **Multiple Email / Account Modes**:
  - Public temporary email providers (`Temp-Mail.io`, `Mail.tm`, `Inboxes.com`, `Guerrilla Mail`)
  - Custom domains (`Cloudflare Email Routing + Gmail IMAP`, `Hostinger Mail API / IMAP`, `GoDaddy M365 / Workspace IMAP`, `Universal IMAP`)
  - `Firefox Relay + Gmail IMAP`
  - Existing Gmail Vault (DPAPI-protected on Windows) & `google_accounts.txt` batch auto-login
- **Real Chrome Profile Management**:
  - Persistent per-account Chrome profile directories (`chrome_profiles_dir`)
  - Bulk open, multi-select, search, filter, delete, and cookie export (`text` or `json`)
  - Multi-threaded batch execution with clean pause/stop controls and temporary cache cleanup
- **Built-in Desktop UI**:
  - Built with `customtkinter` (`Create`, `Profiles`, `Settings` tabs, live log console, and progress tracking)

## Project Structure

- `app.py` — Main desktop GUI application (`DolaCreatorApp`)
- `browser_automation.py` — Selenium WebDriver lifecycle, Google login/OAuth, OTP submission, and cookie extraction
- `chrome_manager.py` — Persistent Chrome profile scanning, launching, and deletion
- `domain_email_service.py` — Hostinger, GoDaddy, Cloudflare+Gmail, and Universal IMAP email/OTP services
- `relay_service.py` — Config management (`config.json`) and Firefox Relay + Gmail IMAP service
- `tempmail_tool.py` — TempMail provider cascade, OTP regex extraction, and `GoogleAccountManager`
- `gmail_credential_manager.py` — Encrypted Gmail credential vault (Windows DPAPI)
- `window_layout.py` — Responsive window sizing helper
- `DOMAIN_AND_API_SETUP_GUIDE.md` — Custom domain, Hostinger, GoDaddy, and Cloudflare Email Routing setup instructions

## Setup

1. Install Python 3.11 or 3.12 (Windows recommended).
2. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
3. Copy example files as needed (runtime config files are gitignored):
   ```powershell
   copy config.example.json config.json
   copy google_accounts.example.txt google_accounts.txt
   ```
4. Launch the application:
   ```powershell
   python app.py
   ```

## Build Standalone Executable

```powershell
pyinstaller --noconfirm DolaCreator.spec
```

The standalone windowed executable is generated at `dist/DolaCreator.exe`.
