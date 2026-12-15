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
    boardPages = 3,
    maxGeneralThreads = 20,
    reqDelayMs = 2000,
} = input;

const cutoff = Math.floor(Date.now() / 1000) - days * 86400;
const LIHKG_FINANCE_CAT = 15;   // 財經台
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    + '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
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

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Never throws: a dead page must not abort the whole run. Rotates the proxy on
 *  429 and backs off, because LIHKG rate-limits a burst of thread-page reads. */
const getJson = async (url) => {
    for (let attempt = 0; attempt < 5; attempt++) {
        const useProxy = attempt % 2 === 0;   // alternate proxy / direct
        try {
            const proxyUrl = useProxy && proxyConfiguration
                ? await proxyConfiguration.newUrl() : undefined;
            const res = await fetchOnce(url, proxyUrl);
            if (res.statusCode === 200 && res.body) return res.body;
            if (res.statusCode === 429) {
                const wait = 3000 * (attempt + 1);
                log.warning(`429 — backing off ${wait}ms`);
                await sleep(wait);
                continue;
            }
            log.warning(`${url} -> HTTP ${res.statusCode}`);
            return null;
        } catch (e) {
            log.warning(`${url} failed: ${e.message}`);
            await sleep(600);
        }
    }
    return null;
};

/** Politeness gap between LIHKG reads; without it the board 429s within seconds. */
const throttled = async (url) => { const r = await getJson(url); await sleep(reqDelayMs); return r; };

// ---------------------------------------------------------------- LIHKG
// Search is the wrong access path here: api_v2/thread/search returns mostly stale
// threads and barely any 財經台. Browsing the finance board directly
// (thread/category?cat_id=15) returns 30 genuinely active threads per page.
//
// Two kinds of signal are harvested:
//   dedicated - thread TITLE names the asset ("騰訊700(第四十八回)"): keep every reply
//   general   - any other finance thread: keep only replies that name the asset
async function scrapeLihkg(browser) {
    // Hitting api_v2 over plain HTTP (proxied or direct) earns a hard 429 within
    // seconds: no cookies, no browser fingerprint. Running the same fetches from
    // a real page on lihkg.com makes them same-origin and credentialed, which the
    // board tolerates far better.
    const page = await browser.newPage();
    await page.setUserAgent(UA);
    await page.goto(`https://lihkg.com/category/${LIHKG_FINANCE_CAT}`,
        { waitUntil: 'domcontentloaded', timeout: 60000 });
    await sleep(4000);                       // let the session cookies settle

    const api = async (path) => {
        for (let attempt = 0; attempt < 3; attempt++) {
            const j = await page.evaluate(async (pth) => {
                try {
                    const r = await fetch(pth, { headers: { accept: 'application/json' },
                                                 credentials: 'include' });
                    return r.ok ? await r.json() : { __status: r.status };
                } catch (e) { return { __error: String(e) }; }
            }, path);
            if (j && !j.__status && !j.__error) return j;
            const wait = 2000 * (attempt + 1);
            log.warning(`LIHKG ${path} -> ${j?.__status ?? j?.__error}; retry in ${wait}ms`);
            await sleep(wait);
        }
        return null;
    };
    const throttledApi = async (path) => {
        const r = await api(path); await sleep(reqDelayMs); return r;
    };

    const board = [];
    for (let pg = 1; pg <= boardPages; pg++) {
        const j = await throttledApi(
            `/api_v2/thread/category?cat_id=${LIHKG_FINANCE_CAT}&page=${pg}&count=30`);
        if (j === null) { log.warning(`board page ${pg} failed; continuing`); continue; }
        const items = j?.response?.items ?? [];
        board.push(...items);
        if (!items.length) break;   // genuinely past the last page
    }
    const active = board.filter((th) => (th.last_reply_time ?? 0) >= cutoff);
    log.info(`LIHKG 財經台: ${board.length} threads, ${active.length} active in ${days}d`);

    const kwOf = (text) => {
        const low = String(text ?? '').toLowerCase();
        for (const t of tickers) {
            if ((t.keywords ?? []).some((k) => low.includes(String(k).toLowerCase()))) {
                return t.ticker;
            }
        }
        return null;
    };

    const dedicated = [], general = [];
    for (const th of active) {
        const ticker = kwOf(th.title);
        if (ticker) dedicated.push({ th, ticker });
        else general.push(th);
    }
    general.sort((a, b) => (b.no_of_reply ?? 0) - (a.no_of_reply ?? 0));
    const generalPick = general.slice(0, maxGeneralThreads);
    log.info(`LIHKG: ${dedicated.length} dedicated stock threads, `
        + `scanning ${generalPick.length} general finance threads for mentions`);

    // --- dedicated threads: every recent reply counts
    for (const { th, ticker } of dedicated.slice(0, tickers.length * maxThreadsPerTicker)) {
        const last = Math.max(1, th.total_page ?? 1);
        for (const pg of new Set([last, Math.max(1, last - 1)])) {
            const j = await throttledApi(
                `/api_v2/thread/${th.thread_id}/page/${pg}?order=reply_time`);
            for (const p of (j?.response?.item_data ?? [])) {
                const row = toPost(p, th, ticker);
                if (row) out.push(row);
            }
        }
    }

    // --- general finance threads: only replies that name an asset
    for (const th of generalPick) {
        const last = Math.max(1, th.total_page ?? 1);
        const j = await throttledApi(
            `/api_v2/thread/${th.thread_id}/page/${last}?order=reply_time`);
        for (const p of (j?.response?.item_data ?? [])) {
            const text = String(p.msg ?? '').replace(/<[^>]+>/g, ' ');
            const ticker = kwOf(text);
            if (!ticker) continue;
            const row = toPost(p, th, ticker);
            if (row) out.push(row);
        }
    }

    await page.close().catch(() => {});
    log.info(`LIHKG: collected ${out.length} posts`);
    await Actor.pushData(out.splice(0));   // flush now; a Moomoo timeout must not lose these
}

