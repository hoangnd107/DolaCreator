# Custom Domain, Hostinger & GoDaddy Email Setup Guide

This guide explains step-by-step how to connect your own domain using **Hostinger Mail API / IMAP** or **GoDaddy Email / API** to automatically generate custom domain email accounts and instantly retrieve verification OTP codes.

---

## 🌟 Why Use Your Own Domain?
1. **100% Delivery Rate**: Target services never blacklist private custom domains, unlike public temporary email services.
2. **Unlimited Accounts (Catch-All)**: When Catch-All is turned on, any email like `dola_01@yourdomain.com`, `dola_02@yourdomain.com`, etc. is automatically routed into your single inbox.
3. **Instant OTP Retrieval**: Codes arrive in seconds and are automatically extracted by this application.

---

## ☁️ PART 0: Cloudflare Free Email Routing (5 Domains Auto-Rotate — 100% Free)

If your domains (`exampledomain1.com`, `exampledomain2.com`, `exampledomain3.com`, `exampledomain4.com`, `exampledomain5.com`) are added to Cloudflare:

### Step 1: Enable Email Routing in Cloudflare
For each of your domains in Cloudflare dashboard:
1. Open the domain in [https://dash.cloudflare.com](https://dash.cloudflare.com).
2. In the left menu, click **Email Routing** (or **Email**).
3. If it is your first time, click **Enable Email Routing** (Cloudflare will automatically add the required MX and SPF DNS records with 1 click).

### Step 2: Set Destination Email & Verify
1. In the **Email Routing** tab, go to **Destination addresses**.
2. Add your Gmail address: `yourgmail@gmail.com`.
3. Cloudflare will send a verification email to `yourgmail@gmail.com`. Open Gmail and click **Verify email address**.

### Step 3: Enable the Catch-All Rule
1. Under **Routing rules**, locate **Catch-all rule**.
2. Click **Edit** or toggle **Enable**.
3. Set **Action** to `Send to` and select `yourgmail@gmail.com`.
4. Click **Save**.

Repeat this for all 5 domains. Now, whenever a verification code is sent to ANY email address like `dola_abc@exampledomain1.com` or `dola_xyz@exampledomain2.com`, Cloudflare forwards it to your Gmail instantly!

---

## 🔷 PART 1: Hostinger Setup Guide

Hostinger offers two integration methods: **Hostinger Mail API** and **Hostinger IMAP**. Both work seamlessly with this tool!

### Method A: Hostinger Mail API (Recommended)
1. **Log in to Hostinger hPanel**: Go to [https://hpanel.hostinger.com](https://hpanel.hostinger.com).
2. **Navigate to Emails**:
   - In the left sidebar, click **Emails**.
   - Select your domain (e.g., `yourdomain.com`).
3. **Open API Access / Agentic Mail**:
   - Look for **Agentic Mail** or **API Access** under email tools.
   - Or go to **Dev Tools → API** in hPanel.
4. **Generate New API Token**:
   - Click **Create Token** or **Generate API Token**.
   - Give it a name (e.g., `DolaCreator`).
   - Grant permissions for **Mail / Read Messages**.
   - Copy your token (it starts with `Bearer ...` or a token string).
5. **Paste into DolaCreator**:
   - Open **Settings** tab in the app.
   - Set **Email Provider** to **Hostinger (Custom Domain API / IMAP)**.
   - Paste the token into **Hostinger API Token**.
   - Enter your domain name into **Domain** (e.g., `yourdomain.com`).
   - Click **Test Hostinger Connection**.

### Method B: Hostinger Catch-All + IMAP (Fast & Easiest)
1. In Hostinger hPanel, go to **Emails → yourdomain.com**.
2. Click **Create Email Account** (e.g. `main@yourdomain.com`) and set a password.
3. Enable **Catch-All**:
   - Under Email Management, click **Catch-all email**.
   - Select your domain and forward all emails to `main@yourdomain.com`.
4. In the app:
   - Set **Hostinger Email**: `main@yourdomain.com`
   - Set **Hostinger Password**: your mailbox password
   - Set **Domain**: `yourdomain.com`
   - Leave **Enable Catch-all** checked.
   - Click **Test Hostinger Connection**.

---

## 🔶 PART 2: GoDaddy Setup Guide

GoDaddy provides email hosting through **Microsoft 365** or legacy **Workspace Webmail**.

### Step 1: Check your GoDaddy Email Type
- **Microsoft 365 (Default for most accounts)**:
  - IMAP Server: `outlook.office365.com`
  - Port: `993` (SSL)
- **GoDaddy Workspace Webmail**:
  - IMAP Server: `imap.secureserver.net`
  - Port: `993` (SSL)

### Step 2: Get Your Credentials
1. Enter your full GoDaddy email address (e.g. `admin@yourdomain.com`).
2. Enter your password.
   - *Note for Microsoft 365 with 2-Step Verification*: If your organization or account requires 2FA, generate an **App Password** from Microsoft Security Settings:
     1. Go to [https://account.activedirectory.windowsazure.com/rpr/apppasswords.aspx](https://account.activedirectory.windowsazure.com/rpr/apppasswords.aspx) or Microsoft 365 Security Info.
     2. Create a new App Password and paste it into the password field.

### Step 3: (Optional) GoDaddy Developer API Keys
If you want the app to verify your domain status via GoDaddy's API:
1. Go to the [GoDaddy Developer Portal](https://developer.godaddy.com/keys).
2. Log in with your GoDaddy account.
3. Click **Create New API Key**.
4. Select environment: **Production**.
5. Give it a name and click **Submit**.
6. Copy the **Key** and **Secret** and paste them into the app's GoDaddy API fields.

### Step 4: Configure Catch-All / Email Forwarding on GoDaddy
1. Go to **GoDaddy My Products → Domains**.
2. Click your domain and go to **Manage DNS** or **Email Forwarding**.
3. Create a catch-all or wildcard forwarder pointing to your primary mailbox address.

---

## 🌐 PART 3: Universal Custom Domain IMAP (cPanel / Namecheap / Zoho / Any Host)

If your domain email is hosted on any other provider:
1. Set Email Provider to **Custom Domain (Universal IMAP)**.
2. Enter your server's IMAP host (e.g., `mail.yourdomain.com` or `imap.zoho.com`).
3. Port: `993` (SSL).
4. Enter your email and password.
5. If your host supports catch-all, check **Enable Catch-all** to automatically generate unlimited unique emails!

---

## 🚀 How to Run with Custom Domain

1. Open the app and switch to the **Settings** tab.
2. Under **Custom Domain & API Settings**, choose **Hostinger** or **GoDaddy**.
3. Fill in your details and click **Test Connection** to see the green confirmation message.
4. Go back to the **Create** tab and click **Start Creation**!
5. Watch the Live Log:
   - Step 3 generates an email address on your domain.
   - Step 4 submits the email address.
   - Step 5 receives the incoming email from your domain and extracts the OTP code automatically!
