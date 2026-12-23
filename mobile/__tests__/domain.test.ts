import { translateError } from '@/api/errors';
import type { Trade } from '@/api/types';
import { checkAmount, maxInput, parseAmount, truncate8 } from '@/domain/amounts';
import { downsample, linePath, nearestIndex } from '@/domain/chart';
import { day, eur, pct, priceChange, signedUsd, usd, usdPrice } from '@/domain/format';
import { triggerPrice, validPercentage } from '@/domain/orders';
import { calculatePnL } from '@/domain/pnl';
import { marketSections } from '@/domain/portfolio';
import { settleState } from '@/domain/settle';

const trade = (side: 'BUY' | 'SELL', quantity: number, price: number, symbol = 'BTC'): Trade => ({
  symbol,
  asset_name: symbol,
  side,
  quantity,
  price,
  timestamp: '2026-01-01T00:00:00',
  comment: 'MANUAL',
  tob_eur: 0,
  cgt_eur: 0,
});

describe('amounts', () => {
  test('accepts a comma or a dot, and nothing else', () => {
    expect(parseAmount('12,5')).toBe(12.5);
    expect(parseAmount(' 12.5 ')).toBe(12.5);
    expect(parseAmount('.5')).toBe(0.5);
    for (const bad of ['1.000,5', '', 'abc', '-1', '1e3', '12,,5']) {
      expect(parseAmount(bad)).toBeNull();
    }
  });

  test('Max is truncated, never rounded up, and never in exponent form', () => {
    expect(truncate8(1.123456789)).toBe(1.12345678);
    expect(maxInput(0.999999999)).toBe('0.99999999');
    expect(maxInput(0.00000015)).toBe('0.00000015');
    expect(maxInput(2000)).toBe('2000');
    expect(maxInput(0)).toBe('0');
  });

  test('buy and sell validation', () => {
    expect(checkAmount('', 100, '$100')).toEqual({ value: null, error: null });
    expect(checkAmount('0', 100, '$100').error).toMatch(/greater than 0/);
    expect(checkAmount('101', 100, '$100.00').error).toBe(
      'Insufficient funds: you have $100.00 available.',
    );
    expect(checkAmount('100', 100, '$100')).toEqual({ value: 100, error: null });
  });
});

describe('profit and loss (average cost)', () => {
  test('buys only', () => {
    const result = calculatePnL([trade('BUY', 1, 100), trade('BUY', 1, 200)], 'BTC', 180);
    expect(result).toEqual({ avgCost: 150, realized: 0, unrealized: 60 });
  });

  test('partial then full sale, other assets ignored', () => {
    const history = [trade('BUY', 2, 100), trade('BUY', 5, 1, 'ETH'), trade('SELL', 1, 130)];
    expect(calculatePnL(history, 'BTC', 120)).toEqual({
      avgCost: 100,
      realized: 30,
      unrealized: 20,
    });
    expect(calculatePnL([...history, trade('SELL', 1, 90)], 'BTC', 120)).toEqual({
      avgCost: 0,
      realized: 20,
      unrealized: 0,
    });
  });

  test('a sale with nothing open is ignored, dust counts as closed', () => {
    expect(calculatePnL([trade('SELL', 1, 90)], 'BTC', 120).realized).toBe(0);
    const dust = [trade('BUY', 1, 100), trade('SELL', 1 - 1e-9, 100)];
    expect(calculatePnL(dust, 'BTC', 120)).toMatchObject({ avgCost: 0, unrealized: 0 });
  });

  test('unknown price: no fake loss', () => {
    expect(calculatePnL([trade('BUY', 1, 100)], 'BTC', null).unrealized).toBeNull();
  });
});

describe('settlement rules', () => {
  const base = { outstanding: 60, partial: '', rate: 1.2, cash: 1000, canSettle: true };

  test('full amount', () => {
    expect(settleState(base)).toMatchObject({
      isCredit: false,
      partialValue: null,
      amountEur: 60,
      amountUsd: 72,
      cashAfter: 928,
      disabledReason: null,
    });
  });

  test('each reason that blocks the payment', () => {
    expect(settleState({ ...base, outstanding: 0 }).disabledReason).toBe('Nothing to settle.');
    for (const partial of ['abc', '0', '0.001', '61']) {
      expect(settleState({ ...base, partial }).disabledReason).toMatch(/must be between/);
    }
    expect(settleState({ ...base, cash: 10, canSettle: false }).disabledReason).toBe(
      'Insufficient cash: $72.00 needed, $10.00 available.',
    );
    expect(settleState({ ...base, rate: null, canSettle: false }).disabledReason).toBe(
      'Insufficient cash.',
    );
  });

  test('a partial amount (with a comma) can be affordable when the total is not', () => {
    const state = settleState({ ...base, cash: 20, canSettle: false, partial: '10,5' });
    expect(state).toMatchObject({ partialValue: 10.5, disabledReason: null });
  });

  test('a credit adds to the cash, whatever the cash', () => {
    const state = settleState({ ...base, outstanding: -5, cash: 0, canSettle: false });
    expect(state).toMatchObject({ isCredit: true, amountEur: 5, cashAfter: 6 });
    expect(state.disabledReason).toBeNull();
  });
});

