# Multi-Broker Portfolio Dashboard
## Master Product + Engineering Specification for GitHub Copilot

> **Purpose:** Build a local-first personal investment portfolio aggregation dashboard for an Indian investor.
>
> **Broker setup:** 3 Zerodha Kite accounts + 1 Angel One account + 1 Upstox account.
>
> **Primary goal:** Consolidate all holdings into one trustworthy UI with live current value/P&L, while allowing drill-down by broker and individual account.

---

# 1. Product Definition

Build a modern personal wealth-management dashboard for an Indian investor.

The application must:

- Consolidate holdings across:
  - 3 Zerodha Kite accounts
  - 1 Angel One account
  - 1 Upstox account
- Show a single consolidated portfolio.
- Show current market value and P&L.
- Allow drill-down:
  - Overall portfolio
  - Individual stock/security
  - Broker
  - Individual broker account
- Provide live/near-live portfolio valuation using a separate market-data provider.
- Remain useful even when one broker API temporarily fails.
- Be designed as a serious financial application, not a generic SaaS dashboard.

The product should feel like a **premium personal wealth-management terminal**: calm, trustworthy, minimal, precise, and data-focused.

---

# 2. Core Product Principles

1. **Correctness over decoration**
2. **Fast scanning over visual complexity**
3. **Financial meaning must be obvious**
4. **Broker-specific complexity stays in the backend**
5. **Frontend should never know broker API response formats**
6. **Use ISIN/security identity as the canonical instrument identity**
7. **Never average average prices incorrectly**
8. **Partial broker failures must not break the complete portfolio**
9. **Live prices should come from a dedicated MarketDataProvider abstraction**
10. **Build and polish the UI with mock data before connecting real brokers**

---

# 3. Technology Stack

## Backend

Use:

- Python
- FastAPI
- Pydantic
- SQLAlchemy
- SQLite initially
- Keep database layer compatible with PostgreSQL
- WebSockets for realtime updates
- httpx or equivalent async HTTP client
- Structured logging
- pytest for testing

Suggested backend structure:

```text
backend/
├── app/
│   ├── main.py
│   ├── config.py
│   ├── database.py
│   │
│   ├── api/
│   │   ├── routes/
│   │   │   ├── dashboard.py
│   │   │   ├── holdings.py
│   │   │   ├── accounts.py
│   │   │   ├── brokers.py
│   │   │   └── auth.py
│   │   └── websocket.py
│   │
│   ├── brokers/
│   │   ├── base.py
│   │   ├── kite.py
│   │   ├── angel_one.py
│   │   └── upstox.py
│   │
│   ├── market_data/
│   │   ├── base.py
│   │   └── angel_one.py
│   │
│   ├── portfolio/
│   │   ├── models.py
│   │   ├── normalizer.py
│   │   ├── consolidator.py
│   │   └── calculations.py
│   │
│   ├── services/
│   │   ├── sync.py
│   │   ├── valuation.py
│   │   └── account_service.py
│   │
│   └── security/
│       └── secrets.py
│
├── tests/
└── requirements.txt
```

## Frontend

Use:

- React
- TypeScript
- Vite
- Tailwind CSS
- Lucide icons
- Mature React charting library
- TanStack Query or equivalent for API state
- WebSocket client for live updates

Suggested structure:

```text
frontend/
├── src/
│   ├── app/
│   ├── components/
│   │   ├── dashboard/
│   │   ├── holdings/
│   │   ├── accounts/
│   │   ├── charts/
│   │   └── common/
│   ├── pages/
│   │   ├── Dashboard.tsx
│   │   ├── Holdings.tsx
│   │   ├── Accounts.tsx
│   │   └── Settings.tsx
│   ├── hooks/
│   ├── services/
│   ├── types/
│   └── utils/
```

---

# 4. High-Level Architecture

