# Plan: InvestSimulator mobile app (React Native)

Goal: a mobile app with the same features and tabs as the web frontend (`frontend/`): profile selection and creation, Dashboard, Markets/watchlist, asset page with buy/sell, Taxes with settlement, and profile settings. It talks to the **same FastAPI backend**, so there are no new business rules on the client. Two additions to the web feature set: **stop-loss / take-profit orders** (the API already supports them) and an **offline cache**.

Status (23 Dec 2026): **the app is built and running from a standalone Android APK.** Phases 0–7 are done and were checked on a phone (`mobile/TEST_PLAN.md`), except the Taxes screens with tax actually due. Decisions taken on 21 Dec 2026 (see "Decisions").

Still open:
- App icon and splash screen (still the Expo template images), then a new build.
- On the phone: settle a real amount once a profile owes taxes.
- iPhone through Expo Go: not tried.

Changes made while building:
- The chart is drawn with `react-native-svg` (`src/components/PriceChart.tsx`); `react-native-gifted-charts` is not used.
- The Dashboard tab is `(tabs)/dashboard.tsx`, not `(tabs)/index.tsx`, which had the same URL (`/`) as the profile picker and caused a redirect loop.
- One `src/api/endpoints.ts` instead of one API file per resource.
- The chart drag uses `react-native-gesture-handler`: a sideways movement belongs to the chart, a vertical swipe scrolls the page.
- A root `.easignore` limits the EAS upload to `mobile/`. Building from the G: drive also needs `git config --global --add safe.directory G:/InvestSimulator/.git`.
- App ID `com.investsimulator.app` is now fixed. `EXPO_PUBLIC_API_URL` and `EXPO_PUBLIC_API_KEY` live in the EAS `preview` environment.
- Backend: trigger prices and trade unit prices keep 6 decimals under $1, and the buy/sell messages report the amount actually debited or credited. The web frontend shows 4 to 6 decimals under $1 too.

To build a new APK, from `mobile/`: `npx eas-cli build --platform android --profile preview`.

---

## Decisions

| Topic | Decision | Why |
|---|---|---|
| Framework | **Expo** (managed workflow) + **Expo Router** + **TypeScript** | Expo is the officially recommended way to start React Native. Development works from Windows, and the same code runs on Android and iOS. TypeScript catches the many nullable fields of the tax API (`outstanding_usd`, `net_worth_usd`, `rate`…) at compile time. |
| Platforms | **Android and iOS, both free** (see §10): Android as a standalone APK; iPhone through **Expo Go** | A standalone iOS install needs a paid Apple account ($99/yr) or a Mac. Expo Go is free and enough while the backend is LAN-only. |
| Backend access | **Local network only**: the phone calls `http://<PC LAN IP>:8000` | User decision. HTTPS and a public deployment come later (§13). |
| Language | **English everywhere** | User decision. The French screens (Dashboard, Markets, trading) are translated. The Taxes screens are already in English. Glossary in §7. |
| Scope | Web parity + **stop-loss / take-profit** + **offline cache** | User decision. No push notifications. |
| Repo layout | New folder `mobile/` next to `frontend/`, same git repo | One repo, one history. The API and both clients change together. |
| Sharing code with the web | **No shared package for now**: port the logic to TypeScript in `mobile/` | The web is plain JS + CRA. A shared workspace would mean reworking the web build for a small gain (about 5 pure functions). Revisit if the web moves to TS. |
| UI theme | Dark only, same colours and fonts as the web (`frontend/src/index.css`) | Same look as the web, and no light theme to maintain. |

---

## 0. What the web frontend does today

### Routes and screens
| Web route | File | Content |
|---|---|---|
| `/` | `pages/Home.jsx` | Profile `<select>` + "Accéder au Dashboard" + link to create a profile |
| `/create-profile` | `pages/CreateProfile.jsx` | Name + "Apply Belgian taxes" checkbox (default on; if unchecked → `PUT /tax {tax_regime:null}` after creation) |
| `/dashboard` (layout) | `pages/Dashboard.jsx` | Header (name, total value, cash, "Changer de compte"), collapsible sidebar, profile-info modal (ID, name, **Belgian taxes switch**), rename modal |
| `/dashboard` (index) | `components/DashboardContent.jsx` + `PortfolioHeader.jsx` | 4 cards (Total, Positions, Cash, Taxes), open positions table, top markets table |
| sidebar | `components/Sidebar.jsx` | Search, buttons Dashboard / Taxes, Top markets (BTC, NVDA, AAPL, QQQ, SPY), Watchlist (+/− modals), all other assets |
| `/dashboard/asset/:symbol` | `pages/AssetPage.jsx` + `PriceChart.jsx` | Header (name, type, sector, price, % vs yesterday), chart with 8 periods, Buy/Sell modals (Max button, validation), position card (qty, value, avg cost, unrealized and realized P&L) |
| `/dashboard/taxes` | `pages/TaxesPage.jsx` + `SettleTaxesModal.jsx` | Summary cards, breakdown by tax/year/asset, current-year detail, filtered + paginated ledger, disposals, settlement history, settle/receive modal (idempotent `request_id`, 409 handling) |

