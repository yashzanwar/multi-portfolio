# Multi-broker portfolio dashboard

A local, self-hosted dashboard that consolidates holdings, positions and realised P&L across
Zerodha (Kite), Angel One, Upstox and Groww, plus mutual funds from CAS statements. Live prices
stream from Angel One SmartAPI. Includes an optional macOS menu-bar app.

> Not financial advice. Use at your own risk. Any live-trading features place real orders.

## Requirements
- Python 3.12, Node 20+, macOS (for the menu-bar app and Keychain; the web app runs anywhere)
- API access for the brokers you use (Kite Connect, Angel SmartAPI, Upstox, Groww Trade API)

## Setup
```bash
cp .env.example .env      # fill in only what you need
make install
make backend              # http://127.0.0.1:8000
make frontend             # http://127.0.0.1:5173
```
Add accounts from the **Accounts** page. Secrets entered there are stored encrypted locally.

Broker callback URLs: `http://127.0.0.1:8000/api/accounts/callback/kite` and `.../upstox`.

## Development
`make check` runs lint, type checks and tests.

See [SECURITY.md](SECURITY.md) before running this with real accounts.