```text
Browser
   ↓
React Portfolio App
   ↓
FastAPI Backend
   ↓
Broker Adapters
   ├── KiteAdapter × 3
   ├── AngelOneAdapter
   └── UpstoxAdapter
   ↓
Normalized Holdings
   ↓
Portfolio Consolidation Engine
   ↓
Valuation Engine
   ↑
MarketDataProvider
   └── Initially Angel One live market data
   ↓
Backend WebSocket
   ↓
React UI
```

The frontend should never directly call broker APIs.

The backend should:

1. Authenticate with brokers.
2. Fetch holdings/positions.
3. Normalize broker-specific data.
4. Resolve securities.
5. Consolidate duplicate securities.
6. Fetch live prices.
7. Calculate portfolio metrics.
8. Push updates to frontend.

---

# 5. Broker Integration Strategy

## Zerodha Kite

Use Kite primarily for:

- Holdings
- Positions
- Account information required for the dashboard

Do not require Kite market-data APIs merely to calculate portfolio valuation if another valid market-data provider is being used.

Important:

- Keep the Kite integration behind `KiteAdapter`.
- Do not leak Kite-specific response structures into the frontend.
- Verify current 2026 authentication, authorization, token lifecycle, and multi-account/API-app rules before implementation.
- Do not assume that one API configuration can automatically authorize all three accounts without validating the current Kite rules.

## Angel One

Use Angel One for:

- Angel One holdings/portfolio data where needed
- Initial live market-data provider

Create:

```text
AngelOneBrokerAdapter
AngelOneMarketDataProvider
```

These should be separate abstractions even if they use the same underlying broker integration.

This allows the market-data provider to be replaced later.

## Upstox

Use Upstox for:

- Long-term holdings
- Positions if required
- Account data needed by the dashboard

Verify current 2026 API entitlement, pricing, limits, authentication flow, and market-data availability before implementation.

---

# 6. Canonical Security Model

Do NOT treat broker trading symbols as the primary identity.

Example:

```text
Kite:       RELIANCE
Angel One:  RELIANCE-EQ
Upstox:     RELIANCE
```

These should resolve to the same canonical security.

Prefer:

```text
ISIN
```

as the primary security identity wherever available.

Suggested normalized model:

```text
Security
├── id
├── isin
├── symbol
├── exchange
├── company_name
├── sector
└── metadata
```

Broker-specific mappings should be stored separately:

```text
BrokerInstrument
├── broker
├── broker_symbol
├── exchange
├── instrument_token
└── security_id
```

---

# 7. Normalized Holding Model

Each broker response should be transformed into a common structure.

Example:

```text
Holding
├── account_id
├── security_id
├── quantity
├── average_buy_price
├── invested_value
├── current_price
├── current_value
├── unrealized_pnl
├── pnl_percentage
├── day_pnl
└── as_of
```

Never let the UI calculate financial values independently.

The backend should be the source of truth.

---

# 8. Correct Portfolio Consolidation

Example:

```text
RELIANCE

Kite Account 1: 50 shares
Kite Account 2: 75 shares
Kite Account 3: 25 shares
Angel One:      40 shares
Upstox:         60 shares
--------------------------------
Total:         250 shares
```

If Angel One provides the live LTP:

```text
Current Value = 250 × Live LTP
```

For cost basis, calculate from actual quantities and values.

Do NOT do this:

```text
(average1 + average2 + average3) / 3
```

Instead:

```text
Total Cost =
(quantity1 × average1)
+ (quantity2 × average2)
+ ...

Weighted Average Cost =
Total Cost / Total Quantity
```

Then:

```text
Current Value =
Total Quantity × Current LTP

Unrealized P&L =
Current Value - Total Cost

P&L % =
(Unrealized P&L / Total Cost) × 100
```

Use high-precision decimal arithmetic where appropriate.

Avoid floating-point rounding errors in financial calculations.

---

# 9. Portfolio Dashboard

The primary dashboard should contain:

## Header

- Portfolio name
- Last synced time
- Connection/sync status
- Refresh action
- Settings/account menu

## Main Portfolio Summary

Show:

- Total invested
- Current value
- Overall P&L
- Overall P&L %
- Today's P&L
- Today's P&L %