### API calls used by the web (all already exist)
- Profiles: `GET /api/profiles/`, `GET /api/profiles/{id}`, `GET /api/profiles/{id}/history`, `POST /api/profiles?name=`, `PUT /api/profiles/{id}/edit?new_name=`
- Assets and prices: `GET /api/assets`, `GET /api/assets/{symbol}`, `GET /api/allprices`, `GET /api/performances`, `GET /api/prices/history/{symbol}/1d`, `GET /api/prices/chart/{symbol}/{period}`
- Trading: `POST /api/buy` and `POST /api/sell` (**multipart form**: `user_id, symbol, amount_fiat|asset_amount, comment="MANUAL"`)
- Favorites: `GET/POST/DELETE /api/favorites/{id}[/{symbol}]`
- Taxes: `GET /taxes?year=`, `GET /taxes/events?year&type&asset&limit&offset`, `GET /taxes/disposals?year=`, `POST /taxes/settle`, `PUT /tax`
- Auth: header `X-API-Key` on every request (`verify_key` in `api/main.py`)

### Endpoints the web doesn't use but the mobile app will
- `GET /api/profiles/{id}/orders` → `[{id, symbol, type, target_perc, trigger_price, quantity}]`
- `POST /api/profiles/{id}/orders?symbol&order_type&percentage&quantity` (query params)
- `DELETE /api/profiles/{id}/orders/{order_id}`

Order rules (`api/services/orders.py`), which the UI must reflect:
- `order_type` ∈ `STOP_LOSS` / `TAKE_PROFIT`; `0 < |percentage| < 100`; `quantity ≤ held`.
- Trigger = **current price** × (1 − p) for SL, × (1 + p) for TP, fixed when the order is created.
- **Upsert:** one order per (profile, asset, type). Creating a second SL on the same asset **replaces** the first.
- Orders are deleted when the position is fully sold (`delete_orders_for_position`). Triggered orders sell through `sell_asset` with `comment = order_type`.

### Refresh rhythm (kept on mobile)
`/allprices` every 30 s · `/performances` every 60 s (the backend recalculates every 90 s) · `/assets/{symbol}` every 30 s on the asset page · profile reloaded after each trade, settlement or tax toggle.

---

## 1. Tech stack

| Need | Library | Notes |
|---|---|---|
| App runtime | `expo` (latest SDK at `create-expo-app` time) | Use only libraries **bundled in Expo Go**, or the free iPhone path (§10) breaks |
| Navigation | `expo-router` (file-based, on top of React Navigation) | Tabs + stack + modal routes |
| Server state | `@tanstack/react-query` v5 | Replaces the hand-written `useEffect` + `setInterval` + `useState` trios of the web |
| Offline cache | `@tanstack/react-query-persist-client` + `@tanstack/query-async-storage-persister` + `@react-native-async-storage/async-storage` | §6 |
| Online/foreground detection | `@react-native-community/netinfo` + RN `AppState` | Wired into React Query's `onlineManager` / `focusManager` (§5.3) |
| Charts | `react-native-gifted-charts` (+ `react-native-svg`, `expo-linear-gradient`) | Line/area chart with a press-and-drag pointer (replaces the Recharts tooltip). Fallback: `victory-native` (Skia) if performance is poor on 5 Y data |
| Icons | `lucide-react-native` (+ `react-native-svg`) | Same icon names as the web (`Wallet`, `Receipt`, `Star`…) |
| Fonts | `@expo-google-fonts/inter`, `@expo-google-fonts/jetbrains-mono`, `expo-font` | Same fonts as `index.css` |
| UUID | `expo-crypto` (`Crypto.randomUUID()`) | `crypto.randomUUID` **doesn't exist in Hermes**; it's needed for the settle `request_id` |
| Feedback | `expo-haptics`, and a small in-house toast | Replaces the web's `alert()` |
| Safe areas | `react-native-safe-area-context` (comes with Expo Router) | |
| Tests | `jest-expo`, `@testing-library/react-native` | §11 |
| Lint/format | ESLint (`eslint-config-expo`) + Prettier | |

Deliberately **not** used: Redux/Zustand (React Query + one small context is enough), UI kits like NativeBase or Paper (the web has its own look to reproduce), and any library that needs a custom dev client (it would break Expo Go).

---

## 2. Folder layout

