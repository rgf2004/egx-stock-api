import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import pytest  # noqa: E402

import app as appmod  # noqa: E402


TV_QUOTE = {
    "name": "Abou Kir Fertilizers & Chemical Industries Co.",
    "price": 68.0,
    "change": -0.5,
    "change_pct": -0.73,
    "open": 68.5,
    "high": 68.9,
    "low": 67.75,
    "volume": 867313,
    "currency": "EGP",
    "delayed_minutes": 15,
}


@pytest.fixture
def client(monkeypatch):
    calls = []

    def fake_fetch(symbol):
        calls.append(symbol)
        return 77.456 if symbol == "ABUK.CA" else None

    monkeypatch.setattr(appmod, "fetch_stock_data_with_suffix", fake_fetch)
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: None)
    monkeypatch.setattr(appmod, "find_cairo_ticker_via_yf_search", lambda q: None)
    appmod.cache.clear()
    listing = [{"ticker": "ABUK", "name": "Abou Kir Fertilizers"}, {"ticker": "ORWE", "name": "Oriental Weavers"}]
    arabic = {"ABUK": "ابوقير للاسمدة", "ORWE": "Oriental Weavers"}  # ORWE: no Arabic name upstream
    monkeypatch.setattr(appmod, "fetch_tradingview_listing", lambda lang="en": [
        {"ticker": r["ticker"], "name": arabic[r["ticker"]] if lang == "ar" else r["name"]} for r in listing])
    appmod._listing.update(stocks=None, expires=0.0)
    c = appmod.app.test_client()
    c.calls = calls
    return c


def test_valid_ticker_returns_rounded_price(client):
    r = client.get("/EGX/abuk")
    assert r.status_code == 200
    assert r.get_data(as_text=True) == "77.46"


def test_unknown_ticker_is_404_and_cached(client):
    assert client.get("/EGX/KORA").status_code == 404
    assert client.get("/EGX/KORA").status_code == 404
    assert client.calls == ["KORA.CA"]  # second call served from the cache


@pytest.mark.parametrize("bad", ["A" * 13, "AB-CD", "AB.CD", "AB%20CD", "a_b", "%00"])
def test_invalid_ticker_never_reaches_upstream(client, bad):
    r = client.get("/EGX/" + bad)
    assert r.status_code == 404
    assert client.calls == []


def test_tradingview_price_preferred_over_yahoo(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: dict(TV_QUOTE, price=128.22))
    r = client.get("/EGX/COMI")
    assert r.get_data(as_text=True) == "128.22"
    assert client.calls == []  # Yahoo not consulted


def test_falls_back_to_yahoo_when_tradingview_fails(client):
    r = client.get("/EGX/ABUK")
    assert r.get_data(as_text=True) == "77.46"
    assert client.calls == ["ABUK.CA"]


def test_sitemap_lists_home(client):
    r = client.get("/sitemap.xml")
    assert r.status_code == 200
    assert r.mimetype == "application/xml"
    assert "<loc>https://stocks.one23.fyi/</loc>" in r.get_data(as_text=True)


def test_home_page_has_disclaimer_and_terms(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "إخلاء مسؤولية" in html
    assert "شروط الخدمة" in html
    assert "15 دقيقة" in html


def test_plain_text_price_format_unchanged(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: dict(TV_QUOTE))
    r = client.get("/EGX/ABUK")
    assert r.get_data(as_text=True) == "68.0"
    assert r.mimetype == "text/html"


def test_json_quote_has_all_fields(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: dict(TV_QUOTE))
    r = client.get("/EGX/abuk.json")
    assert r.status_code == 200
    body = r.get_json()
    assert list(body) == list(appmod.QUOTE_FIELDS)
    assert body["ticker"] == "ABUK"
    assert body["price"] == 68.0 and body["change_pct"] == -0.73
    assert body["delayed_minutes"] == 15
    assert body["updated"].endswith("+00:00")


def test_json_fallback_has_price_and_nulls(client):
    body = client.get("/EGX/ABUK.json").get_json()  # Yahoo fallback only
    assert body["price"] == 77.46
    assert body["name"] is None and body["volume"] is None
    assert body["delayed_minutes"] is None


def test_json_unknown_ticker_is_404(client):
    r = client.get("/EGX/KORA.json")
    assert r.status_code == 404
    assert r.get_json() == {"error": "No Data Found"}


@pytest.mark.parametrize("bad", ["A" * 13 + ".json", "AB-CD.json", "a_b.json"])
def test_json_invalid_ticker_never_reaches_upstream(client, bad):
    assert client.get("/EGX/" + bad).status_code == 404
    assert client.calls == []


def test_field_endpoint_returns_plain_text(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: dict(TV_QUOTE))
    assert client.get("/EGX/ABUK/change_pct").get_data(as_text=True) == "-0.73"
    assert client.get("/EGX/ABUK/volume").get_data(as_text=True) == "867313"


def test_field_endpoint_rejects_unknown_field_and_null_value(client):
    assert client.get("/EGX/ABUK/nope").status_code == 404
    assert client.get("/EGX/ABUK/volume").status_code == 404  # Yahoo fallback: null
    assert client.calls == ["ABUK.CA"]


def test_plain_json_and_field_share_one_upstream_call(client, monkeypatch):
    calls = []
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: calls.append(t) or dict(TV_QUOTE))
    client.get("/EGX/ABUK")
    client.get("/EGX/ABUK.json")
    client.get("/EGX/ABUK/high")
    assert calls == ["ABUK"]