Example hierarchy:

```text
Portfolio Value

₹42,84,320

+₹6,24,850   +17.08%

Today's P&L
+₹18,420     +0.43%
```

The main value should dominate visually.

P&L should be visually meaningful but not excessively large.

---

# 10. Portfolio Performance Chart

Create a clean performance chart.

Possible controls:

- 1D
- 1W
- 1M
- 3M
- 6M
- 1Y
- All

Do not make the chart overly decorative.

Avoid:

- Gradient chart fills
- Glowing lines
- Excessive grid lines
- Heavy borders
- Giant chart containers

Use a restrained financial-terminal style.

---

# 11. Holdings Table

The holdings table is one of the most important components.

Suggested columns:

| Security | Qty | Avg. Cost | LTP | Invested | Current Value | Day P&L | Overall P&L |
|---|---:|---:|---:|---:|---:|---:|---:|

Requirements:

- Right-align numerical columns.
- Use tabular numerals.
- Make security name easy to scan.
- Keep column hierarchy strong.
- Support sorting.
- Support search.
- Support filtering.
- Allow click on a holding to open detail view.
- Use subtle row hover state.
- Avoid excessive row separators.

Use:

```css
font-variant-numeric: tabular-nums;
```

for financial numbers.

---

# 12. Holding Detail Drawer

Clicking a stock/security should open a right-side drawer or detail panel.

Show:

```text
RELIANCE
Reliance Industries Ltd.

Current Price
₹1,425.20

Overall P&L
+₹84,250
+14.82%

Quantity
250

Average Cost
₹1,239.50

Invested
₹3,09,875

Current Value
₹3,56,300
```

Then show allocation by account:

```text
Kite Personal      50
Kite Family        75
Kite Long Term     25
Angel One          40
Upstox              60
```

This makes consolidation transparent.

---

# 13. Account Allocation

Dashboard should provide portfolio allocation by broker/account.

Example:

```text
Portfolio

Zerodha
₹24.8L       58%

Angel One
₹8.6L        20%

Upstox
₹9.4L        22%
```

Allow drilling down:

```text
Zerodha
 ├── Account 1
 ├── Account 2
 └── Account 3
```

The account names should be user-configurable.

---

# 14. Accounts Page

Create a dedicated Accounts page.

Show cards/rows for:

```text
Zerodha — Personal
Connected
Last synced: 2 min ago

Zerodha — Family
Connected
Last synced: 2 min ago

Zerodha — Long Term
Needs reconnect

Angel One — Trading
Connected

Upstox — Long Term
Connected
```

Avoid making every item a huge rounded card.

Prefer compact rows with:

- Broker logo/icon
- Account nickname
- Masked account identifier
- Status
- Last sync
- Actions

---

# 15. Connect Account UX

Primary action:

```text
+ Connect account
```

Flow:

```text
Connect account
       ↓
Choose broker
       ↓
Official broker authorization flow
       ↓
Successful authorization
       ↓
Show masked account identifier
       ↓
Ask for custom account name
       ↓
Save account
       ↓
Initial portfolio sync
```

The user should NOT enter broker passwords into this application.

Use official broker authentication/authorization flows.

---

# 16. Multiple Kite Accounts UX

The user should be able to add multiple Kite accounts naturally.

Example:

```text
Accounts

Zerodha
  Personal
  Family
  Long Term

+ Add another Zerodha account
```

When the user clicks:

```text
+ Add another Zerodha account
```

repeat the official authorization flow.

After authorization:

```text
Account detected: ****1234

Give this account a name:
[ Long Term             ]

[Save account]
```

Allow account nickname editing later.

---

# 17. Connection Status

Use simple states:

- Connected
- Syncing
- Needs reconnect
- Error
- Disabled

Do not show:

```text
FBSOpenApplicationServiceErrorDomain...
HTTP 401...
OAuthException...
```

Instead:

```text
Zerodha connection expired.

Reconnect your account to refresh holdings.
```

Technical details can exist behind an expandable developer/debug section if required.

---

