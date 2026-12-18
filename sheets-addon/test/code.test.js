// Run with: node --test sheets-addon/test/*.test.js
const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '..', 'Code.gs'), 'utf8');

const QUOTE = { ticker: 'ABUK', name: 'Abou Kir', price: 68.9, change: 0.89, change_pct: 1.31,
  open: 68.01, high: 69.8, low: 68.01, volume: 916273, currency: 'EGP', delayed_minutes: 15,
  updated: '2026-12-18T08:00:00+00:00' };

function load({ responses = {}, key = '' } = {}) {
  const fetched = [];
  const cacheStore = {};
  const sandbox = {
    JSON, Object, Array, String, Error, encodeURIComponent,
    UrlFetchApp: {
      fetchAll(requests) {
        return requests.map((r) => {
          fetched.push(r.url);
          const ticker = decodeURIComponent(r.url.split('/EGX/')[1].split('.json')[0]);
          const hit = responses[ticker] || { code: 404, body: 'No Data Found' };
          return { getResponseCode: () => hit.code, getContentText: () => hit.body };
        });
      },
    },
    CacheService: { getScriptCache: () => ({
      get: (k) => cacheStore[k] || null,
      putAll: (o) => Object.assign(cacheStore, o),
    }) },
    PropertiesService: { getUserProperties: () => ({ getProperty: () => key }) },
  };
  vm.createContext(sandbox);
  vm.runInContext(source, sandbox);
  return { EGX: sandbox.EGX, fetched, sandbox };
}

// values built inside the vm sandbox have another realm's prototypes: compare as JSON
const plain = (v) => JSON.parse(JSON.stringify(v));

const ok = (q) => ({ code: 200, body: JSON.stringify(q) });

test('single ticker returns the price as a number in a 1x1 grid', () => {
  const { EGX } = load({ responses: { ABUK: ok(QUOTE) } });
  assert.deepStrictEqual(plain(EGX('abuk')), [[68.9]]);
});

test('a field can be chosen, case-insensitively', () => {
  const { EGX } = load({ responses: { ABUK: ok(QUOTE) } });
  assert.deepStrictEqual(plain(EGX('ABUK', 'Change_Pct')), [[1.31]]);
  assert.deepStrictEqual(plain(EGX('ABUK', 'name')), [['Abou Kir']]);
});

test('a range gives one row per input row and unknown tickers show N/A', () => {
  const { EGX } = load({ responses: { ABUK: ok(QUOTE) } });
  assert.deepStrictEqual(plain(EGX([['ABUK'], [''], ['NOPE'], ['bad ticker']])), [[68.9], [''], ['N/A'], ['N/A']]);
});

test('duplicates are fetched once and the key is sent when set', () => {
  const key = 'egx_' + 'a'.repeat(32);
  const { EGX, fetched } = load({ responses: { ABUK: ok(QUOTE) }, key });
  EGX([['ABUK'], ['abuk'], ['ABUK']]);
  assert.strictEqual(fetched.length, 1);
  assert.strictEqual(fetched[0], `https://stocks.one23.fyi/EGX/ABUK.json?key=${key}`);
});

test('no key means no query string', () => {
  const { EGX, fetched } = load({ responses: { ABUK: ok(QUOTE) } });
  EGX('ABUK');
  assert.strictEqual(fetched[0], 'https://stocks.one23.fyi/EGX/ABUK.json');
});

test('quotes are cached: a second call makes no request', () => {
  const { EGX, fetched } = load({ responses: { ABUK: ok(QUOTE) } });
  EGX('ABUK'); EGX('ABUK', 'name');
  assert.strictEqual(fetched.length, 1);
});

test('errors are not cached', () => {
  const { EGX, fetched } = load();
  assert.throws(() => EGX('NOPE'), /No data for NOPE/);
  assert.throws(() => EGX('NOPE'), /No data for NOPE/);
  assert.strictEqual(fetched.length, 2);
});

test('single invalid inputs raise readable errors', () => {
  const { EGX } = load();
  assert.throws(() => EGX('ABUK', 'colour'), /Unknown field "colour"/);
  assert.throws(() => EGX('a b'), /Invalid ticker/);
});

test('401 and 429 and 5xx are errors even inside a range', () => {
  for (const [code, re] of [[401, /Invalid or revoked API key/], [429, /Rate limit/], [503, /unavailable \(HTTP 503\)/]]) {
    const { EGX } = load({ responses: { ABUK: { code, body: '' } } });
    assert.throws(() => EGX([['ABUK'], ['ORWE']]), re);
  }
});

test('empty input gives an empty cell and too many tickers is refused', () => {
  const { EGX } = load();
  assert.deepStrictEqual(plain(EGX('')), [['']]);
  const many = Array.from({ length: 301 }, (_, i) => ['T' + i]);
  assert.throws(() => EGX(many), /Too many tickers/);
});

test('null and missing values become empty cells', () => {
  const { EGX } = load({ responses: { ABUK: ok({ ...QUOTE, open: null }) } });
  assert.deepStrictEqual(plain(EGX('ABUK', 'open')), [['']]);
});