```
mobile/
  app.json                 # name, slug, icon, splash; cleartext plugin added in phase 8 (§9)
  .env.example             # EXPO_PUBLIC_API_URL=http://192.168.1.50:8000, EXPO_PUBLIC_API_KEY=
  src/app/                 # Expo Router: one file = one screen (paths "app/..." below are under src/)
    _layout.tsx            # providers: QueryClient (persisted), ProfileProvider, fonts, theme, toast
    index.tsx              # profile picker (web "/")
    create-profile.tsx     # web "/create-profile"
    server.tsx             # API URL + connection test (LAN IP changes, §9)
    (tabs)/
      _layout.tsx          # bottom tabs + shared header (name, total, cash)
      dashboard.tsx        # Dashboard
      markets.tsx          # Sidebar content: search, top, watchlist, all assets
      taxes.tsx            # Taxes
      profile.tsx          # profile info, tax switch, rename, switch profile
    asset/[symbol].tsx     # asset page (pushed above the tabs)
    trade/[symbol].tsx     # modal: buy or sell (?side=buy|sell)
    order/[symbol].tsx     # modal: create/update SL or TP (?type=STOP_LOSS|TAKE_PROFIT)
    settle.tsx             # modal: settle / receive tax credit
    rename-profile.tsx     # modal
  src/
    api/                   # client.ts, profiles.ts, assets.ts, favorites.ts, taxes.ts, orders.ts, types.ts
    queries/               # keys.ts + one hook per resource (useProfile, useAllPrices, useTaxes…)
    domain/                # pure, unit-tested: pnl.ts, amounts.ts, settle.ts, format.ts, orders.ts
    state/ProfileContext.tsx
    theme/                 # tokens.ts (colours, spacing, radii, typography)
    components/            # Card, StatTile, AssetRow, Money, PctBadge, Button, Segmented, ChipSelect,
                           # EmptyState, ErrorState, OfflineBanner, Toast, PriceChart, Bar
  __tests__/
```

---

## 3. Navigation map (web → mobile)

The web's **sidebar** becomes a **bottom tab bar**, the standard pattern on phones. The four tabs cover everything the web sidebar and header can reach:

| Tab | Icon | Replaces on the web |
|---|---|---|
| **Dashboard** | `LayoutDashboard` | "Dashboard Principal" + `DashboardContent` |
| **Markets** | `TrendingUp` | The sidebar: search, Top markets, Watchlist, All assets |
| **Taxes** | `Receipt` | "Taxes" button / `TaxesPage` |
| **Profile** | `User` | The header profile name → profile-info modal, rename modal, "Changer de compte" |

Other screens:
- `asset/[symbol]` is **pushed on the stack above the tabs** (the tab bar hides). It can be opened from Dashboard rows, Markets rows and Taxes asset rows. The back button returns to the tab you came from.
- Buy/Sell, Order, Settle and Rename are **modal routes** (`presentation: "modal"`). They behave like the web modals, with native swipe-to-dismiss on iOS and the back button on Android.
- The root `index.tsx` (profile picker) redirects to `(tabs)` when a profile ID is already stored, like the web's `localStorage` restore in `App.js`. "Switch profile" clears it and `router.replace("/")`.
- The shared header (tabs `_layout`) shows profile name · total value · cash, plus a "Belgian taxes" badge when `tax_regime === "BE"`, like the web header.

---

## 4. Screens

Every data screen has: a **skeleton** on first load, **pull-to-refresh**, an **error state with Retry**, an **empty state**, and the "last updated" stamp from the offline cache (§6). Lists use `FlatList`/`SectionList`, never `.map` inside a `ScrollView`, because there are ~50 assets and an unbounded ledger.

### 4.1 Profile picker (`app/index.tsx`)
- `GET /api/profiles` (no trailing slash, unlike the web, which gets redirected), shown as a list of tappable cards ("👤 Name · ID 3") instead of a `<select>`. A tap selects the profile, stores the ID and opens `(tabs)`.
- Buttons: "Create a new profile", and a small "Server settings" link (§9).
- Empty state: "No profile yet", with the create button.
- A failed connection shows the API URL in use and a "Server settings" button, the most likely fix on a LAN.

### 4.2 Create profile (`app/create-profile.tsx`)
- Name field (1–50 characters, same limit as the API) + `Switch` "Apply Belgian taxes (TOB, capital gains)" (default on).
- Same two-step logic as the web: `POST /api/profiles?name=`, then `PUT /tax {tax_regime:null}` only if the switch is off. If the second call fails, show "Profile created, but taxes could not be turned off: …".
- On success: toast, then back to the picker with the new profile pre-selected. Improvement over the web, which only shows an `alert`.

### 4.3 Dashboard tab (`(tabs)/index.tsx`)
- **Stat tiles (2×2 grid)**, ported from `PortfolioHeader`: Total value · Positions (total − cash) · Cash ("USD ready to trade") · Taxes (outstanding € and "after taxes: $net_worth_usd", or "Taxes off" dimmed). Tapping the Taxes tile switches to the Taxes tab.
- Performance vs the $2,000 start (`profile.performance`).
- **Open positions**: cards instead of the 5-column grid. Each card: symbol badge, name, qty (4 decimals), unit price, value, daily % with an arrow. Same filter as the web: not USD, not `type=currency`, qty > 1e-8. A tap opens the asset page.
- **Protection orders** (new): active SL/TP orders from `GET /orders` (icon 🛑/🎯, symbol, trigger price, % and qty). Swipe or long-press → Cancel, with a confirmation dialog. Hidden when empty.
- **Top markets**: BTC, NVDA, AAPL, QQQ, SPY with price + daily %.
- Data: `useProfile`, `useAllPrices` (30 s), `usePerformances` (60 s), `useAssets`, `useOrders`.