# 18. Live Market Data Architecture

Create:

```python
class MarketDataProvider:
    async def subscribe(self, instruments):
        ...

    async def unsubscribe(self, instruments):
        ...

    async def get_ltp(self, instruments):
        ...
```

Initial implementation:

```text
AngelOneMarketDataProvider
```

The portfolio engine should not care where the price comes from.

Flow:

```text
Broker holdings
       ↓
Normalized security IDs
       ↓
Instrument resolver
       ↓
MarketDataProvider
       ↓
Live LTP
       ↓
Valuation engine
       ↓
WebSocket
       ↓
Frontend
```

Only subscribe to instruments actually held.

Do not unnecessarily subscribe to thousands of securities.

---

# 19. Realtime UI Updates

When LTP changes:

```text
New LTP
  ↓
Recalculate security value
  ↓
Recalculate security P&L
  ↓
Recalculate portfolio value
  ↓
Recalculate total P&L
  ↓
Push update through WebSocket
  ↓
Update UI
```

The UI should update smoothly without full-page refresh.

Avoid excessive animations.

---

# 20. Refresh & Sync

Provide:

```text
Refresh
```

with status:

```text
Syncing...
```

After completion:

```text
Updated just now
```

Recommended behavior:

- Initial sync when app opens.
- Background refresh based on sensible intervals.
- Manual refresh.
- Reconnect market-data WebSocket automatically.
- Backoff on repeated failures.

Do not hammer broker APIs.

Respect broker rate limits.

---

# 21. Partial Failure Handling

This is critical.

Example:

```text
Portfolio

✓ Zerodha Personal
✓ Zerodha Family
⚠ Zerodha Long Term
✓ Angel One
✓ Upstox
```

If one broker fails:

- Keep displaying the other data.
- Mark affected holdings as stale.
- Do not wipe the entire portfolio.
- Explain what is unavailable.

Example:

```text
Some data may be stale.

Zerodha — Long Term
Last successful sync: 14 min ago
```

---

# 22. Loading States

Avoid blank screens.

Use lightweight skeletons for:

- Portfolio value
- P&L
- Chart
- Holdings table

Example:

```text
Portfolio Value
████████████
```

Do not use giant animated placeholders.

---

# 23. Empty States

If there are no accounts:

```text
Your portfolio starts here.

Connect your first brokerage account to see your investments in one place.

[ + Connect account ]
```

If no holdings:

```text
No holdings found.

Your account is connected, but there are currently no holdings to display.
```

---

# 24. Search & Filters

Holdings page should support:

Search:

```text
Search stocks...
```

Filters:

- All
- Profitable
- Loss-making
- Broker
- Sector
- Account
- Equity/other asset type if supported

Sorting:

- Current value
- P&L
- P&L %
- Day P&L
- Quantity
- Alphabetical

Keep filters compact.

Avoid dozens of pills.

---

# 25. Analytics

Useful analytics:

## Allocation

- By security
- By broker
- By account
- By sector

## Concentration

Show:

```text
Top 5 holdings
Top 10 holdings
Largest position
```

## Performance

Show:

- Best performers
- Worst performers
- Today's movers

Do not overwhelm the main dashboard.

Advanced analytics can live on a separate page.

---

# 26. Visual Design Direction

## Overall Theme

Use:

**Warm Graphite + Off-White + Deep Teal**

The interface should feel:

- Premium
- Calm
- Trustworthy
- Sophisticated
- Financial
- Human-designed
- Minimal
- Data-focused

Inspiration can be thought of as:

- Bloomberg seriousness
- Modern wealth-management software
- Linear-level restraint

Do NOT copy any specific product.

---

# 27. Color Palette

## Base

```text
Page background:  #F6F5F2
Surface:          #FFFFFF
Surface subtle:   #FBFAF8

Primary text:     #181A1B
Secondary text:   #686C6E
Muted text:       #9A9D9F

Border:           #E5E3DF
```

## Brand Accent

```text
Deep teal:        #0F766E
Dark teal:        #0B5F59
Soft teal:        #E6F4F2
```

