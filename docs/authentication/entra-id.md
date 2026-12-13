# Azure Entra ID (Azure AD) OIDC Setup

This guide shows how to configure PrintOps's OIDC integration with **Microsoft Azure Entra ID** (formerly Azure Active Directory).

---

## Prerequisites

- An Azure account with permission to register applications in Entra ID.
- PrintOps ≥ 1.0 with OIDC enabled (**Settings → Users & Security → SSO / OIDC**).

---

## 1. Register an Application in Azure

1. Open the [Azure Portal](https://portal.azure.com) and navigate to **Entra ID → App registrations → New registration**.
2. Set a display name (e.g. `PrintOps`).
3. Under **Supported account types**, select the option that matches your organisation.
4. Add a **Redirect URI** of type **Web**:
   ```
   https://<your-printops-host>/api/v1/auth/oidc/callback
   ```
5. Click **Register**.

---

## 2. Create a Client Secret

1. In your app registration, go to **Certificates & secrets → Client secrets → New client secret**.
2. Choose an expiry and click **Add**.
3. **Copy the secret value immediately** — it is only shown once.

---

## 3. Gather the Required Values

| Value | Where to find it |
|---|---|
| **Issuer URL** | **Overview → Endpoints** — copy the *OpenID Connect metadata document* URL and strip `/.well-known/openid-configuration` from the end. It looks like `https://login.microsoftonline.com/<tenant-id>/v2.0`. |
| **Client ID** | **Overview → Application (client) ID** |
| **Client Secret** | The secret value you copied above |

---

## 4. Add the Provider in PrintOps

Go to **Settings → Users & Security → SSO / OIDC → Add Provider** and enter the following values.

| Field | Value |
|---|---|
| Name | `Azure Entra ID` (or any label you prefer) |
| Issuer URL | `https://login.microsoftonline.com/<tenant-id>/v2.0` |
| Client ID | Your Application (client) ID |
| Client Secret | The secret you created |
| Scopes | `openid email profile` |
| **Email Claim** | `preferred_username` when your tenant supplies a value in email address format |
| Require Email Verified | Keep enabled. This setting governs the standard `email` claim. |
| Auto-link existing accounts | Keep **Off** unless you intend to link existing accounts and the provider supplies a matching verified email. |

PrintOps encrypts the saved OIDC client secret at rest by default. Under the
default configuration, PrintOps refuses new secret writes if encryption is
unavailable.

### Why `preferred_username`?

According to the [Microsoft Entra ID token claims reference](https://learn.microsoft.com/en-us/entra/identity-platform/id-token-claims-reference), `preferred_username` can contain an email address, a phone number, or another username. PrintOps uses a configured custom claim as an email identifier only when its value is in email address format.

For automatic linking of an existing account, PrintOps also requires the provider's standard `email` claim to match the custom claim and `email_verified` to be true. With **Require Email Verified** enabled, accepting the standard `email` claim also requires `email_verified` to be true.

---

## 5. (Optional) Token Lifetime

Microsoft Entra ID generally assigns access tokens a default lifetime of 60 to 90 minutes. See [Microsoft's access token documentation](https://learn.microsoft.com/en-us/entra/identity-platform/access-tokens#token-lifetime).

PrintOps issues its own session token after OIDC sign-in. Set the maximum lifetime for new sessions under **Settings → Users & Security → Authentication → Session Policy**. The default is 24 hours.

---

## 6. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Login redirects to Entra but returns "OIDC login failed" | Redirect URI mismatch — check the URI registered in Azure exactly matches PrintOps's callback URL, including scheme and trailing path. |
| User created but email is empty | Check that Entra supplies the configured claim in email address format. If the standard `email` claim is used with **Require Email Verified** enabled, check that `email_verified` is true. |
| "Invalid client" error from Azure | Client secret has expired or was copied incorrectly. Rotate the secret in Azure and update the provider in PrintOps. |
| Login works but wrong user is linked | Review the existing account link and keep **Auto-link existing accounts** off while you check it. |