### 4.4 Markets tab (`(tabs)/markets.tsx`)
- Search field at the top. Filtering stays client-side on `symbol`/`name`, as on the web, with no extra request.
- Sections (`SectionList`): **Top markets** · **Watchlist** · **All assets** (excluding top and favorites, as on the web). During a search: one "Results" section.
- Rows: symbol, name, price (`/allprices`) and daily % (`/performances`, which the web sidebar doesn't show; cheap to add since it's already cached).
- **Favorites**: replace the web's +/− modals with a **star toggle on each row** and on the asset page header. Optimistic update: the star fills immediately and rolls back with a toast on error.
- Asset filter: `type ∈ {stock, etf, crypto}`, as in `Dashboard.jsx`.

### 4.5 Asset page (`asset/[symbol].tsx`)
- **Header**: name, symbol, "Type: ETF | Sector: …", current price, change vs yesterday ($ and %, green/red), and a star.
- **Chart**: period segmented control **1H · 12H · 1D · 1W · 1M · 6M · 1Y · 5Y** (values `1h,12h,1d,1w,1m,6m,1y,5y`, unchanged). Line colour green/red from the daily change. Press-and-drag pointer shows price + date/time. X labels: time for 1H/1D, otherwise day + month, as in `PriceChart.jsx`. **Downsample** to ≤ 300 points before rendering. The 5Y data is large, and SVG charts get slow above a few hundred points.
- **Your position** card: qty (6 decimals), value, **avg cost**, unrealized P&L, realized P&L. The `calculatePnL` function from `AssetPage.jsx` moves unchanged to `src/domain/pnl.ts`, with unit tests.
- **Protection** card (new): this asset's SL and TP from `useOrders` (filtered by symbol), with "Set stop-loss" / "Set take-profit" buttons, or "Edit" / "Cancel" if the order exists. Shown only if the user holds the asset.
- **Sticky bottom bar**: **Buy** (green) · **Sell** (red). Sell is disabled when qty = 0.
- Refresh: `GET /api/assets/{symbol}` every 30 s while the screen is focused.

### 4.6 Buy / Sell modal (`trade/[symbol].tsx?side=`)
- Buy: amount in USD; Sell: quantity of the asset. `TextInput` with `keyboardType="decimal-pad"`.
- **Decimal comma:** a Belgian/French keypad types `,`. `parseAmount()` in `src/domain/amounts.ts` turns `,` into `.` and rejects anything else. The web got this for free from `type="number"`; `parseFloat("12,5")` returns `12`.
- **Max** = cash (buy) or held qty (sell), **truncated to 8 decimals** (same `Math.floor(x·1e8)/1e8` as the web, so a rounding up can never exceed the balance).
- Live validation with the web messages translated: "> 0", "Insufficient funds: you have $X available". Preview line: "≈ 0.00123 BTC at $X" for buy, "≈ $X" for sell (from the current price; the server price is authoritative).
- Submit → `POST /api/buy|sell` (multipart, §5.1). Button disabled while pending, so a double tap can't buy twice.
- On success: haptic + toast "Bought 0.00123 BTC for $100.00" / "Sold … for $…" (from `response.amount`, `response.total_price`). Close the modal and **invalidate** profile, history, taxes and orders (§5.2). On error: API message inline, modal stays open.

### 4.7 Order modal (`order/[symbol].tsx?type=`), new
- Segmented **Stop-loss / Take-profit**, **percentage** (0–100 exclusive), **quantity** (default = held, Max button).
- Live preview: "Triggers at $X (current price $Y −10%)". Same formula as `set_protection`, in `src/domain/orders.ts`.
- If an order of this type already exists: title "Update stop-loss", and a note "Replaces the current order (trigger $X)". This matches the API's upsert.
- Submit → `POST /orders?...`, then toast with the server message, and invalidate `orders`.

### 4.8 Taxes tab (`(tabs)/taxes.tsx`)
The web page is six stacked wide tables, which don't fit a phone. Split it with a **segmented control at the top: Overview · Ledger · Disposals · Settlements**.

- **Overview**
  - "Taxes are turned off for this profile" banner, with a button to the Profile tab, if `!tax_regime && outstanding === 0`.
  - Tiles: Outstanding / Credit (orange or green), Booked this year, Settled (all time), Exemption remaining. **Settle / Receive credit** button when outstanding ≠ 0.
  - Breakdown cards **By tax**, **By year** (booked/settled/outstanding), **Top assets** (10). Reuse the web's proportional `Bar` (a `View` with a `%` width, no chart library needed).
  - **Current year** detail: net gains, exemption used/total/remaining, complementary pile, CGT due/booked, TOB owed.