## Financial Semantics

Positive:

```text
Positive:         #16805D
Positive soft:    #E8F5EF
```

Negative:

```text
Negative:         #C94B50
Negative soft:    #FBEAEC
```

Warning:

```text
Warning:          #B7791F
```

Important rule:

**Teal is the brand accent. Green/red are reserved for financial meaning.**

---

# 28. Color Usage Ratio

Aim for approximately:

```text
85–90% neutrals
5–8% teal
2–5% semantic colors
```

The dashboard should NOT look colorful.

Green/red should appear only where financially meaningful.

Do not use:

- Purple
- Blue gradients
- Neon
- Crypto-style colors
- Rainbow charts
- Gradient text

---

# 29. Dark Mode — Future

If dark mode is implemented later:

```text
Background:       #111413
Surface:          #181C1B
Elevated:         #1E2321

Primary text:     #F2F3F1
Secondary text:   #9DA4A1
Border:           #2B302E

Teal:             #2AA198
Positive:         #38A879
Negative:         #E06A70
```

Dark mode should preserve the same semantic hierarchy.

---

# 30. Typography

Use:

**Inter**

Financial numbers should use tabular numerals.

```css
font-variant-numeric: tabular-nums;
```

Recommended hierarchy:

```text
Page title       24–28px
Section heading  16–18px
Body             14px
Secondary        12–13px
Large metric     28–40px
Table values     13–14px
```

Do not use giant hero headings.

This is an investment dashboard, not a marketing website.

---

# 31. Layout

Use generous whitespace.

Suggested desktop structure:

```text
┌────────────────────────────────────────────────────┐
│ Header                                             │
├────────────────────────────────────────────────────┤
│ Portfolio summary                                  │
│                                                    │
│ ₹42.84L          +₹6.24L       +17.08%            │
├──────────────────────────────┬─────────────────────┤
│ Performance chart             │ Allocation          │
│                               │                     │
│                               │                     │
├──────────────────────────────┴─────────────────────┤
│ Holdings                                            │
│                                                     │
│ Security Qty Avg LTP Invested Value P&L             │
│                                                     │
└─────────────────────────────────────────────────────┘
```

Use responsive layouts for smaller screens.

---

# 32. Cards

Cards should be used only when they improve hierarchy.

Avoid:

- Every section being a card
- Huge rounded rectangles
- Excessive shadows
- Floating glass panels
- Decorative containers

Prefer:

- Flat surfaces
- Subtle borders
- Strong spacing
- Occasional elevated surface where useful

Border radius should be restrained.

Avoid overly rounded "toy-like" UI.

---

# 33. Explicitly Avoid AI-Generated Dashboard Aesthetics

Do NOT use:

- Purple gradients
- Blue/purple SaaS gradients
- Glassmorphism
- Floating glowing cards
- Decorative blobs
- Gradient text
- Neon accents
- Huge rounded cards
- Excessive shadows
- Random illustrations
- Random emojis
- Excessive badges/pills
- Excessive animation
- Crypto-trading aesthetic
- Generic AI startup dashboard aesthetic

The final product should look like a designer intentionally created a financial application.

---

# 34. Human Design Details

Add small details that make the interface feel intentional:

- Strong alignment of numbers.
- Consistent spacing.
- Subtle separators.
- Clear hierarchy between portfolio-level and security-level information.
- Compact controls.
- Predictable interactions.
- Consistent icon sizing.
- Sensible hover states.
- Meaningful empty states.
- Clear connection status.
- Last-updated timestamps.
- Avoid unnecessary UI chrome.

Slight asymmetry is acceptable when it improves visual hierarchy.

---

# 35. Icons

Use Lucide icons.

Do not use icons merely for decoration.

Examples:

- RefreshCw
- Search
- Settings
- ChevronRight
- Link
- AlertCircle
- CheckCircle
- TrendingUp
- TrendingDown
- Wallet
- Building2

Keep icon stroke weights and sizes consistent.

---

# 36. Micro-Interactions

