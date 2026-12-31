# PS5 Pro Stock Alerts (GitHub Actions + ntfy)

Automated PS5 Pro restock checker that runs on GitHub Actions every 5 minutes and sends instant push notifications to your phone via [ntfy](https://ntfy.sh).

## What It Monitors

- **PlayStation Direct** — Direct official product API (`stockLevelStatus`, price)
- **GameStop** — Direct product page `schema.org` JSON-LD offers (New condition)
- **Walmart** — Direct product page `schema.org` JSON-LD offers (New condition, price-filtered to ignore scalpers)
- **NowInStock.net** — Covers **Amazon** (`B0DGY63Z2H`, `B0FTMY4YZ2`), **Best Buy** (`CFI-7119`), **Walmart**, **Newegg**, and **Sam's Club**

> **Note on Target & Best Buy direct checks:** Target's API (`HTTP 435`) and Best Buy's product page (timeout) block direct requests from cloud datacenter IPs like GitHub Actions runners. Best Buy is covered via NowInStock.net above. For Target, bookmark the product page directly: [Target PS5 Pro](https://www.target.com/p/playstation-5-pro-console/-/A-93620188).

## Quick Setup

### 1. Pick a private `ntfy` topic name
On `ntfy.sh`, anyone who knows a topic name can subscribe to it — so use a random, unguessable name, e.g.:

```bash
python3 -c "import secrets; print('ps5pro-' + secrets.token_hex(8))"
```

### 2. Subscribe in the ntfy app
1. Install **ntfy** on iOS or Android (or open `https://ntfy.sh/app`).
2. Tap **+** and subscribe to your private topic name.

### 3. Add the GitHub Secret
1. Open your repository on GitHub → **Settings** → **Secrets and variables** → **Actions**.
2. Click **New repository secret**.
3. Name: `NTFY_TOPIC`
4. Value: your private topic name from step 1.

*(Optional)* If you use a self-hosted ntfy server or need auth, you can also set:
- Repository **Variable** `NTFY_SERVER` (default: `https://ntfy.sh`)
- Repository **Secret** `NTFY_TOKEN` (if your server requires a bearer token)
- Repository **Variable** `MAX_PRICE` (default: `950`, filters out scalper listings above MSRP + buffer)
- Repository **Variable** `ALERT_COOLDOWN_MINUTES` (default: `30`, avoids repeat pings during the same drop)

### 4. Send a test alert
1. Go to the **Actions** tab → **Check PS5 Pro Stock**.
2. Click **Run workflow**.
3. Check **Send a test notification to your ntfy topic** and click **Run workflow**.
4. You should get a push notification on your phone within ~15 seconds.

## Running Locally

```bash
# Dry run (no notifications sent)
python3 check_stock.py --dry-run

# Send a test notification
NTFY_TOPIC=your-secret-topic python3 check_stock.py --test-ntfy
```

## Notes

- **Zero dependencies:** Uses only the Python 3 standard library.
- **No commit spam:** Alert deduplication state is stored in GitHub Actions cache (`actions/cache`).
- **GitHub Actions cron timing:** `*/5 * * * *` is the fastest schedule GitHub Actions supports, though GitHub may delay scheduled runs by several minutes during peak load.