function toPost(p, th, ticker) {
    if ((p.reply_time ?? 0) < cutoff) return null;
    const text = String(p.msg ?? '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
    if (text.length < 4) return null;
    return {
        ticker, source: 'lihkg', thread_title: th.title ?? '',
        ts_utc: new Date(p.reply_time * 1000).toISOString(),
        text,
        likes: p.like_count ?? 0, dislikes: p.dislike_count ?? 0, replies: 0,
        author: p.user_nickname ?? null,
        author_weight: p.user?.level ?? 0,   // LIHKG has no followers; level is the proxy
        url: `https://lihkg.com/thread/${th.thread_id}`,
    };
}

// ---------------------------------------------------------------- Futu / Moomoo
// /comments redirects to /community. Posts are `.nnq-list-item`:
//   line 0 = author, line 1 = time ("14h" | "Dec 14 11:06"), rest = title + body,
//   trailing bare numbers = engagement counts.
// The feed is not ticker-pure (a Xiaomi post shows on Tencent's board), so the
// $NAME (01810.HK)$ cashtag decides the ticker and the page is only a fallback.
async function scrapeMoomoo(browser) {
    const codeToTicker = new Map(tickers.map((t) => [String(t.code).replace(/^0+/, ''), t.ticker]));
    let total = 0;

    for (const t of tickers) {
        const url = `https://www.moomoo.com/stock/${t.code}-HK/community`;
        const page = await browser.newPage();
        const batch = [];
        try {
            await page.setUserAgent(UA);
            // networkidle2 never settles on this SPA - it polls quotes forever.
            await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45000 });
            await page.waitForSelector('.nnq-list-item', { timeout: 30000 });
            for (let i = 0; i < 3; i++) {
                await page.evaluate(() => window.scrollBy(0, document.body.scrollHeight));
                await new Promise((r) => setTimeout(r, 1500));
            }
            const items = await page.evaluate(() => Array.from(
                document.querySelectorAll('.nnq-list-item')).map((n) => {
                    const lines = String(n.innerText || '').split('\n')
                        .map((x) => x.trim()).filter(Boolean);
                    const eng = [];
                    while (lines.length && /^[\d,.]+[KM]?$/.test(lines[lines.length - 1])) {
                        eng.push(lines.pop());
                    }
                    return {
                        author: lines[0] || null,
                        time_raw: lines[1] || '',
                        text: lines.slice(2).join(' '),
                        engagement: eng.map((e) => parseFloat(e.replace(/,/g, '')) || 0),
                    };
                }));

            for (const it of items) {
                if (!it.text || it.text.length < 8) continue;
                const codes = [...it.text.matchAll(/\((\d{4,5})\.HK\)/g)]
                    .map((m) => m[1].replace(/^0+/, ''));
                const matched = codes.map((c) => codeToTicker.get(c)).filter(Boolean);
                // a post tagging other tickers only belongs here if it tags this one
                const ticker = matched.length ? matched[0]
                    : (codes.length ? null : t.ticker);
                if (!ticker) continue;
                batch.push({
                    ticker, source: 'moomoo', ts_raw: it.time_raw, text: it.text,
                    likes: it.engagement.length ? Math.max(...it.engagement) : 0,
                    dislikes: 0, replies: 0, author: it.author, author_weight: 0, url,
                });
            }
            log.info(`Moomoo ${t.ticker}: ${items.length} items -> ${batch.length} attributed`);
        } catch (e) {
            log.warning(`Moomoo ${t.ticker} failed: ${e.message}`);
        } finally {
            await page.close().catch(() => {});
        }
        if (batch.length) { await Actor.pushData(batch); total += batch.length; }
    }
    log.info(`Moomoo: collected ${total} comments`);
}

const browser = await puppeteer.launch({
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu'],
});
try {
    if (sources.includes('lihkg')) await scrapeLihkg(browser);
    if (sources.includes('moomoo')) await scrapeMoomoo(browser);
} finally {
    await browser.close().catch(() => {});
}

if (out.length) await Actor.pushData(out);   // anything not already flushed
log.info('done');
await Actor.exit();