Keep animations subtle.

Good:

- Row hover
- Drawer slide
- Small number transition
- Refresh spinner
- Connection state transition
- Skeleton loading

Avoid:

- Bouncy cards
- Constant motion
- Large transitions
- Animated gradients
- Excessive chart animation

Financial dashboards should feel stable.

---

# 37. Mobile Design

Responsive breakpoints should be thoughtfully designed.

On mobile:

- Summary metrics stack.
- Holdings table becomes a compact list/card representation.
- Filters become a bottom sheet or compact control.
- Detail drawer becomes a full-screen detail view.
- Broker/account allocation becomes stacked.
- Avoid horizontal scrolling whenever practical.

Do not simply shrink the desktop UI.

---

# 38. Backend Database Model

Suggested entities:

```text
Broker
Account
Security
BrokerInstrument
Holding
Position
PriceSnapshot
SyncRun
```

## Account

```text
id
broker
nickname
masked_account_id
access_token_encrypted
refresh_token_encrypted
status
last_sync_at
created_at
updated_at
```

## Security

```text
id
isin
symbol
company_name
exchange
sector
```

## Holding

```text
id
account_id
security_id
quantity
average_cost
invested_value
as_of
```

## PriceSnapshot

```text
security_id
price
timestamp
source
```

---

# 39. Local-First Architecture

The initial version should be designed to run entirely on the user's own computer.

Example:

```text
Your Mac / PC
├── FastAPI backend
├── React frontend
├── SQLite database
└── Broker/API connections
```

No cloud infrastructure is required for the local version.

This provides:

- Low operating cost
- Better privacy
- Simple deployment
- Local database
- No public server required

Important caveat:

**Free to run does not mean free to develop.**

Broker API pricing, entitlements, limits, and terms can change.

---

# 40. Security Rules

Never:

- Store broker passwords.
- Put broker secrets in frontend code.
- Commit `.env` files.
- Log authentication tokens.
- Send tokens to browser local storage unnecessarily.
- Expose raw broker API credentials through REST endpoints.

Prefer:

```text
Browser
   ↓
Backend
   ↓
Broker
```

not:

```text
Browser
   ↓
Broker with secret credentials
```

---

# 41. Environment Variables

Example:

```text
KITE_API_KEY=
KITE_API_SECRET=

ANGEL_API_KEY=
ANGEL_CLIENT_ID=

UPSTOX_CLIENT_ID=
UPSTOX_CLIENT_SECRET=

DATABASE_URL=
ENCRYPTION_KEY=
```

Do not commit real values.

Create:

```text
.env.example
```

instead.

---

# 42. Error Handling

Backend should normalize errors.

Example:

```python
BrokerConnectionError
AuthenticationExpiredError
RateLimitError
MarketDataUnavailableError
InstrumentResolutionError
```

Frontend should receive structured errors:

```json
{
  "code": "AUTH_EXPIRED",
  "message": "Your Zerodha connection needs to be renewed."
}
```

Never expose stack traces to normal users.

---

# 43. API Design

Suggested endpoints:

```text
GET  /api/dashboard
GET  /api/holdings
GET  /api/holdings/{security_id}
GET  /api/accounts
POST /api/accounts/connect
POST /api/accounts/{id}/sync
POST /api/accounts/{id}/reconnect
PATCH /api/accounts/{id}
DELETE /api/accounts/{id}

GET  /api/brokers
GET  /api/portfolio/allocation
GET  /api/portfolio/performance

WS   /ws/portfolio
```

Keep API responses normalized and frontend-friendly.

---

# 44. Frontend Data Model

Example:

```typescript
type PortfolioSummary = {
  investedValue: number;
  currentValue: number;
  pnl: number;
  pnlPercent: number;
  dayPnl: number;
  dayPnlPercent: number;
  updatedAt: string;
};
```

```typescript
type Holding = {
  securityId: string;
  symbol: string;
  companyName: string;
  isin?: string;
  quantity: number;
  averageCost: number;
  ltp: number;
  investedValue: number;
  currentValue: number;
  pnl: number;
  pnlPercent: number;
  dayPnl: number;
};
```

