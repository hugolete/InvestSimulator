// The real screens of src/app, against a fake backend.
import AsyncStorage from '@react-native-async-storage/async-storage';
import { onlineManager } from '@tanstack/react-query';
import {
  act,
  cleanup,
  configure,
  fireEvent,
  renderRouter,
  screen,
  waitFor,
} from 'expo-router/testing-library';
import { router } from 'expo-router';
import { Alert } from 'react-native';
import { createGestureController } from 'react-native-gesture-handler/jest-utils';

import { setBaseUrl } from '@/api/config';

import { createBackend } from './fakeBackend';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('@react-native-community/netinfo', () =>
  require('@react-native-community/netinfo/jest/netinfo-mock'),
);
// Reanimated's own mock fails to load under Jest; this is the part the gestures need.
jest.mock('react-native-reanimated/mock', () => ({
  default: { createAnimatedComponent: (component: unknown) => component },
  isSharedValue: () => false,
}));
jest.mock('expo-crypto',() => ({ randomUUID: () => 'test-request-id' }));
jest.mock('expo-haptics', () => ({
  notificationAsync: jest.fn(() => Promise.resolve()),
  NotificationFeedbackType: { Success: 'success', Error: 'error' },
}));

// Each test starts the whole app: slow on a cold run.
jest.setTimeout(30_000);
configure({ asyncUtilTimeout: 5000 });

let backend: ReturnType<typeof createBackend>;

beforeEach(async () => {
  await AsyncStorage.clear();
  backend = createBackend();
  global.fetch = backend.fetch;
});

afterEach(async () => {
  await cleanup();
  await act(async () => onlineManager.setOnline(true));
});

/** Opens the app, with profile 1 already selected unless told otherwise. */
async function open(initialUrl: string, profile: string | null = '1') {
  if (profile) await AsyncStorage.setItem('profileId', profile);
  return renderRouter('./src/app', { initialUrl });
}

const press = async (name: string | RegExp) =>
  fireEvent.press(await screen.findByRole('button', { name }));
const type = async (label: string, value: string) =>
  fireEvent.changeText(await screen.findByLabelText(label), value);

describe('profiles', () => {
  test('pick a profile: the dashboard shows its amounts, and the choice is saved', async () => {
    const app = await open('/', null);

    await press(/Alice/);

    expect(await screen.findByText('Open positions')).toBeOnTheScreen();
    expect(screen.getAllByText('$1,050.00').length).toBeGreaterThan(0);
    expect(screen.getByText('€60.00')).toBeOnTheScreen();
    expect(await AsyncStorage.getItem('profileId')).toBe('1');
    expect(app.getPathname()).toBe('/dashboard');
  });

  test('a stored profile skips the picker', async () => {
    await open('/');
    expect(await screen.findByText('Open positions')).toBeOnTheScreen();
  });

  test('create a profile with taxes off, then see it in the picker', async () => {
    await open('/create-profile', null);

    await type('Profile name', 'Bob');
    await fireEvent(screen.getByLabelText('Apply Belgian taxes'), 'valueChange', false);
    await press('Create profile');

    await waitFor(() => expect(backend.sent('PUT', /\/api\/profiles\/2\/tax/)).toHaveLength(1));
    expect(backend.sent('PUT', /tax/)[0].body).toEqual({ tax_regime: null });
    expect(await screen.findByText(/Bob/)).toBeOnTheScreen();
  });

  test('a duplicate name is explained in English', async () => {
    await open('/create-profile', null);

    await type('Profile name', 'Alice');
    await press('Create profile');

    expect(await screen.findByText('A profile with this name already exists.')).toBeOnTheScreen();
  });

  test('profile tab: rename, tax switch and switch profile', async () => {
    const app = await open('/profile');

    await fireEvent(await screen.findByLabelText('Belgian taxes'), 'valueChange', false);
    await waitFor(() => expect(backend.state.taxRegime).toBeNull());

    await press('Rename');
    await type('New name', 'Carol');
    await press('Save name');
    await waitFor(() => expect(backend.state.profiles[0].name).toBe('Carol'));

    await press('Switch profile');
    expect(await screen.findByText('Choose a profile')).toBeOnTheScreen();
    expect(app.getPathname()).toBe('/');
    expect(await AsyncStorage.getItem('profileId')).toBeNull();
  });

  test('switching profile offline still lists the saved profiles', async () => {
    await open('/', null);
    await press(/Alice/);
    await screen.findByText('Open positions');
    await act(async () => router.navigate('/profile'));
    await act(async () => onlineManager.setOnline(false));

    await press('Switch profile');

    expect(await screen.findByText('Choose a profile')).toBeOnTheScreen();
    expect(screen.getByRole('button', { name: /Alice/ })).toBeOnTheScreen();
  });

  test('offline with nothing saved, the picker says so', async () => {
    await act(async () => onlineManager.setOnline(false));
    await open('/', null);
    expect(await screen.findByText('Offline, and nothing saved yet.')).toBeOnTheScreen();
  });

  test('a new server address keeps the profile only if it is the same one there', async () => {
    const save = async (address: string) => {
      await press('Server settings');
      await waitFor(() => expect(screen.getByLabelText('API address').props.value).not.toBe(''));
      await type('API address', address);
      await press('Save');
    };
    await open('/profile');
    await screen.findByText('Account ID');

    await save('192.168.1.60:8000');
    expect(await screen.findByText('Saved')).toBeOnTheScreen();
    expect(await AsyncStorage.getItem('profileId')).toBe('1');
    await act(async () => router.back());
    await screen.findByText('Account ID');

    backend.state.profiles[0].name = 'Someone else';
    await save('192.168.1.61:8000');
    expect(await screen.findByText('Choose a profile')).toBeOnTheScreen();
    expect(await AsyncStorage.getItem('profileId')).toBeNull();
    // The address is cached in a module: back to the default for the next tests.
    await setBaseUrl('');
  });

  test('an unreachable server offers the settings', async () => {
    backend.state.offline = true;
    await open('/', null);

    expect(
      await screen.findByText(/Cannot reach the server/, {}, { timeout: 4000 }),
    ).toBeOnTheScreen();
    expect(screen.getByRole('button', { name: 'Server settings' })).toBeOnTheScreen();
  });
});

