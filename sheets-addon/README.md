# EGX Prices for Google Sheets

Apps Script code for a Google Sheets add-on that wraps the public API at
https://stocks.one23.fyi.

```
=EGX("ABUK")                 price (a number)
=EGX("ABUK", "change_pct")   one field: price, name, change, change_pct, open, high,
                             low, volume, currency, delayed_minutes, updated
=EGX(A2:A20)                 a column of tickers gives a column of prices
=EGX(A2:A20, "name")         any field for a whole range
```

Unknown tickers show `N/A` inside a range and `#ERROR!` (with a message) when used alone.
Prices are about 15 minutes delayed. The optional API key is stored per user in
Extensions > EGX Prices > Set API key (anonymous use works with the lower limit).

## How it works
- One request per distinct ticker (`/EGX/<T>.json`, in parallel with `UrlFetchApp.fetchAll`),
  cached for 60 seconds in the script cache, so a sheet recalculating does not hit the API
  or the daily Apps Script fetch quota repeatedly. Errors are never cached.
- At most 300 tickers per formula.
- Keys are sent as `?key=` (the API redacts them in its logs).

## Develop and test
- Logic tests run in Node with fake Apps Script services: `node --test sheets-addon/test/*.test.js`
  (also run by CI).
- To try it for real, create a Google Sheet, open Extensions > Apps Script, paste `Code.gs`,
  and use the formulas above. The custom function needed no extra authorization prompt in a
  container-bound script.
- Not covered here: the Extensions menu (`createAddonMenu` only works in an installed add-on)
  and publishing to the Google Workspace Marketplace (add `addOns` metadata to
  `appsscript.json`, a logo, a privacy policy and terms URL, then submit for review).