---

# 45. Product Language

Use concise, human language.

Good:

```text
Needs reconnect
Updated 2 min ago
Portfolio value
Today's P&L
Overall P&L
Connected
Syncing
```

Avoid:

```text
Your financial intelligence center
Supercharge your wealth
AI-powered investment command center
```

This is a utility for managing investments, not a marketing page.

---

# 46. Dashboard Information Hierarchy

Priority order:

1. Current portfolio value
2. Overall P&L
3. Today's P&L
4. Performance
5. Holdings
6. Allocation
7. Account breakdown
8. Secondary analytics

The UI should communicate this hierarchy immediately.

---

# 47. Performance & Responsiveness

The dashboard should feel fast.

Requirements:

- Cache normalized portfolio data.
- Do not refetch everything when only LTP changes.
- Use WebSocket updates for live prices.
- Batch market-data subscriptions.
- Avoid unnecessary React rerenders.
- Virtualize holdings table if it becomes large.
- Keep charts lightweight.

---

# 48. Testing Strategy

## Unit Tests

Test:

- Weighted average cost
- Portfolio consolidation
- P&L
- P&L %
- Day P&L
- Duplicate security resolution
- Quantity aggregation
- Missing price handling

Example:

```text
Account A
10 shares @ ₹100

Account B
20 shares @ ₹150

Total quantity = 30
Total cost = ₹4,000
Weighted average = ₹133.33
```

## Integration Tests

Test:

- Broker adapter response normalization
- Authentication
- Sync
- Market-data updates
- WebSocket updates

## Failure Tests

Test:

- One broker unavailable
- Token expired
- Market data unavailable
- Rate limit
- Unknown instrument
- Partial holdings response

---

# 49. Mock Data First

Before implementing real broker integrations:

Build the complete frontend using realistic mock data.

Create mock data for:

- 5 accounts
- 20–30 securities
- Profitable holdings
- Loss-making holdings
- Large and small positions
- Different brokers
- Different account allocations
- Missing/stale data
- Connection errors

Use realistic Indian securities and INR values.

The UI should be fully polished before connecting APIs.

---

# 50. Development Phases

## Phase 1 — Product Shell

Build:

- App shell
- Navigation
- Dashboard
- Holdings page
- Accounts page
- Settings page
- Responsive layout

Use mock data.

## Phase 2 — Visual Polish

Refine:

- Typography
- Spacing
- Colors
- Tables
- Charts
- Empty states
- Loading states
- Error states
- Responsive behavior

Do not start broker integrations until the UI looks production-ready.

## Phase 3 — Data Layer

Implement:

- Database
- Normalized models
- Consolidation engine
- Financial calculations

## Phase 4 — Kite

Implement:

- Authentication
- Holdings
- Positions if needed
- Account sync
- Reconnect

Test independently for all three accounts.

## Phase 5 — Angel One

Implement:

- Authentication
- Holdings
- Market-data WebSocket
- LTP updates

## Phase 6 — Upstox

Implement:

- Authentication
- Holdings
- Positions if needed
- Sync

## Phase 7 — Realtime

Implement:

- Market-data subscriptions
- Backend WebSocket
- Live portfolio valuation
- Automatic reconnect

## Phase 8 — Reliability

Implement:

- Partial failures
- Retry/backoff
- Stale data
- Logging
- Error reporting
- Token lifecycle handling

---

# 51. Acceptance Criteria

The application is successful when:

### Portfolio

- All five broker accounts can be represented.
- Holdings are consolidated correctly.
- Same stock across brokers appears as one consolidated security.
- Quantities are summed correctly.
- Weighted average cost is mathematically correct.
- Current value uses live/available market price.
- P&L is correct.

### Accounts

- Multiple Kite accounts can be independently connected.
- Each account has a custom nickname.
- Account status is visible.
- Reconnect flow is clear.

### Realtime

- Market price changes update portfolio value.
- P&L updates without page refresh.
- Market-data connection reconnects after temporary failure.

