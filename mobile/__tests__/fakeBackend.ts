// An in-memory copy of the API, behind a mocked fetch. Shapes follow api/main.py.
import type { Order, Profile, TaxSummary } from '@/api/types';

export interface Call {
  method: string;
  path: string;
  body: unknown;
}

export function createBackend() {
  const state = {
    profiles: [{ id: 1, name: 'Alice' }],
    cash: 1000,
    btc: 0.5,
    taxRegime: 'BE' as 'BE' | null,
    outstanding: 60,
    favorites: ['KO'] as string[],
    orders: [] as Order[],
    /** Set to answer the next settlement with a 409. */
    conflict: null as number | null,
    offline: false,
  };
  const calls: Call[] = [];
  const prices: Record<string, number> = { BTC: 100, KO: 50, NVDA: 200 };

  const profile = (): Profile => ({
    profileName: state.profiles[0].name,
    assets: [
      { symbol: 'USD', name: 'Dollar', type: 'currency', sector: null, quantity: state.cash, worth: state.cash },
      { symbol: 'BTC', name: 'Bitcoin', type: 'crypto', sector: 'Crypto', quantity: state.btc, worth: state.btc * 100 },
    ],
    total_worth: state.cash + state.btc * 100,
    performance: -47.5,
    allocation: {},
    tax_regime: state.taxRegime,
    taxes_outstanding_eur: state.outstanding,
    taxes_outstanding_usd: state.outstanding * 1.2,
    net_worth_usd: state.cash + state.btc * 100 - state.outstanding * 1.2,
    net_performance_pct: 0,
  });

  const taxes = (): TaxSummary => ({
    profile_name: state.profiles[0].name,
    tax_regime: state.taxRegime,
    usd_per_eur_now: 1.2,
    cash_usd: state.cash,
    can_settle: true,
    booked_eur: 100,
    settled_eur: 40,
    outstanding_eur: state.outstanding,
    outstanding_usd: state.outstanding * 1.2,
    by_type: { TOB: 100 },
    by_year: [{ year: 2026, booked_eur: 100, settled_eur: 40, outstanding_eur: state.outstanding }],
    by_asset: [{ asset_id: 1, symbol: 'NVDA', booked_eur: 80 }],
    years: [],
    settlements: [],
  });

  function route(method: string, url: URL, body: unknown): [number, unknown] {
    const path = url.pathname;
    const param = (name: string) => url.searchParams.get(name) ?? '';
    const form = body as Record<string, string>;

    if (path === '/api/profiles') {
      if (method === 'GET') return [200, state.profiles];
      const name = param('name');
      if (state.profiles.some((p) => p.name === name)) {
        return [400, { detail: 'Un profil avec ce nom existe déjà' }];
      }
      state.profiles.push({ id: state.profiles.length + 1, name });
      return [200, { id: state.profiles.length, name }];
    }
    if (/^\/api\/profiles\/\d+$/.test(path)) return [200, profile()];
    if (path.endsWith('/edit')) {
      state.profiles[0].name = param('new_name');
      return [200, state.profiles[0]];
    }
    if (path.endsWith('/history')) {
      const buy = { symbol: 'BTC', side: 'BUY', quantity: 0.5, price: 80 };
      return [200, [buy]];
    }
    if (path === '/api/assets') {
      return [
        200,
        Object.entries(prices).map(([symbol, price]) => ({
          symbol,
          name: symbol === 'BTC' ? 'Bitcoin' : symbol === 'KO' ? 'Coca-Cola' : 'Nvidia',
          type: symbol === 'BTC' ? 'crypto' : 'stock',
          sector: 'Tech',
          price,
        })),
      ];
    }
    if (path.startsWith('/api/assets/')) {
      const symbol = path.split('/')[3];
      return [200, { symbol, name: 'Bitcoin', type: 'crypto', sector: 'Crypto', price: prices[symbol] }];
    }
    if (path === '/api/allprices') return [200, prices];
    if (path === '/api/performances') return [200, [{ symbol: 'BTC', percentage: 2.5 }]];
    if (path.startsWith('/api/prices/history/')) return [200, 90];
    if (path.startsWith('/api/prices/chart/')) {
      const data = [80, 90, 100].map((close, i) => ({ timestamp: 1_790_000_000_000 + i, close }));
      return [200, { symbol: 'BTC', period: '1d', data, latest_price: 100 }];
    }
    if (path === '/api/buy') {
      const amount = Number(form.amount_fiat);
      state.cash -= amount;
      state.btc += amount / 100;
      return [200, { symbol: form.symbol, amount: amount / 100, total_price: `${amount}$` }];
    }
    if (path === '/api/sell') {
      const amount = Number(form.asset_amount);
      state.cash += amount * 100;
      state.btc -= amount;
      return [200, { symbol: form.symbol, amount, total_price: `${amount * 100}$` }];
    }
    if (path.startsWith('/api/favorites/')) {
      const [, , , , symbol] = path.split('/');
      if (method === 'POST') state.favorites.push(param('symbol'));
      if (method === 'DELETE') state.favorites = state.favorites.filter((s) => s !== symbol);
      return [200, { user_id: 1, favorites: state.favorites }];
    }
    if (path.endsWith('/orders')) {
      if (method === 'GET') return [200, state.orders];
      state.orders.push({
        id: 7,
        symbol: param('symbol'),
        type: param('order_type') as Order['type'],
        target_perc: Number(param('percentage')),
        trigger_price: 90,
        quantity: Number(param('quantity')),
      });
      return [200, { message: 'STOP_LOSS configuré à 90.00 (10.0%)' }];
    }
    if (/\/orders\/\d+$/.test(path)) {
      state.orders = [];
      return [200, { status: 'success' }];
    }
    if (path.endsWith('/taxes')) return [200, taxes()];
    if (path.endsWith('/taxes/events')) {
      const event = {
        id: 1,
        created_at: '2026-02-01T10:00:00+00:00',
        tax_type: 'TOB',
        tax_year: 2026,
        symbol: 'NVDA',
        base_usd: 100,
        rate: 0.0035,
        amount_eur: 1,
        amount_usd: 1.2,
      };
      return [200, { total: 1, items: [event] }];
    }
    if (path.endsWith('/taxes/disposals')) return [200, { items: [] }];
    if (path.endsWith('/taxes/settle')) {
      if (state.conflict !== null) {
        state.outstanding = state.conflict;
        state.conflict = null;
        const detail = { message: 'changed', outstanding_eur: state.outstanding };
        return [409, { detail }];
      }
      const paid = (body as { amount_eur: number | null }).amount_eur ?? state.outstanding;
      state.outstanding -= paid;
      return [200, { direction: 'pay', amount_eur: paid, amount_usd: paid * 1.2 }];
    }
    if (path.endsWith('/tax')) {
      state.taxRegime = (body as { tax_regime: 'BE' | null }).tax_regime;
      return [200, { tax_regime: state.taxRegime, changed: true }];
    }
    return [404, { detail: `no route ${method} ${path}` }];
  }

  const fetch = jest.fn(async (input: string, init: RequestInit = {}) => {
    if (state.offline) throw new Error('Network request failed');
    const url = new URL(input);
    const method = init.method ?? 'GET';
    let body: unknown = null;
    if (typeof init.body === 'string') body = JSON.parse(init.body);
    else if (init.body) body = formFields(init.body as FormData);
    calls.push({ method, path: url.pathname + url.search, body });

    const [status, answer] = route(method, url, body);
    return { ok: status < 400, status, json: async () => answer };
  });

  const sent = (method: string, path: RegExp) =>
    calls.filter((c) => c.method === method && path.test(c.path));

  return { state, calls, sent, fetch: fetch as unknown as typeof global.fetch };
}

/** React Native's FormData keeps its fields in _parts; the web one has entries(). */
function formFields(form: FormData): Record<string, unknown> {
  const native = (form as unknown as { _parts?: [string, unknown][] })._parts;
  return Object.fromEntries(native ?? Array.from(form as unknown as Iterable<[string, unknown]>));
}