def test_home_page_documents_json_and_field_endpoints(client):
    html = client.get("/").get_data(as_text=True)
    assert "/EGX/ABUK.json" in html
    assert "/EGX/ABUK/change_pct" in html


def test_health_is_ok_and_never_calls_upstream(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.get_json() == {"status": "ok"}
    assert client.calls == []


def test_status_reflects_the_source_that_answered(client, monkeypatch):
    import status
    status.reset()
    assert client.get("/status").get_json()["status"] == "unknown"
    client.get("/EGX/ABUK")  # fixture: TradingView misses, Yahoo answers
    data = client.get("/status").get_json()
    assert data["status"] == "degraded" and data["last_fallback_used"]
    appmod.cache.clear()
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: {
        "name": t, "price": 5.0, "change": 0, "change_pct": 0, "open": 1, "high": 1,
        "low": 1, "volume": 1, "currency": "EGP", "delayed_minutes": 15})
    client.get("/EGX/ABUK")
    data = client.get("/status").get_json()
    assert data["status"] == "ok" and data["last_tradingview_ok"]
    assert len(client.calls) == 1  # /status itself made no upstream call


def test_home_links_to_status(client):
    assert 'href="/status"' in client.get("/").get_data(as_text=True)


PAGE_QUOTE = {"name": "Abou Kir", "price": 85.5, "change": 1.0, "change_pct": 1.18, "open": 84.0,
            "high": 86.0, "low": 83.5, "volume": 1000, "currency": "EGP", "delayed_minutes": 15}


def test_stock_page_shows_price_formulas_and_seo_tags(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: dict(PAGE_QUOTE))
    r = client.get("/stocks/ABUK")
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "85.5" in html and "Abou Kir Fertilizers" in html
    assert '=IMPORTDATA("https://stocks.one23.fyi/EGX/ABUK")' in html
    assert '=WEBSERVICE("https://stocks.one23.fyi/EGX/ABUK")' in html
    assert '<link rel="canonical" href="https://stocks.one23.fyi/stocks/ABUK">' in html
    assert "BreadcrumbList" in html and 'name="robots" content="noindex"' not in html


def test_stock_page_lowercase_redirects_to_uppercase(client):
    r = client.get("/stocks/abuk")
    assert r.status_code == 301 and r.headers["Location"].endswith("/stocks/ABUK")


def test_unknown_or_invalid_ticker_is_404_without_upstream_quote_calls(client):
    assert client.get("/stocks/NOPE").status_code == 404
    assert client.get("/stocks/bad-ticker!").status_code == 404
    assert client.calls == []


def test_stock_page_without_a_quote_still_renders(client):
    client.get("/EGX/NOPE")  # warm nothing; fixture's TradingView returns None, Yahoo only knows ABUK.CA
    r = client.get("/stocks/ORWE")
    assert r.status_code == 200 and "لا يوجد سعر متاح" in r.get_data(as_text=True)