### Reliability

- One broker failure does not destroy the rest of the dashboard.
- Stale data is clearly indicated.
- Errors are human-readable.

### UX

- Dashboard looks premium and intentionally designed.
- No purple.
- No generic SaaS gradient.
- No excessive cards.
- No excessive animations.
- Numbers align correctly.
- Green/red semantics are consistent.
- Teal is used as brand accent rather than financial meaning.

### Security

- No broker passwords stored.
- Secrets remain backend-only.
- Tokens are protected.
- `.env` is not committed.

---

# 52. Important Design Constraints

These constraints are non-negotiable:

**DO:**

- Use warm neutrals.
- Use deep teal as the primary brand accent.
- Use green for positive financial values.
- Use red for negative financial values.
- Use tabular numbers.
- Use subtle borders.
- Use whitespace.
- Use restrained cards.
- Make tables highly readable.
- Make financial calculations transparent.
- Keep broker integrations abstracted.
- Build frontend with mock data first.

**DO NOT:**

- Use purple.
- Use blue/purple gradients.
- Use neon colors.
- Use glassmorphism.
- Use giant hero sections.
- Use excessive rounded cards.
- Use excessive shadows.
- Use decorative blobs.
- Use gradient text.
- Use crypto-style UI.
- Use random illustrations.
- Use emojis as UI decoration.
- Make every section a card.
- Put broker-specific API logic into React.
- Calculate financial values independently in the frontend.

---

# 53. Suggested Navigation

```text
Portfolio
├── Dashboard
├── Holdings
├── Performance
├── Accounts
└── Settings
```

Potential future sections:

```text
Analytics
Transactions
Tax
Watchlist
Dividends
```

Do not implement future sections unless they are needed.

Keep v1 focused.

---

# 54. Suggested Dashboard

Final dashboard structure:

```text
┌─────────────────────────────────────────────────────────┐
│ Portfolio                         Updated 30 sec ago    │
│                                                         │
│ ₹42,84,320                                             │
│ +₹6,24,850   +17.08%                                  │
│                                                         │
│ Today's P&L: +₹18,420 (+0.43%)                        │
├─────────────────────────────────────────────────────────┤
│                                                         │
│ Portfolio Performance                                  │
│                                                         │
│             ╭──────────────╮                            │
│        ╭────╯              ╰──────╮                     │
│   ─────╯                            ╰────               │
│                                                         │
│  1D   1W   1M   3M   6M   1Y   All                    │
├──────────────────────────────┬──────────────────────────┤
│ Holdings                     │ Allocation               │
│                              │                          │
│ RELIANCE    ₹3.56L  +14.8%  │ Zerodha       58%       │
│ TCS         ₹2.94L  +11.2%  │ Angel One     20%       │
│ HDFCBANK    ₹2.51L   -2.4%  │ Upstox        22%       │
│ INFY        ₹1.87L   +8.1%  │                          │
├──────────────────────────────┴──────────────────────────┤
│ Holdings                                                │
│                                                         │
│ Security  Qty  Avg  LTP  Invested  Value  P&L          │
│                                                         │
└─────────────────────────────────────────────────────────┘
```

---

# 55. Final Copilot Instruction

You are building a **production-quality personal investment portfolio dashboard**, not a demo.

Prioritize:

1. Correct financial calculations.
2. Reliable broker abstraction.
3. Clear account-level transparency.
4. Secure authentication.
5. Live valuation.
6. Excellent table UX.
7. Minimal, premium visual design.
8. Robust partial-failure handling.
9. Responsive performance.
10. Maintainable code.

Start with the frontend and realistic mock data.

Before implementing broker APIs, make the UI feel like a polished financial product.

The final visual direction is:

> **Warm Graphite + Off-White + Deep Teal — premium, calm, trustworthy, minimal, data-focused.**

**Absolutely no purple.**

Avoid the visual patterns commonly associated with AI-generated SaaS dashboards. The result should feel like a thoughtful human-designed wealth-management product.