describe('orders', () => {
  test('trigger price and percentage bounds', () => {
    expect(triggerPrice('STOP_LOSS', 100, 10)).toBeCloseTo(90);
    expect(triggerPrice('TAKE_PROFIT', 100, 10)).toBeCloseTo(110);
    expect([0, 100, -5].some(validPercentage)).toBe(false);
    expect(validPercentage(0.5)).toBe(true);
  });
});

describe('formatting', () => {
  test('amounts', () => {
    expect(usd(1234.5)).toBe('$1,234.50');
    expect(usd(-1)).toBe('-$1.00');
    expect(usd(-0.001)).toBe('$0.00');
    expect(signedUsd(3)).toBe('+$3.00');
    expect(eur(null)).toBe('—');
    expect(pct(1.234)).toBe('+1.23%');
  });

  test('prices under $1 keep 4 to 6 decimals', () => {
    expect(usdPrice(0.1312)).toBe('$0.1312');
    expect(usdPrice(0.129888)).toBe('$0.129888');
    expect(usdPrice(1.5)).toBe('$1.50');
    expect(usdPrice(0)).toBe('$0.00');
    expect(usdPrice(null)).toBe('—');
    expect(priceChange(-0.0021, 0.13)).toBe('-$0.0021');
    expect(priceChange(0.5, 100)).toBe('+$0.50');
  });

  test('day() is the local day, not the UTC one', () => {
    const iso = '2026-03-01T23:30:00+00:00';
    const date = new Date(iso);
    expect(day(iso)).toBe(
      `2026-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`,
    );
    expect(day(null)).toBe('—');
  });
});

describe('chart geometry', () => {
  test('downsampling keeps both ends', () => {
    const points = Array.from({ length: 1000 }, (_, i) => i);
    const result = downsample(points, 300);
    expect(result).toHaveLength(300);
    expect([result[0], result[299]]).toEqual([0, 999]);
    expect(downsample([1, 2])).toEqual([1, 2]);
  });

  test('path and pointer position', () => {
    const points = [1, 2, 3].map((close) => ({ timestamp: 0, close }));
    expect(linePath(points, 100, 100)).toBe('M0.0,92.0 L50.0,50.0 L100.0,8.0');
    expect(nearestIndex(60, 100, 3)).toBe(1);
    expect(nearestIndex(-20, 100, 3)).toBe(0);
    expect(nearestIndex(500, 100, 3)).toBe(2);
  });
});

describe('market sections', () => {
  const asset = (symbol: string, type: 'stock' | 'currency' = 'stock') => ({
    symbol,
    name: `${symbol} Inc`,
    type,
    sector: null,
    price: 1,
  });
  const assets = [asset('NVDA'), asset('KO'), asset('IBM'), asset('USD', 'currency')];

  test('top, watchlist and the rest, without currencies', () => {
    const sections = marketSections(assets, ['KO'], '');
    expect(sections.map((s) => s.data.map((a) => a.symbol))).toEqual([['NVDA'], ['KO'], ['IBM']]);
  });

  test('a search gives a single list, matching symbol or name', () => {
    expect(marketSections(assets, [], 'ib')[0].data.map((a) => a.symbol)).toEqual(['IBM']);
  });
});

test('known French API messages are translated, others pass through', () => {
  expect(translateError('Fonds insuffisants pour acheter')).toBe('Insufficient funds to buy.');
  expect(translateError('Quantité supérieure à vos avoirs (0.5 disponibles)')).toBe(
    'You only hold 0.5 of this asset.',
  );
  expect(translateError('Taux EUR/USD indisponible, trade refusé : timeout')).toMatch(/^The EUR/);
  expect(translateError("Montant d'achat invalide : doit être un nombre strictement positif")).toBe(
    'The amount must be greater than 0.',
  );
  expect(translateError('something new')).toBe('something new');
});
