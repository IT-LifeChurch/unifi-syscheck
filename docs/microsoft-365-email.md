# Sending the reports from Microsoft 365 (Outlook)

The system check sends email through **Microsoft Graph**. Microsoft is retiring
plain username/password sign-in for SMTP in Exchange Online, so Graph is the
supported way for an unattended script to send mail.

You need someone with **Microsoft 365 admin** rights for steps 1 to 5.

## 1. Pick the mailbox the reports come from
Use a dedicated address such as `network-alerts@yourchurch.org`.
In the Microsoft 365 admin center: *Teams & groups → Shared mailboxes → Add a
shared mailbox*. A shared mailbox needs no license.

## 2. Register an app
1. Go to <https://entra.microsoft.com> → *Identity → Applications → App registrations → New registration*.
2. Name: `UniFi syscheck`. Supported account types: *Accounts in this organizational directory only*. Leave Redirect URI empty. Click **Register**.
3. On the app's Overview page, copy:
   - **Application (client) ID**
   - **Directory (tenant) ID**

## 3. Create a client secret
*Certificates & secrets → Client secrets → New client secret*. Description
`syscheck mac mini`, expiry **24 months**. Copy the **Value** right away (it is
shown once). Put a reminder on your calendar to renew it before it expires.

## 4. Allow it to send mail
*API permissions → Add a permission → Microsoft Graph → Application permissions*
→ search **Mail.Send** → tick it → *Add permissions*. Then click **Grant admin
consent for <your organization>**.

## 5. Limit it to the alerts mailbox (strongly recommended)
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

## 6. Add the settings on the Mac mini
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
