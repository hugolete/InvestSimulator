import { ApiError, apiForm, apiGet, formatErrorDetail, TIMEOUT_MS } from '@/api/client';
import { normalizeBaseUrl } from '@/api/config';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

const respond = (status: number, body: unknown) =>
  jest.fn().mockResolvedValue({
    ok: status < 400,
    status,
    json: () => Promise.resolve(body),
  });

afterEach(() => {
  jest.useRealTimers();
});

test('normalizeBaseUrl adds the scheme and drops trailing slashes', () => {
  expect(normalizeBaseUrl(' 192.168.1.50:8000/ ')).toBe('http://192.168.1.50:8000');
  expect(normalizeBaseUrl('https://example.org')).toBe('https://example.org');
  expect(normalizeBaseUrl('   ')).toBe('');
});

test('formatErrorDetail reads the three FastAPI shapes', () => {
  expect(formatErrorDetail('Profil introuvable')).toBe('Profil introuvable');
  expect(formatErrorDetail([{ loc: ['body', 'amount_fiat'], msg: 'must be > 0' }])).toBe(
    'amount_fiat: must be > 0',
  );
  expect(formatErrorDetail({ message: 'changed', outstanding_eur: 3 })).toBe('changed');
  expect(formatErrorDetail(null)).toBeNull();
});

test('an HTTP error keeps the status and the raw detail', async () => {
  const detail = { message: 'changed', outstanding_eur: 3 };
  global.fetch = respond(409, { detail });

  const error = await apiGet('/api').catch((e) => e);

  expect(error).toBeInstanceOf(ApiError);
  expect(error).toMatchObject({ status: 409, detail, message: 'changed' });
});

test('apiForm sends strings and lets fetch set the content type', async () => {
  const fetchMock = respond(200, {});
  global.fetch = fetchMock;
  const append = jest.spyOn(FormData.prototype, 'append');

  await apiForm('/api/buy', { user_id: 1, amount_fiat: 12.5 });

  expect(append).toHaveBeenCalledWith('amount_fiat', '12.5');
  expect(fetchMock.mock.calls[0][1].headers).not.toHaveProperty('Content-Type');
});

test('an answer lost or unreadable halfway is an ApiError 0, like an unreachable server', async () => {
  const answer = (error: Error) =>
    jest.fn().mockResolvedValue({ ok: true, status: 200, json: () => Promise.reject(error) });

  global.fetch = answer(new TypeError('Network request failed'));
  await expect(apiGet('/api')).rejects.toMatchObject({
    name: 'ApiError',
    status: 0,
    message: 'The connection to the server was lost',
  });

  global.fetch = answer(new SyntaxError('JSON Parse error'));
  await expect(apiGet('/api')).rejects.toMatchObject({
    status: 0,
    message: 'Unexpected answer from the server',
  });
});

test('a wrong API key is explained', async () => {
  global.fetch = respond(403, { detail: 'Forbidden' });
  await expect(apiGet('/api')).rejects.toMatchObject({
    status: 403,
    message: expect.stringContaining('API key refused'),
  });
});

test('a server that never answers times out with status 0', async () => {
  jest.useFakeTimers();
  global.fetch = jest.fn(
    (_url, init) =>
      new Promise((_, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new Error('aborted')));
      }),
  ) as typeof fetch;

  const result = apiGet('/api').catch((e) => e);
  await jest.advanceTimersByTimeAsync(TIMEOUT_MS);

  expect(await result).toMatchObject({ status: 0, message: 'The server did not answer in time' });
});