def test_stock_pages_are_503_when_the_list_is_unavailable(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_listing", lambda lang="en": None)
    assert client.get("/stocks/ABUK").status_code == 503
    assert client.get("/stocks").status_code == 503


def test_stock_index_lists_all_tickers(client):
    html = client.get("/stocks").get_data(as_text=True)
    assert 'href="/stocks/ABUK"' in html and 'href="/stocks/ORWE"' in html


def test_sitemap_lists_stock_pages(client):
    xml = client.get("/sitemap.xml").get_data(as_text=True)
    for path in ("/", "/stocks", "/stocks/ABUK", "/stocks/ORWE"):
        assert f"<loc>https://stocks.one23.fyi{path}</loc>" in xml


def test_listing_is_cached_and_failures_are_not(client, monkeypatch):
    calls = []

    def listing(lang="en"):
        if lang == "en":
            calls.append(1)
        return None if len(calls) == 1 else [{"ticker": "ABUK", "name": "A"}]

    monkeypatch.setattr(appmod, "fetch_tradingview_listing", listing)
    appmod._listing.update(stocks=None, expires=0.0)
    assert client.get("/stocks").status_code == 503   # failure, not cached
    assert client.get("/stocks").status_code == 200   # retried and cached
    client.get("/stocks"); client.get("/sitemap.xml")
    assert len(calls) == 2


def test_home_links_to_stock_index(client):
    assert 'href="/stocks"' in client.get("/").get_data(as_text=True)


@pytest.mark.parametrize("pct,change,css,text", [
    (2.41, 4.8, "price-up", "+4.80 (+2.41%)"),
    (-2.41, -5.0, "price-down", "-5.00 (-2.41%)"),
    (0, 0, "price-flat", "+0.00 (+0.00%)"),
])
def test_stock_page_shows_signed_colored_change(client, monkeypatch, pct, change, css, text):
    quote = dict(PAGE_QUOTE, change=change, change_pct=pct)
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: dict(quote))
    html = client.get("/stocks/ABUK").get_data(as_text=True)
    assert f'class="price {css}"' in html and text in html


def test_old_stock_url_redirects_to_new_one(client):
    r = client.get("/stock/abuk")
    assert r.status_code == 301 and r.headers["Location"].endswith("/stocks/ABUK")
    assert client.get("/stock/bad-ticker!").status_code == 404


@pytest.mark.parametrize("path", ["/EGX", "/EGX/"])
def test_egx_root_redirects_to_the_index(client, path):
    r = client.get(path)
    assert r.status_code == 301 and r.headers["Location"].endswith("/stocks")
    assert client.calls == []


def test_index_has_one_row_per_stock_with_arabic_names_and_filter(client):
    html = client.get("/stocks").get_data(as_text=True)
    assert html.count("<tr data-search=") == 2
    assert "ابوقير للاسمدة" in html and "Abou Kir Fertilizers" in html   # Arabic first, English secondary
    assert "Oriental Weavers" in html                                    # English fallback
    assert 'id="stock-filter"' in html and 'data-search="abuk ابوقير للاسمدة abou kir fertilizers"' in html


def test_stock_page_uses_arabic_name_and_has_back_link(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_quote", lambda t: dict(PAGE_QUOTE))
    html = client.get("/stocks/ABUK").get_data(as_text=True)
    assert "سعر سهم ابوقير للاسمدة" in html and "Abou Kir Fertilizers" in html
    assert '<a class="back-link" href="/stocks">' in html
    assert 'class="all-stocks"' in html
    fallback = client.get("/stocks/ORWE").get_data(as_text=True)
    assert "سعر سهم ORWE" in fallback  # no Arabic name: ticker in the heading


def test_arabic_names_failure_falls_back_to_english(client, monkeypatch):
    monkeypatch.setattr(appmod, "fetch_tradingview_listing",
                        lambda lang="en": [{"ticker": "ABUK", "name": "Abou Kir"}] if lang == "en" else None)
    appmod._listing.update(stocks=None, expires=0.0)
    html = client.get("/stocks").get_data(as_text=True)
    assert client.get("/stocks").status_code == 200 and "Abou Kir" in html


@pytest.mark.parametrize("path,needle", [("/privacy", "سياسة الخصوصية"), ("/terms", "شروط الاستخدام")])
def test_legal_pages_render_with_contact_and_seo(client, path, needle):
    r = client.get(path)
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and needle in html
    assert "mailto:contactus@stocks.one23.fyi" in html
    assert f'<link rel="canonical" href="https://stocks.one23.fyi{path}">' in html
    assert 'name="robots" content="noindex"' not in html and 'lang="en"' in html


def test_legal_pages_are_linked_and_in_the_sitemap(client):
    for page in ("/", "/stocks"):
        html = client.get(page).get_data(as_text=True)
        assert 'href="/privacy"' in html and 'href="/terms"' in html
    xml = client.get("/sitemap.xml").get_data(as_text=True)
    assert "<loc>https://stocks.one23.fyi/privacy</loc>" in xml and "<loc>https://stocks.one23.fyi/terms</loc>" in xml


def test_privacy_never_claims_to_store_keys_or_plain_passwords(client):
    html = client.get("/privacy").get_data(as_text=True)
    assert "لا نحفظ المفتاح نفسه" in html and "never stored" in html
