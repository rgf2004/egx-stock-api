# OAuth verification notes (EGX Prices)

## Scope justifications (paste into the verification form)

**https://www.googleapis.com/auth/script.external_request**
EGX Prices provides one custom function, `=EGX("ABUK")`. To return a price, the function calls our own public API at https://stocks.one23.fyi/EGX/ with the ticker symbols written in the user's formulas, and, if the user chose to set one, their optional API key. This is the only network destination. No other spreadsheet data is sent. Without this scope the function cannot fetch prices.

**https://www.googleapis.com/auth/script.container.ui**
The add-on adds a small menu (Extensions > EGX Prices) with three items: Set API key, Remove API key and About. It uses simple prompt and alert dialogs to enter or remove the optional API key and to show the version and support link. No sidebar or other UI is created.

**https://www.googleapis.com/auth/spreadsheets.currentonly** (non-sensitive)
Lets the add-on run in the spreadsheet where the user installed it. The add-on does not read cell contents other than the arguments passed to `=EGX()`.

## Demo video plan (about 2 minutes, unlisted YouTube)
1. Show the Marketplace listing or the add-on install, and the consent screen with the app name EGX Prices.
2. Open a blank sheet, type `=EGX("ABUK")`, show the price; then `=EGX(A2:A6)` on a column of tickers, and `=EGX("ABUK","change_pct")`.
3. Open Extensions > EGX Prices > Set API key (shows script.container.ui use), then About.
4. Show https://stocks.one23.fyi/privacy and https://stocks.one23.fyi/terms.
5. Say aloud: the only data sent is the ticker text in formulas and the optional API key, to stocks.one23.fyi.

## Status (2026-12-18)
- Test install in the demo spreadsheet works (menu + prices).
- Consent screen is External / Testing. Publishing status must be moved to production before verification.