- **Ledger**
  - Filters: year and type as **chip selectors**; asset as a text field, **debounced 300 ms**. The web refetches on every keystroke.
  - `useInfiniteQuery` on `limit=25&offset=n`: infinite scroll replaces the Previous/Next buttons, with "N entries" at the top.
  - Row = card: date (local day, same `day()` helper as the web), type (SETTLEMENT in bold green), symbol, base $, rate %, € and $.
- **Disposals**: cards with date, asset, qty, proceeds, cost, gain (green/red), taxed yes/no. Uses the same year filter.
- **Settlements**: date, tax year, €, $, rate, source.

### 4.9 Settle modal (`settle.tsx`)
A direct port of `SettleTaxesModal.jsx`:
- `request_id` created **once when the modal opens** (`useRef` + `Crypto.randomUUID()`), so a retry never pays twice.
- Rows: Amount (€ → $), Rate (1 € = $x.xxxx), Cash ($ → $ after). Optional partial amount in €, with comma accepted.
- `disabledReason` logic moved to `src/domain/settle.ts` as a pure function `settleState({outstanding, partial, rate, cash, canSettle})`, unit-tested against the same cases as `Taxes.test.js`.
- **409**: update the outstanding amount from `err.detail.outstanding_eur`, show "The amount changed to €X because of a new trade…", and refetch taxes.
- On success: toast "Taxes paid: €X ($Y)" / "Credit received…" (+ "already processed" if so), close, and invalidate taxes and profile.

### 4.10 Profile tab (`(tabs)/profile.tsx`)
- Account ID, name, **Belgian taxes** `Switch` (`PUT /tax`, disabled while saving, reverts on error), **Rename** (modal, 1–50 characters), **Switch profile**.
- "Server" row: the current API URL, linking to `server.tsx`.
- App version, and "Cache: last sync X min ago · Clear cache".

### 4.11 Server settings (`server.tsx`)
- Text field with the API base URL (default `EXPO_PUBLIC_API_URL`), saved in AsyncStorage. **Test connection** button: `GET /api`, shows OK, 403 (wrong key) or unreachable.
- Needed because a PC's LAN IP changes with DHCP (§9). Without this screen, a new IP would mean rebuilding the APK.

---

## 5. Data layer

