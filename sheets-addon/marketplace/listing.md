# Marketplace listing text

Name: EGX Prices
Category: Business Tools (or Finance, if offered)
Pricing: Free
Support email: contactus@one23.fyi
Home page: https://stocks.one23.fyi/
Privacy policy: https://stocks.one23.fyi/privacy
Terms of service: https://stocks.one23.fyi/terms
Support URL: https://stocks.one23.fyi/

## English

Short description (<= 200 chars):
Live Egyptian Exchange (EGX) stock prices in Google Sheets with a simple =EGX("ABUK") formula. Prices are about 15 minutes delayed.

Detailed description:
EGX Prices adds one custom function to Google Sheets so you can track Egyptian Exchange stocks without copying and pasting.

=EGX("ABUK")  returns the latest price
=EGX("ABUK", "change_pct")  returns one field: price, name, change, change_pct, open, high, low, volume, currency, delayed_minutes or updated
=EGX(A2:A20)  turns a column of tickers into a column of prices
=EGX(A2:A20, "name")  works for any field across a whole range

Good to know
- Prices are about 15 minutes delayed and meant for tracking, not for trading decisions.
- Results are cached for 60 seconds, so recalculating a sheet stays fast.
- Unknown tickers show N/A inside a range and an error message when used alone.
- Optional: add a free API key (from stocks.one23.fyi) in Extensions > EGX Prices > Set API key for a higher request limit. It works without a key.
- The add-on only sends the tickers in your formulas (and your optional key) to stocks.one23.fyi. It does not read or send any other cell in your spreadsheet.

Independent service, not affiliated with the Egyptian Exchange. Contact: contactus@one23.fyi

## Arabic

Short description:
أسعار أسهم البورصة المصرية (EGX) داخل جداول بيانات جوجل بدالة بسيطة =EGX("ABUK"). الأسعار متأخرة حوالي 15 دقيقة.

Detailed description:
الإضافة دي بتضيف دالة واحدة لجداول بيانات جوجل عشان تتابع أسهم البورصة المصرية من غير نسخ ولصق.

=EGX("ABUK")  آخر سعر
=EGX("ABUK", "change_pct")  حقل واحد: السعر، الاسم، التغير، نسبة التغير، الافتتاح، الأعلى، الأدنى، حجم التداول وغيرها
=EGX(A2:A20)  عمود رموز يطلع عمود أسعار
=EGX(A2:A20, "name")  أي حقل لمجموعة رموز كاملة

معلومات مهمة
- الأسعار متأخرة حوالي 15 دقيقة، ومناسبة للمتابعة وليس لقرارات التداول.
- النتائج بتتخزن 60 ثانية فالجدول يفضل سريع.
- الرمز غير المعروف بيظهر N/A داخل نطاق، ورسالة خطأ لو استخدمته لوحده.
- اختياري: ممكن تضيف مفتاح API مجاني من stocks.one23.fyi من القائمة الإضافات > EGX Prices > Set API key لحد طلبات أعلى. والإضافة تشتغل من غير مفتاح.
- الإضافة بترسل فقط الرموز اللي في المعادلات (ومفتاحك لو أضفته) إلى stocks.one23.fyi، ومبتقراش ولا بترسل أي خلايا تانية في الجدول.

خدمة مستقلة وغير تابعة للبورصة المصرية. للتواصل: contactus@one23.fyi