describe('live updates', () => {
  test('a stop-loss that fires on the server updates the position, with one poll at a time', async () => {
    backend.state.orders = [
      {
        id: 7,
        symbol: 'BTC',
        type: 'STOP_LOSS',
        target_perc: 10,
        trigger_price: 90,
        quantity: 0.5,
      },
    ];
    await open('/dashboard');
    expect(await screen.findByText(/Stop-loss · BTC/)).toBeOnTheScreen();
    const profileCalls = () => backend.sent('GET', /profiles\/1$/).length;
    const before = profileCalls();

    Object.assign(backend.state, { orders: [], btc: 0, cash: 1045 });
    await act(async () => jest.advanceTimersByTimeAsync(61_000));

    expect(screen.queryByText(/Stop-loss · BTC/)).not.toBeOnTheScreen();
    expect(screen.getByText(/No open position/)).toBeOnTheScreen();
    expect(screen.getAllByText('$1,045.00').length).toBeGreaterThan(0);
    // Two polls in a minute, plus the reload caused by the order.
    expect(profileCalls() - before).toBeLessThanOrEqual(3);
  });

  test('the leftover of a full sale is not a position', async () => {
    backend.state.btc = 8e-9;
    await open('/asset/BTC');

    expect(await screen.findByText('Your position')).toBeOnTheScreen();
    expect(screen.queryByText('Protection')).not.toBeOnTheScreen();
    expect(screen.getByRole('button', { name: 'Sell' })).toBeDisabled();
  });
});

describe('markets', () => {
  test('search, and add and remove a favorite', async () => {
    await open('/markets');

    await press('Add NVDA to watchlist');
    await waitFor(() => expect(backend.state.favorites).toContain('NVDA'));
    await press('Remove KO from watchlist');
    await waitFor(() => expect(backend.state.favorites).not.toContain('KO'));

    await type('Search an asset', 'coca');
    expect(await screen.findByText('Results')).toBeOnTheScreen();
    expect(screen.getByRole('button', { name: 'Open KO' })).toBeOnTheScreen();
    expect(screen.queryByRole('button', { name: 'Open BTC' })).not.toBeOnTheScreen();
  });
});