### 5.1 API client (`src/api/client.ts`)
A port of `frontend/src/api/api.js`, keeping its behaviour:
- `apiFetch(path, init)` adds `X-API-Key` and JSON headers. `handleResponse` keeps the **FastAPI error parsing** (`detail` as a string, or a 422 list → "field : msg") and attaches `status` + raw `detail` to the error, which the settle 409 needs.
- `apiForm(path, data)` for buy/sell: in RN `FormData`, **every value must be a string** (`String(amount)`). **Don't set `Content-Type`**: fetch adds the multipart boundary itself, exactly like the web version.
- **Timeout** with `AbortController` (10 s, as in `Dashboard.jsx`'s profile load), applied to every request. On a LAN, an unreachable PC otherwise hangs for a long time.
- The base URL comes from the server setting (§4.11), with `EXPO_PUBLIC_API_URL` as the default.
- Response types in `src/api/types.ts`, written from the backend code: `Profile`, `PortfolioAsset`, `Asset`, `Trade`, `ChartPoint`, `TaxesSummary`, `TaxEvent`, `Disposal`, `Settlement`, `Order`.

### 5.2 Query keys, refresh and invalidation
| Key | Endpoint | `refetchInterval` | `staleTime` | Persisted (§6) |
|---|---|---|---|---|
| `["profiles"]` | `/api/profiles/` | — | 1 min | yes |
| `["profile", id]` | `/api/profiles/{id}` | — (invalidated) | 30 s | yes |
| `["history", id]` | `/api/profiles/{id}/history` | — | 1 min | yes |
| `["assets"]` | `/api/assets` | — | 24 h | yes |
| `["allprices"]` | `/api/allprices` | **30 s** | 25 s | yes |
| `["performances"]` | `/api/performances` | **60 s** | 55 s | yes |
| `["asset", symbol]` | `/api/assets/{symbol}` | **30 s** (screen focused) | 25 s | yes |
| `["asset1d", symbol]` | `/api/prices/history/{symbol}/1d` | — | 5 min | yes |
| `["chart", symbol, period]` | `/api/prices/chart/...` | — | 1 min (1h/12h), 15 min (others) | only `1d` |
| `["favorites", id]` | `/api/favorites/{id}` | — | 5 min | yes |
| `["orders", id]` | `/api/profiles/{id}/orders` | 60 s (triggers happen server-side) | 30 s | yes |
| `["taxes", id]` | `/taxes` | — | 1 min | yes |
| `["taxEvents", id, filters]` | `/taxes/events` | — | 1 min | first page only |
| `["disposals", id, year]` | `/taxes/disposals` | — | 1 min | yes |

| Mutation | Invalidates |
|---|---|
| buy / sell | `profile`, `history`, `taxes`, `taxEvents`, `disposals`, `orders` (a full sale deletes orders) |
| settle | `taxes`, `taxEvents`, `profile` |
| tax switch | `profile`, `taxes` |
| rename | `profile`, `profiles` |
| create profile | `profiles` |
| favorite add/remove | `favorites` (optimistic) |
| order create/cancel | `orders` |

### 5.3 React Native wiring for React Query
- `focusManager.setEventListener` on `AppState`: polling **stops in the background** and refetches on return.
- `onlineManager.setEventListener` on NetInfo: no request attempts while offline, automatic refetch when back online.
- `useFocusEffect`, or `subscribed: isFocused`, so the 30 s asset polling runs only on the visible screen. In a stack, a screen stays mounted under the next one.
- `retry: 1` for queries and `retry: 0` for **mutations**. A trade or settlement is never retried automatically; the settle `request_id` would protect it, but buy/sell have no idempotency key.

### 5.4 Profile context
`ProfileProvider` holds `profileId`, persisted in AsyncStorage. It replaces `localStorage.profileId` in `App.js`. It exposes `selectProfile(id)` and `clearProfile()`. `clearProfile()` also clears the query cache, so one profile's data never shows under another.

---

## 6. Offline cache

- `PersistQueryClientProvider` + `createAsyncStoragePersister` (key `invest-sim-cache`, throttle 1 s). Settings: `maxAge` 24 h, and `buster` = app version, so a new build with changed types drops the old cache. `gcTime` 24 h on persisted queries; React Query requires `gcTime ≥ maxAge`, otherwise entries are dropped before being saved.
- `dehydrateOptions.shouldDehydrateQuery` persists only the queries marked "yes" in §5.2 (`meta: { persist: true }`). Long ledger pages and 5Y charts stay out of storage.
- **Offline UX**
  - `OfflineBanner` (NetInfo) at the top: "Offline: showing data from 14:32".
  - Prices are shown greyed, with a "last updated" time from `dataUpdatedAt`.
  - **Buy, Sell, Settle, Order, the tax switch and favorites are disabled offline**, with the reason shown. **Mutations are never queued** for later: a trade replayed an hour later at a different price is wrong, and the server's strict-price rule would reject it anyway.
- First launch offline (empty cache): an error screen with Retry and "Server settings".

---

## 7. Design system and translations

### Tokens (`src/theme/tokens.ts`), from `frontend/src/index.css`
`bgMain #0b0f19` · `bgCard #131b2e` · `bgCardHover/pressed #1a233d` · `border #1e293b` · `inputBorder #2a3a5e` · `text #f8fafc` · `textMuted #94a3b8` · `textDim #64748b` · `green #00c853` · `red #ff3d00` · `blue #2962ff` · `cyan #38bdf8` · `orange #ff9800`. Radii 8/12/16. Fonts: Inter (UI), JetBrains Mono (every amount, via `<Money>`).

### Shared components
`Card`, `StatTile`, `AssetRow` (symbol badge, name, price, %, optional star), `Money` (mono, `$`/`€`, 2 decimals, optional sign/colour), `PctBadge` (arrow + colour), `Button` (primary/buy/sell/ghost, loading state), `Segmented`, `ChipSelect`, `Bar`, `EmptyState`, `ErrorState`, `Skeleton`, `Toast`, `OfflineBanner`.

### Formatting (`src/domain/format.ts`)
`usd()`, `eur()`, `qty(n, decimals)`, `pct()`, `day(iso)` (local day, ported from `TaxesPage.jsx`). Use `Intl.NumberFormat("en-US")` explicitly (Hermes supports `Intl`) rather than `toLocaleString(undefined)`, so the output doesn't depend on the phone's locale.

### Glossary (French web → English mobile)
Valeur Totale → **Total value** · Liquidités → **Cash** · Investissements en cours → **Invested** · Changer de compte → **Switch profile** · Accéder au Dashboard → **Open dashboard** · PRU → **Avg. cost** · Plus-value latente / réalisée → **Unrealized / Realized P&L** · Acheter / Vendre → **Buy / Sell** · Montant en USD → **Amount (USD)** · Quantité à vendre → **Quantity to sell** · Top Marchés → **Top markets** · Watchlist / Favoris → **Watchlist** · Tous les actifs → **All assets** · Rechercher un actif → **Search an asset** · periods 1J/7J/1A/5A → **1D/1W/1Y/5Y**.

**API error messages are in French** (e.g. "Fonds insuffisants pour acheter", "Ordre introuvable"). Phase 1: a small client-side map from known messages to English (`src/api/errors.ts`), falling back to the raw message. Later, optional: add an error `code` to the backend `HTTPException` details (`{code, message}`) so the clients stop matching on text. That change would also touch the web's `formatErrorDetail` and the Discord bot.

---

## 8. Backend changes

Small, on purpose: every endpoint the app needs already exists.

1. **Listen on the LAN.** `uvicorn` currently binds `127.0.0.1` (`api/main.py` `__main__`). Start the API with `--host 0.0.0.0` when using the phone. Add a **Windows Firewall inbound rule** for TCP 8000 on the *Private* network profile only.
2. **CORS: nothing to do.** Native `fetch` doesn't send a browser `Origin` and isn't subject to CORS. Only Expo **web** would need it, and it's out of scope.
3. *(Optional, performance)* `GET /api/profiles/{id}/history?symbol=XYZ`. The asset page only needs that asset's trades, but today downloads the whole history (the web does the same).
4. *(Optional, later)* error codes, as in §7.

Nothing changes in the trading, tax or price logic.

---

## 9. Networking on the local network

- Find the PC's IPv4 with `ipconfig` (e.g. `192.168.1.50`) and set `EXPO_PUBLIC_API_URL=http://192.168.1.50:8000` in `mobile/.env`. The Android **emulator** uses `http://10.0.2.2:8000`.
- **IP changes** after a router reboot: reserve the PC's IP in the router (DHCP reservation), and/or use the in-app Server settings screen (§4.11).
- **Plain HTTP**
  - Expo Go (Android and iOS) allows it during development.
  - The **standalone Android APK** blocks cleartext by default: set `android.usesCleartextTraffic: true` through the `expo-build-properties` plugin in `app.json`. Acceptable only because the target is a private LAN; remove it once the API has HTTPS (§13).
- **iOS**: the first request triggers the "Expo Go wants to find devices on your local network" prompt. It must be **allowed**, or every request fails silently.
- **API key**: `EXPO_PUBLIC_API_KEY` is compiled into the bundle, like `REACT_APP_API_KEY` in the web build today. Anyone with the APK can extract it. That's acceptable on a home LAN and must be replaced by real authentication before any public exposure.
- Same Wi-Fi for phone and PC; guest networks and "AP isolation" block the traffic.

---

## 10. Android and iOS for free

React Native code is cross-platform: **one codebase runs on both**. What costs money is **installing a standalone iOS app**:

| | Android | iOS |
|---|---|---|
| Develop / daily use with **Expo Go** (PC running `npx expo start`, same Wi-Fi) | Free | **Free** (Expo Go from the App Store) |
| Standalone app, no PC needed to launch it | **Free**: APK via `eas build -p android --profile preview` (EAS free tier) or locally with `npx expo run:android --variant release` (Android Studio) | Needs the **Apple Developer Program ($99/yr)** for ad-hoc/TestFlight, or a **Mac + free Apple ID** (Xcode sideload, re-sign every 7 days) |

On a **physical iPhone**, Expo Go also requires the same free Expo account on the phone and in the CLI (`npx expo login`). Android doesn't.

Since the backend is LAN-only, the PC has to be on anyway, so **Expo Go on the iPhone loses almost nothing**. Two constraints follow from that choice:
1. **Only Expo Go-compatible libraries.** Every library in §1 qualifies. Any future native module (widgets, a custom native SDK) would force a dev build, which needs the paid account for iOS.
2. **Expo Go on the App Store supports only the latest SDK.** When Expo Go updates on the iPhone, the project must be upgraded (`npx expo install expo@latest && npx expo install --fix`). Plan about one upgrade per SDK release (~3 per year).

Android release: `eas.json` profile `preview` → `buildType: "apk"`. Install by copying the APK to the phone ("install unknown apps" must be allowed). App id: `com.investsimulator.app` (placeholder, choose before the first build: it can't change afterwards without reinstalling).

---

## 11. Testing

- **Unit tests (`src/domain`)**, the main safety net:
  - `pnl.ts`: the cases implied by `AssetPage.jsx`: buy only, partial sell, full sell, sell with no open qty (ignored), and dust below 1e-8.
  - `amounts.ts`: `"12,5"` → 12.5, `"1.000,5"` rejected, `""`, `"abc"`, negative numbers, Max truncation to 8 decimals.
  - `settle.ts`: each `disabledReason` branch (nothing to settle, invalid partial amount, insufficient cash with and without a rate, `can_settle=false`, credit).
  - `orders.ts`: trigger price for SL/TP and the percentage bounds.
  - `format.ts`: `day()` across midnight UTC vs local time.
- **Component tests** (`@testing-library/react-native`, `fetch` mocked): port the scenarios from `frontend/src/tests/InvestSimulator.test.js` (944 lines) and `Taxes.test.js`. They cover the profile picker, buy/sell validation and success, favorites, the tax switch, settlement including **409** and **idempotent retry**, ledger filters and pagination.
- **Manual checklist** before each APK build, on a real Android phone (APK) and an iPhone (Expo Go): create a profile with taxes off, buy with Max, sell all (its orders must disappear), set and cancel an SL, settle part of the taxes, go into airplane mode (cached data shows and trading is disabled), change the server IP.
- CI is optional. If added later: a GitHub Actions job running `npm test` + `tsc --noEmit` + ESLint in `mobile/`.

---

## 12. Phases

Each phase ends with a usable app and its own commit(s). Sizes: S ≈ an evening, M ≈ 2–3 evenings, L ≈ a week of evenings.

| # | Phase | Content | Done when | Size |
|---|---|---|---|---|
| 0 | **Setup** | `create-expo-app` (TS, router template) in `mobile/`, ESLint/Prettier, theme tokens, fonts, `.env.example`, API client + types, server settings screen, backend on `0.0.0.0` + firewall rule | The Server screen shows "Connected" from a real phone, Android and iPhone | M |
| 1 | **Profiles + shell** | ProfileContext, picker, create profile, tabs layout + shared header, Profile tab (tax switch, rename, switch profile) | Pick, create, rename and switch profiles; the choice survives an app restart | M |
| 2 | **Dashboard** | Stat tiles, positions, top markets, pull-to-refresh, polling wired to AppState | Numbers match the web side by side | S |
| 3 | **Markets + favorites** | SectionList, search, star toggle (optimistic) | Favorites added on mobile appear on the web, and the reverse | S |
| 4 | **Asset + trading** | Header, chart + periods + downsampling, position card + P&L, Buy/Sell modal, invalidations | A buy and a sell on mobile give the same P&L as the web; comma input works | L |
| 5 | **Taxes** | Overview, Ledger (infinite scroll + filters), Disposals, Settlements, Settle modal with 409 handling | A settlement shows up in the web settlement history; a retry doesn't pay twice | L |
| 6 | **Stop-loss / take-profit** | Orders on Dashboard + asset page, Order modal with preview, cancel | An SL created on mobile triggers (check the trade comment `STOP_LOSS`) and disappears from the list | M |
| 7 | **Offline cache** | Persister, `meta.persist`, offline banner, mutation guards, cache clear on profile switch | Airplane mode after use: all tabs show data, actions are disabled with a reason | S |
| 8 | **Polish + release** | Error translation map, haptics, skeletons, icon + splash, `eas.json`, first APK | APK installed and working without the dev server; iPhone works in Expo Go | M |

Tests are written within each phase (domain tests in phases 4–6, component tests per screen), not left to the end.

---

## 13. Risks and later

- **Use outside home**: with LAN-only, the app doesn't work away from home. Cheapest next step: **Tailscale** (free for personal use) on the PC and the phone gives the backend a stable private IP reachable anywhere, without exposing it to the internet or changing the code (only the server URL). A real public deployment would need HTTPS (Caddy/nginx + domain), real user authentication instead of the shared API key, and removing `usesCleartextTraffic`.
- **Shared API key in the bundle** (same as the web today): fine on a LAN or Tailscale, not for anything public.
- **Profiles are unauthenticated**: anyone with the app can open any profile, as on the web. This is by design for a simulator among friends; it would need fixing before store publication.
- **Expo Go SDK treadmill** (§10): one upgrade every few months to keep the iPhone working.
- **Chart performance** on 5Y data on older Android phones: mitigated by downsampling; fallback library `victory-native`.
- **Web and mobile drift**: two clients duplicate logic in `pnl`, `settle` and the formatters. If they start diverging, extract a shared `packages/core` (TS) and make the web consume it.

---

## Web parity checklist

Ticked = implemented. Notes say where a part has not been checked on a phone.

- [x] Profile list / select / persist / switch
- [x] Create profile with taxes on or off
- [x] Rename profile · Belgian taxes switch · show account ID
- [x] Header: name, total value, cash, Belgian taxes badge
- [x] Dashboard: 4 tiles (incl. taxes outstanding / after taxes / taxes off), positions, top markets
- [x] Markets: search, top markets, watchlist add/remove, all assets, prices
- [x] Asset: name/type/sector, price + change vs yesterday, chart with 8 periods
- [x] Buy (USD amount, Max, validation) · Sell (qty, Max, validation) · success/error messages
- [x] Position: qty, value, avg cost, unrealized and realized P&L
- [x] Taxes: summary tiles, by tax/year/asset, current-year detail, ledger with filters and pagination, disposals, settlements *(not checked on a phone with taxes due)*
- [x] Settle / receive credit: partial amount, rate, cash after, 409 refresh, idempotent request ID *(automated tests only)*
- [x] Refresh rhythm: prices 30 s, performances 60 s, asset 30 s
- [x] *(new)* Stop-loss / take-profit: create, update, list, cancel
- [x] *(new)* Offline: cached data, offline banner, actions disabled
