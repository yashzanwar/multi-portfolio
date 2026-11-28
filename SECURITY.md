# Security

This app runs only on your own machine and talks to your broker accounts.

- Never commit `.env`, `*.db`, `backend/backups/` or `backend/data/`. They hold API keys,
  encrypted session tokens, TOTP secrets and browser profiles.
- Credentials entered in the app are encrypted with `ENCRYPTION_KEY` (or a key in the macOS
  Keychain). Anyone with both the database and the key can log in to your brokers.
- The backend only accepts requests from `127.0.0.1`/`localhost`. The single exception is the
  Upstox token webhook. Do not expose the backend to the internet.
- If a secret is ever leaked, revoke and regenerate it in the broker's developer console.

Please report vulnerabilities privately via GitHub Security Advisories, not public issues.
