/**
 * EGX Prices: Egyptian Exchange stock prices in Google Sheets.
 *
 *   =EGX("ABUK")                 price
 *   =EGX("ABUK", "change_pct")   one field
 *   =EGX(A2:A20)                 a column of tickers -> a column of prices
 *   =EGX(A2:A20, "name")         any field for a whole range
 *
 * Data comes from https://stocks.one23.fyi (about 15 minutes delayed). An API key
 * is optional: Extensions > EGX Prices > Set API key.
 */

var API_BASE = 'https://stocks.one23.fyi/EGX/';
var CACHE_SECONDS = 60;
var KEY_PROPERTY = 'EGX_API_KEY';
var FIELDS = ['ticker', 'name', 'price', 'change', 'change_pct', 'open', 'high', 'low',
              'volume', 'currency', 'delayed_minutes', 'updated'];
var MAX_TICKERS = 300;

/**
 * Stock price from the Egyptian Exchange.
 *
 * @param {string|Array<Array<string>>} ticker A ticker such as "ABUK", or a range of tickers.
 * @param {string} field Optional: price (default), name, change, change_pct, open, high, low,
 *     volume, currency, delayed_minutes, updated.
 * @return The value, or a column/row of values matching the range.
 * @customfunction
 */
function EGX(ticker, field) {
  var wanted = normalizeField_(field);
  var grid = toGrid_(ticker);
  var tickers = uniqueTickers_(grid);
  if (tickers.length > MAX_TICKERS) throw new Error('Too many tickers (maximum ' + MAX_TICKERS + ').');

  var quotes = tickers.length ? getQuotes_(tickers) : {};
  var single = grid.length === 1 && grid[0].length === 1;

  return grid.map(function (row) {
    return row.map(function (cell) {
      var t = cleanTicker_(cell);
      if (!t) return '';
      if (t.charAt(0) === '!') {
        if (single) throw new Error('Invalid ticker "' + t.slice(1) + '".');
        return 'N/A';
      }
      var q = quotes[t];
      if (q.error) {
        if (single || q.fatal) throw new Error(q.error);
        return 'N/A';
      }
      var value = q.data[wanted];
      return value === null || value === undefined ? '' : value;
    });
  });
}

/** Adds the menu (editor add-on and bound script). */
function onOpen() {
  SpreadsheetApp.getUi().createAddonMenu()
    .addItem('Set API key…', 'setApiKey')
    .addItem('Remove API key', 'clearApiKey')
    .addItem('About', 'showAbout')
    .addToUi();
}

function onInstall() { onOpen(); }

function setApiKey() {
  var ui = SpreadsheetApp.getUi();
  var res = ui.prompt('EGX Prices: API key',
    'Paste your API key from stocks.one23.fyi/account (starts with egx_). ' +
    'Leave it empty to keep using the free anonymous limit.', ui.ButtonSet.OK_CANCEL);
  if (res.getSelectedButton() !== ui.Button.OK) return;
  var key = res.getResponseText().trim();
  if (!key) { clearApiKey(); return; }
  if (!/^egx_[A-Za-z0-9_-]{32}$/.test(key)) {
    ui.alert('That does not look like an EGX API key (it starts with egx_ and is 36 characters).');
    return;
  }
  PropertiesService.getUserProperties().setProperty(KEY_PROPERTY, key);
  ui.alert('API key saved. Formulas refresh within a minute.');
}

function clearApiKey() {
  PropertiesService.getUserProperties().deleteProperty(KEY_PROPERTY);
  SpreadsheetApp.getUi().alert('API key removed.');
}

function showAbout() {
  SpreadsheetApp.getUi().alert('EGX Prices',
    'Egyptian Exchange prices, about 15 minutes delayed. For general information only; ' +
    'not investment advice.\nhttps://stocks.one23.fyi', SpreadsheetApp.getUi().ButtonSet.OK);
}

// ---------------------------------------------------------------- helpers

function normalizeField_(field) {
  var f = (field === undefined || field === null || field === '') ? 'price' : String(field).trim().toLowerCase();
  if (FIELDS.indexOf(f) === -1) {
    throw new Error('Unknown field "' + f + '". Use one of: ' + FIELDS.join(', ') + '.');
  }
  return f;
}

function toGrid_(value) {
  if (Array.isArray(value)) {
    return value.map(function (row) { return Array.isArray(row) ? row : [row]; });
  }
  return [[value]];
}

function cleanTicker_(cell) {
  var t = (cell === undefined || cell === null) ? '' : String(cell).trim().toUpperCase();
  return /^[A-Z0-9]{1,12}$/.test(t) ? t : (t ? '!' + t : '');
}

function uniqueTickers_(grid) {
  var seen = {}, list = [];
  grid.forEach(function (row) {
    row.forEach(function (cell) {
      var t = cleanTicker_(cell);
      if (t && t.charAt(0) !== '!' && !seen[t]) { seen[t] = true; list.push(t); }
    });
  });
  return list;
}

function getApiKey_() {
  try {
    return PropertiesService.getUserProperties().getProperty(KEY_PROPERTY) || '';
  } catch (e) {
    return '';
  }
}

/** Quotes for the tickers: {TICKER: {data} | {error, fatal}}; cached for CACHE_SECONDS. */
function getQuotes_(tickers) {
  var cache = CacheService.getScriptCache();
  var result = {};
  var missing = [];

  tickers.forEach(function (t) {
    var hit = cache.get('q:' + t);
    if (hit) { result[t] = JSON.parse(hit); } else { missing.push(t); }
  });

  if (missing.length) {
    var key = getApiKey_();
    var suffix = key ? '?key=' + encodeURIComponent(key) : '';
    var requests = missing.map(function (t) {
      return { url: API_BASE + encodeURIComponent(t) + '.json' + suffix, muteHttpExceptions: true };
    });
    var responses = UrlFetchApp.fetchAll(requests);
    var toCache = {};

    missing.forEach(function (t, i) {
      var code = responses[i].getResponseCode();
      var q;
      if (code === 200) {
        q = { data: JSON.parse(responses[i].getContentText()) };
        toCache['q:' + t] = JSON.stringify(q);
      } else if (code === 404) {
        q = { error: 'No data for ' + t };
      } else if (code === 401) {
        q = { error: 'Invalid or revoked API key. Fix it in Extensions > EGX Prices > Set API key.', fatal: true };
      } else if (code === 429) {
        q = { error: 'Rate limit reached; try again in a few minutes.', fatal: true };
      } else {
        q = { error: 'The price service is unavailable (HTTP ' + code + ').', fatal: true };
      }
      result[t] = q;
    });
    if (Object.keys(toCache).length) cache.putAll(toCache, CACHE_SECONDS);
  }
  return result;
}
