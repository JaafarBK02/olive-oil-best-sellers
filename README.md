# Olive oil best sellers

Every night, GitHub collects US best sellers from Amazon and TikTok Shop, both for olive oil itself and for the bottles and dispensers it goes in.

- `REPORT.md`: the top 10 of each list, with what moved up, down or is new, plus any ceramic products
- `data/YYYY-MM-DD.csv`: every product collected that day (opens in Excel or Google Sheets). If two scheduled runs land on one date, the second file has its time in the name.

## Setup

1. Create a free account at https://apify.com. No card is needed.
2. In Apify, open **Settings > API & Integrations** and copy your API token.
3. In this GitHub repository, open **Settings > Secrets and variables > Actions > New repository secret**. Name it `APIFY_TOKEN` and paste the token as the value.
4. Open **Actions > Daily best sellers > Run workflow** for the first run.

After that it runs every night at 11 p.m. Pacific time. GitHub can start scheduled runs many hours late; `collected_at` in each file shows the real time. To change the time zone, edit it in both `.github/workflows/daily.yml` and `config.json`.

## Reading the numbers

- **Amazon** gives a rank, not units sold.
- **TikTok Shop** gives units sold in total. `sold_per_day` is the change since the previous file, scaled to 24 hours using the real time between the two. Files from December 27 to 29, 2026 did not scale it, so ignore that column there.
- TikTok's list is a keyword search sorted by best selling, not an official chart.
- The ceramic list takes TikTok's 15 closest matches for "ceramic olive oil bottle", then ranks those by units sold. Some may not be ceramic; the `ceramic` column shows which titles say so.
- **Ceramic** is flagged from words in the product title, such as ceramic or stoneware. A ceramic product whose title does not say so is missed.

## Cost

The defaults collect up to 90 products a day, about $5.40 a month at the prices listed in December 2026. Apify's free plan includes $5 a month. That is not enough for the full month. On that plan, collection pauses if the credit runs out. Extra manual runs use the same credit.

`max_cost_per_source_usd` in `config.json` caps each source on each run.

## Changing what is collected

Edit `config.json`: the Amazon Best Sellers page address, the TikTok search words or the number of products (the TikTok collector covers the US only). If you rename a source, its comparison with earlier days starts over.

## If a run fails

GitHub marks the run red, and the reason is in the run's log and in `REPORT.md`. Data from the sources that worked is still saved. The two collectors are made by independent developers on Apify, so one may occasionally stop working. They are set at the top of `collect.py`.

Amazon and TikTok restrict automated collection in their terms. Check them before using this data commercially.
