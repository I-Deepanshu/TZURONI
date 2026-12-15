import { Actor, log } from 'apify';
import { gotScraping } from 'got-scraping';
import puppeteer from 'puppeteer';

await Actor.init();

const input = await Actor.getInput() ?? {};
const {
    tickers = [],
    days = 10,
    sources = ['lihkg', 'moomoo'],
    maxThreadsPerTicker = 8,
} = input;

const cutoff = Math.floor(Date.now() / 1000) - days * 86400;
// Datacenter proxy (the free plan's group). RESIDENTIAL is paid-only and its
// HTTP/2 handshake was failing against LIHKG, so HTTP/1.1 is forced below.
const proxyConfiguration = await Actor.createProxyConfiguration();
const out = [];

const fetchOnce = (url, proxyUrl) => gotScraping({
    url,
    responseType: 'json',
    proxyUrl,
    http2: false,                       // LIHKG + proxy => HTTP2WRAPPER_NOSETTINGS
    headers: { referer: 'https://lihkg.com/', accept: 'application/json' },
    timeout: { request: 30000 },
    retry: { limit: 2 },
    throwHttpErrors: false,
});

/** Never throws: a dead page must not abort the whole run. Falls back to a
 *  direct connection if the proxied attempt fails. */
const getJson = async (url) => {
    for (const useProxy of [true, false]) {
        try {
            const proxyUrl = useProxy && proxyConfiguration
                ? await proxyConfiguration.newUrl() : undefined;
            const res = await fetchOnce(url, proxyUrl);
            if (res.statusCode === 200 && res.body) return res.body;
            log.warning(`${url} -> HTTP ${res.statusCode}${useProxy ? ' (proxied)' : ''}`);
        } catch (e) {
            log.warning(`${url} failed${useProxy ? ' (proxied)' : ''}: ${e.message}`);
        }
    }
    return null;
};

// ---------------------------------------------------------------- LIHKG
async function scrapeLihkg() {
    const threads = new Map();                       // thread_id -> ticker
    for (const t of tickers) {
        for (const kw of (t.keywords ?? []).slice(0, 2)) {
            const url = 'https://lihkg.com/api_v2/thread/search?'
                + new URLSearchParams({ q: kw, page: '1', count: '30',
                    sort: 'desc_reply_time', order: 'desc', type: 'thread' });
            const j = await getJson(url);
            const items = j?.response?.items ?? [];
            log.info(`LIHKG search "${kw}" (${t.ticker}) -> ${items.length} threads`);
            for (const th of items) {
                if ((th.last_reply_time ?? 0) < cutoff) continue;
                if (!threads.has(th.thread_id) && threads.size < tickers.length * maxThreadsPerTicker) {
                    threads.set(th.thread_id, { ticker: t.ticker, totalPage: th.total_page ?? 1 });
                }
            }
        }
    }
    log.info(`LIHKG: ${threads.size} active threads in last ${days}d`);

    for (const [tid, meta] of threads) {
        const last = Math.max(1, meta.totalPage);
        for (const pg of new Set([last, Math.max(1, last - 1)])) {
            const j = await getJson(`https://lihkg.com/api_v2/thread/${tid}/page/${pg}?order=reply_time`);
            for (const p of (j?.response?.item_data ?? [])) {
                if ((p.reply_time ?? 0) < cutoff) continue;
                const text = (p.msg ?? '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
                if (!text) continue;
                out.push({
                    ticker: meta.ticker, source: 'lihkg',
                    ts_utc: new Date(p.reply_time * 1000).toISOString(),
                    text,
                    likes: p.like_count ?? 0, dislikes: p.dislike_count ?? 0, replies: 0,
                    author: p.user_nickname ?? null,
                    author_weight: p.user?.level ?? 0,   // LIHKG has no followers; level is the proxy
                    url: `https://lihkg.com/thread/${tid}`,
                });
            }
        }
    }
    log.info(`LIHKG: collected ${out.length} posts`);
}

// ---------------------------------------------------------------- Futu / Moomoo
async function scrapeMoomoo() {
    const browser = await puppeteer.launch({
        headless: true,
        args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'],
    });
    const before = out.length;
    for (const t of tickers) {
        const url = `https://www.moomoo.com/stock/${t.code}-HK/comments`;
        const page = await browser.newPage();
        try {
            await page.setUserAgent('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                + '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36');
            await page.goto(url, { waitUntil: 'networkidle2', timeout: 70000 });
            await page.waitForSelector('[class*="comment"],[class*="feed"],[class*="post"]',
                { timeout: 30000 }).catch(() => log.warning(`${t.ticker}: no comment selector`));
            for (let i = 0; i < 4; i++) {
                await page.evaluate(() => window.scrollBy(0, document.body.scrollHeight));
                await new Promise((r) => setTimeout(r, 1500));
            }
            const items = await page.evaluate(() => {
                const sel = '[class*="comment-item"],[class*="feed-item"],[class*="post-item"],'
                    + '[class*="CommentItem"],[class*="dynamic-item"],article';
                const seen = new Set(); const res = [];
                document.querySelectorAll(sel).forEach((n) => {
                    const text = (n.innerText || '').replace(/\s+/g, ' ').trim();
                    if (text.length < 8 || text.length > 2000 || seen.has(text)) return;
                    seen.add(text);
                    const dt = n.querySelector('[datetime]');
                    const nums = (n.innerText.match(/\d+/g) || []).map(Number);
                    res.push({
                        text,
                        datetime_attr: dt ? dt.getAttribute('datetime') : '',
                        engagement: nums.length ? Math.max(...nums.slice(-3)) : 0,
                    });
                });
                return res;
            });
            log.info(`Moomoo ${t.ticker}: ${items.length} comments`);
            for (const it of items) {
                const ts = it.datetime_attr ? new Date(it.datetime_attr) : new Date();
                if (Number.isNaN(ts.getTime()) || ts.getTime() / 1000 < cutoff) continue;
                out.push({
                    ticker: t.ticker, source: 'moomoo', ts_utc: ts.toISOString(),
                    text: it.text, likes: it.engagement ?? 0, dislikes: 0, replies: 0,
                    author: null, author_weight: 0, url,
                });
            }
        } catch (e) {
            log.warning(`Moomoo ${t.ticker} failed: ${e.message}`);
        } finally {
            await page.close().catch(() => {});
        }
    }
    await browser.close().catch(() => {});
    log.info(`Moomoo: collected ${out.length - before} comments`);
}

if (sources.includes('lihkg')) await scrapeLihkg();
if (sources.includes('moomoo')) await scrapeMoomoo();

log.info(`TOTAL ${out.length} posts across ${new Set(out.map((o) => o.source)).size} sources`);
await Actor.pushData(out);
await Actor.exit();
