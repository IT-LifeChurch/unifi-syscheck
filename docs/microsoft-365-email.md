# Sending the reports from Outlook (Microsoft 365)

There are two ways. **Option A** (one-time sign-in) is what LifeChurch chose.

## Option A: sign an Outlook account in once on the Mac mini

The reports are sent *as* that account, and appear in its Sent Items.

### A1. Register a small app (Microsoft 365 admin, ~5 minutes)
1. Go to <https://entra.microsoft.com> → *Identity → Applications → App registrations → New registration*.
2. Name `UniFi syscheck`, *Accounts in this organizational directory only*, no Redirect URI → **Register**.
3. Copy the **Application (client) ID** and **Directory (tenant) ID** from the Overview page.
4. *Authentication* → scroll to **Advanced settings** → **Allow public client flows: Yes** → **Save**.
5. *API permissions → Add a permission → Microsoft Graph → Delegated permissions* → tick **Mail.Send** (User.Read is already there) → *Add permissions*. If your organization requires it, click **Grant admin consent**.

No client secret and no PowerShell are needed for this option.

### A2. Add the IDs and recipients on the Mac mini
`nano .env`:
```
GRAPH_TENANT_ID=<Directory (tenant) ID>
GRAPH_CLIENT_ID=<Application (client) ID>
SYSCHECK_EMAIL_TO=you@yourchurch.org
SYSCHECK_SUMMARY_EMAIL_TO=you@yourchurch.org,someone@yourchurch.org
```
Leave `GRAPH_CLIENT_SECRET`, `GRAPH_SENDER` and the `SMTP_*` lines empty.

### A3. Sign in (once)
```
./email-login.sh
```
It prints a code. On any computer (or Firefox on the Mac mini) open
<https://microsoft.com/devicelogin>, enter the code, and sign in with the
Outlook account the reports should come from. The terminal then says
"Signed in. Reports will be sent from …".

The sign-in is saved in `data/outlook-token.json` (readable only by you) and
renews itself every time the check runs. If the account's password is changed
or the sign-in is revoked, the next report fails with a clear message: just run
`./email-login.sh` again.

### A4. Test
```
./send-now.sh
```

---

## Option B: app with a secret and a shared mailbox (no personal account)

### 1. Pick the mailbox the reports come from
Use a dedicated address such as `network-alerts@yourchurch.org`.
In the Microsoft 365 admin center: *Teams & groups → Shared mailboxes → Add a
shared mailbox*. A shared mailbox needs no license.

### 2. Register an app
1. Go to <https://entra.microsoft.com> → *Identity → Applications → App registrations → New registration*.
2. Name: `UniFi syscheck`. Supported account types: *Accounts in this organizational directory only*. Leave Redirect URI empty. Click **Register**.
3. On the app's Overview page, copy:
   - **Application (client) ID**
   - **Directory (tenant) ID**

### 3. Create a client secret
*Certificates & secrets → Client secrets → New client secret*. Description
`syscheck mac mini`, expiry **24 months**. Copy the **Value** right away (it is
shown once). Put a reminder on your calendar to renew it before it expires.

### 4. Allow it to send mail
*API permissions → Add a permission → Microsoft Graph → Application permissions*
→ search **Mail.Send** → tick it → *Add permissions*. Then click **Grant admin
consent for <your organization>**.

### 5. Limit it to the alerts mailbox (strongly recommended)
By default Mail.Send lets the app send as *any* mailbox. Restrict it to the one
mailbox, in Exchange Online PowerShell:

```powershell
Connect-ExchangeOnline
New-ApplicationAccessPolicy -AppId <Application (client) ID> `
  -PolicyScopeGroupId network-alerts@yourchurch.org `
  -AccessRight RestrictAccess -Description "UniFi syscheck may only send as network-alerts"
Test-ApplicationAccessPolicy -AppId <Application (client) ID> -Identity network-alerts@yourchurch.org
```
(The test should say `AccessCheckResult : Granted`.)

### 6. Add the settings on the Mac mini
`nano .env` and fill in:

```
GRAPH_TENANT_ID=<Directory (tenant) ID>
GRAPH_CLIENT_ID=<Application (client) ID>
GRAPH_CLIENT_SECRET=<secret Value>
GRAPH_SENDER=network-alerts@yourchurch.org
SYSCHECK_EMAIL_TO=you@yourchurch.org
SYSCHECK_SUMMARY_EMAIL_TO=you@yourchurch.org,someone@yourchurch.org
```

Leave the `SMTP_*` lines empty. Then send a test with `./send-now.sh`.