describe('asset and trading', () => {
  test('shows the position and its profit', async () => {
    await open('/asset/BTC');

    expect(await screen.findByText('Your position')).toBeOnTheScreen();
    // 0.5 BTC bought at 80, now 100.
    expect(await screen.findByText('+$10.00')).toBeOnTheScreen();
    expect(screen.getByText('$80.00')).toBeOnTheScreen();
  });

  test('the chart shows the price under the finger until the drag ends', async () => {
    await open('/asset/BTC');
    await fireEvent(await screen.findByLabelText('Price chart'), 'layout', {
      nativeEvent: { layout: { width: 300, height: 220, x: 0, y: 0 } },
    });
    const drag = createGestureController<{ x: number }>('price-chart');
    expect(screen.getByText('High $100.00')).toBeOnTheScreen();

    await act(async () => drag.begin({ x: 0 }));
    await act(async () => drag.activate({ x: 10 }));
    await act(async () => drag.update({ x: 150 }));
    expect(screen.getByText('$90.00')).toBeOnTheScreen();
    expect(screen.queryByText('High $100.00')).toBeNull();

    await act(async () => drag.end({ x: 150 }));
    expect(screen.getByText('High $100.00')).toBeOnTheScreen();
  });

  test('the chart lets go when the page takes a vertical swipe', async () => {
    await open('/asset/BTC');
    await screen.findByLabelText('Price chart');
    const drag = createGestureController<{ x: number }>('price-chart');

    await act(async () => drag.begin({ x: 0 }));
    expect(screen.queryByText('High $100.00')).toBeNull();
    await act(async () => drag.fail({ x: 0 }));
    expect(screen.getByText('High $100.00')).toBeOnTheScreen();
  });

  test('buy with a decimal comma', async () => {
    await open('/asset/BTC');

    await press('Buy');
    await type('Amount (USD)', '12,5');
    await press('Confirm purchase');

    await waitFor(() => expect(backend.sent('POST', /\/api\/buy/)).toHaveLength(1));
    expect(backend.sent('POST', /\/api\/buy/)[0].body).toMatchObject({
      user_id: '1',
      symbol: 'BTC',
      amount_fiat: '12.5',
      comment: 'MANUAL',
    });
    expect(await screen.findByText('Bought 0.12500 BTC for $12.50.')).toBeOnTheScreen();
  });

  test('buying more than the cash is refused before any request', async () => {
    await open('/trade/BTC?side=buy');

    await type('Amount (USD)', '5000');

    expect(
      await screen.findByText('Insufficient funds: you have $1,000.00 available.'),
    ).toBeOnTheScreen();
    expect(screen.getByRole('button', { name: 'Confirm purchase' })).toBeDisabled();
  });

  test('sell everything with Max', async () => {
    await open('/asset/BTC');

    await press('Sell');
    await press('Max');
    await press('Confirm sale');

    await waitFor(() => expect(backend.state.btc).toBe(0));
    expect(await screen.findByText('Sold 0.50000 BTC for $50.00.')).toBeOnTheScreen();
  });

  test('set a stop-loss, then cancel it', async () => {
    const alert = jest.spyOn(Alert, 'alert').mockImplementation((_title, _message, buttons) => {
      buttons?.find((b) => b.style === 'destructive')?.onPress?.();
    });
    await open('/asset/BTC');

    await press('Set stop-loss');
    await type('Percentage', '10');
    expect(await screen.findByText(/Triggers at \$90.00/)).toBeOnTheScreen();
    await press('Create order');

    await waitFor(() => expect(backend.state.orders).toHaveLength(1));
    expect(backend.sent('POST', /orders/)[0].path).toContain(
      'symbol=BTC&order_type=STOP_LOSS&percentage=10&quantity=0.5',
    );

    await press('Cancel stop-loss');
    await waitFor(() => expect(backend.state.orders).toHaveLength(0));
    alert.mockRestore();
  });
});

describe('taxes', () => {
  test('the four panes', async () => {
    await open('/taxes');

    expect(await screen.findByText('No capital gains data yet.')).toBeOnTheScreen();
    await press('Ledger');
    expect(await screen.findByText('TOB · NVDA')).toBeOnTheScreen();
    await press('Disposals');
    expect(await screen.findByText('No disposals.')).toBeOnTheScreen();
    await press('Settlements');
    expect(await screen.findByText('No settlement yet.')).toBeOnTheScreen();
  });

  test('a 409 shows the new amount, and confirming again pays with the same request id', async () => {
    backend.state.conflict = 70;
    await open('/taxes');

    await press('Settle');
    await press('Confirm payment');
    expect(await screen.findByText(/amount changed to €70.00/)).toBeOnTheScreen();

    await press('Confirm payment');
    await waitFor(() => expect(backend.state.outstanding).toBe(0));

    const [first, second] = backend.sent('POST', /settle/).map((c) => c.body);
    expect(first).toMatchObject({ expected_outstanding_eur: 60, amount_eur: null });
    expect(second).toMatchObject({ expected_outstanding_eur: 70, request_id: 'test-request-id' });
  });
});

describe('offline', () => {
  test('cached data stays on screen and actions are disabled', async () => {
    await open('/asset/BTC');
    expect(await screen.findByText('+$10.00')).toBeOnTheScreen();

    await act(async () => onlineManager.setOnline(false));

    expect(await screen.findByText(/^Offline: showing data from/)).toBeOnTheScreen();
    expect(screen.getByText('+$10.00')).toBeOnTheScreen();
    expect(screen.getByRole('button', { name: 'Buy' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Sell' })).toBeDisabled();
  });

  test('the cache survives a restart and is shown when the server is gone', async () => {
    await open('/');
    expect(await screen.findByText('Open positions')).toBeOnTheScreen();
    // The persister writes at most once per second.
    await waitFor(
      async () => expect(await AsyncStorage.getItem('invest-sim-cache')).toContain('Alice'),
      { timeout: 4000 },
    );
    await cleanup();

    backend.state.offline = true;
    await renderRouter('./src/app', { initialUrl: '/' });

    expect(await screen.findByText('Alice')).toBeOnTheScreen();
    expect(screen.getAllByText('$1,050.00').length).toBeGreaterThan(0);
  });
});
