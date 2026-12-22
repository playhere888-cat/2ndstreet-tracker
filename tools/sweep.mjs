// 2ndstreet-tracker 精品包圖鑑全頁偵錯掃描（2026-12-22 建立，保留重跑用）
// 檢查：console/page 錯誤、失敗請求、吃字/橫向溢出/觸控目標過小、圖片破圖、
//       所有控制項逐一點擊（來源/狀態分頁、品牌、排序、搜尋、品類/尺寸/價格/評分、
//       ⭐只看我的🔥、訂閱面板、重新整理、顯示更多、空結果）、篩選筆數與 results.json
//       實算一致、延遲標示、免責聲明、OG 分享預覽、深色模式、偏好還原、iOS 輸入框縮放。
//   node tools/sweep.mjs              # 線上站 https://playhere888-cat.github.io/2ndstreet-tracker/
//   node tools/sweep.mjs --local      # 本機 repo 根目錄（推送前；index.html + results.json）
//   選項：--widths=390,1280  --shots=目錄（存截圖）  --url=網址
//         --via-fetch  Chromium 直連外網被擋時，改由 Node 抓取後餵給瀏覽器渲染（內容仍是線上站）
// 需要 playwright-core（或 playwright）與 Chromium：PLAYWRIGHT=/path/to/playwright-core
//   CHROME=/path/to/chrome-headless-shell（未給時自動找 ~/.cache/ms-playwright）
// 有失敗項目時結束碼為 1；最後一行輸出 JSON 彙總（pass/fail 數字與各項指標）。
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const arg = k => { const a = process.argv.find(x => x === '--' + k || x.startsWith('--' + k + '=')); return a ? (a.split('=')[1] ?? true) : null; };
const LOCAL = !!arg('local');
const WIDTHS = String(arg('widths') || '390,1280').split(',').map(Number);
const SHOTS = arg('shots');
const LIVE = String(arg('url') || 'https://playhere888-cat.github.io/2ndstreet-tracker/');
const root = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');

function findChrome() {
  if (process.env.CHROME) return process.env.CHROME;
  const base = path.join(os.homedir(), '.cache/ms-playwright');
  try {
    for (const d of fs.readdirSync(base).sort().reverse()) {
      for (const rel of ['chrome-headless-shell-linux64/chrome-headless-shell', 'chrome-linux/chrome', 'chrome-linux64/chrome']) {
        const p = path.join(base, d, rel);
        if (fs.existsSync(p)) return p;
      }
    }
  } catch {}
  return undefined;
}
let chromium;
try { ({ chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT || 'playwright-core')); }
catch { ({ chromium } = createRequire(import.meta.url)('playwright')); }

let server = null, base = LIVE;
if (LOCAL) {
  const types = { html: 'text/html', js: 'text/javascript', css: 'text/css', png: 'image/png', svg: 'image/svg+xml', json: 'application/json' };
  server = http.createServer((q, r) => {
    let p = path.join(root, decodeURIComponent(new URL(q.url, 'http://x').pathname).replace(/\/$/, '/index.html'));
    if (!p.startsWith(root + path.sep) || !fs.existsSync(p) || fs.statSync(p).isDirectory()) { r.writeHead(404); return r.end('nf'); }
    r.writeHead(200, { 'content-type': types[p.split('.').pop()] || 'application/octet-stream' });
    fs.createReadStream(p).pipe(r);
  }).listen(0);
  await new Promise(r => server.once('listening', r));
  base = `http://127.0.0.1:${server.address().port}/`;
}

const R = { pass: 0, fail: 0, failures: [], warnings: [], metrics: {} };
const ok = (cond, name, detail = '') => {
  if (cond) R.pass++; else { R.fail++; R.failures.push(name + (detail ? ' — ' + detail : '')); }
  console.log(`${cond ? 'PASS' : 'FAIL'} ${name}${detail ? ' — ' + detail : ''}`);
  return cond;
};
const warn = (name, detail = '') => { R.warnings.push(name + (detail ? ' — ' + detail : '')); console.log(`WARN ${name}${detail ? ' — ' + detail : ''}`); };

// ---- 資料實算（與頁面同邏輯：來源判定/新上架/降價/撿漏）----
const dataBase = (LOCAL && !fs.existsSync(path.join(root, 'results.json'))) ? LIVE : base;
const dataRes = await fetch(new URL('results.json', dataBase), { headers: { 'user-agent': 'Mozilla/5.0 sweep' } });
const dataText = await dataRes.text();
const data = JSON.parse(dataText);
const items = data.items || [];
const srcOf = it => { const s = String(it.source || '').toLowerCase();
  if (s === 'brandoff' || s === 'brand off') return 'brandoff';
  return (s === 'eco' || s === 'ecoring' || s === 'eco-ring' || it.tags?.includes('eco')) ? 'eco' : '2ndstreet'; };
const isDrop = it => Boolean(it.price_dropped || it.is_price_drop || it.tags?.some(t => t === 'sale' || t === 'bargain-sale'));
const isNew = it => !isDrop(it) && Boolean(it.is_new ?? it.tags?.includes('new'));
const isBargain = it => (it.discount_pct || 0) >= 40;
const bySrc = {}; items.forEach(i => bySrc[srcOf(i)] = (bySrc[srcOf(i)] || 0) + 1);
R.metrics = {
  checked_at_taipei: new Date().toLocaleString('zh-TW', { timeZone: 'Asia/Taipei', hour12: false }),
  results_updated: data.updated || data.updated_summary || '',
  results_bytes: Buffer.byteLength(dataText),
  total: items.length, by_source: bySrc,
  scorable: items.filter(i => i.bargain_score != null).length,
  bargains40: items.filter(isBargain).length,
  new_count: items.filter(isNew).length,
  drop_count: items.filter(isDrop).length,
  public_delay_hours: data.public_delay_hours ?? null,
  dup_ids: items.length - new Set(items.map(i => i.id)).size,
  missing_core: items.filter(i => !i.id || !(i.name || i.title) || !i.price || !i.url || !i.brand || !(i.img || i.image)).length,
  health_problems: data.health?.problems ?? null,
};
console.log('METRICS ' + JSON.stringify(R.metrics));
ok(R.metrics.dup_ids === 0, '資料:無重複ID', `dup=${R.metrics.dup_ids}`);
ok(R.metrics.missing_core === 0, '資料:核心欄位齊全', `missing=${R.metrics.missing_core}`);

// 有些環境要走 egress proxy 才連得到外網；有設 https_proxy 就帶給 Chromium
const proxyOpt = (() => {
  try {
    const u = new URL(process.env.https_proxy || process.env.HTTPS_PROXY || '');
    return { proxy: { server: `${u.protocol}//${u.host}`, username: decodeURIComponent(u.username), password: decodeURIComponent(u.password), bypass: '127.0.0.1,localhost' } };
  } catch { return {}; }
})();
const browser = await chromium.launch({ executablePath: findChrome(), ...proxyOpt });

const fetchCache = new Map();
async function installRoutes(page) {
  // 先註冊 catch-all，後註冊的專用路由優先（Playwright 後註冊先比對）
  if (arg('via-fetch')) {
    await page.route(/^https?:\/\//, async r => {
      const url = r.request().url();
      if (/^https?:\/\/(127\.0\.0\.1|localhost)/.test(url)) return r.continue();
      try {
        if (!fetchCache.has(url)) {
          const resp = await fetch(url, { headers: { 'user-agent': 'Mozilla/5.0 sweep' } });
          fetchCache.set(url, { status: resp.status, contentType: resp.headers.get('content-type') || 'application/octet-stream', body: Buffer.from(await resp.arrayBuffer()) });
        }
        await r.fulfill(fetchCache.get(url));
      } catch { await r.abort(); }
    });
  }
  if (LOCAL && !fs.existsSync(path.join(root, 'results.json'))) {
    await page.route('**/results.json*', async r => {
      const resp = await fetch(new URL('results.json', LIVE));
      await r.fulfill({ status: resp.status, contentType: 'application/json', body: Buffer.from(await resp.arrayBuffer()) });
    });
  }
  // 瀏覽人數計數器不真的計數，避免偵測灌水
  await page.route('**abacus.jasoncameron.dev/**', r => r.fulfill({ status: 200, contentType: 'application/json', body: '{"value":0}' }));
}

async function newPage(width, opts = {}) {
  const ctx = await browser.newContext({ viewport: { width, height: width < 600 ? 844 : 900 }, colorScheme: opts.dark ? 'dark' : 'light' });
  const page = await ctx.newPage();
  const errs = [], failed = [];
  page.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
  page.on('pageerror', e => errs.push('pageerror: ' + e.message));
  page.on('requestfailed', r => failed.push(r.url().slice(0, 120) + ' ' + (r.failure()?.errorText || '')));
  page.on('response', r => { if (r.status() >= 400) failed.push(r.status() + ' ' + r.url().slice(0, 120)); });
  await installRoutes(page);
  await page.addInitScript(() => { try { localStorage.removeItem('2ndstreet-prefs-v1'); localStorage.removeItem('2ndstreet-follow-v1'); } catch {} });
  return { ctx, page, errs, failed };
}
const cards = page => page.locator('#grid .card').count();
async function load(page) {
  await page.goto(base, { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.querySelectorAll('#grid .card').length > 0, null, { timeout: 30000 });
  await page.waitForTimeout(600);
}

for (const width of WIDTHS) {
  const tag = `[${width}]`;
  const { ctx, page, errs, failed } = await newPage(width);
  const t0 = Date.now();
  await load(page);
  if (width === WIDTHS[0]) R.metrics.first_cards_ms = Date.now() - t0;
  if (SHOTS) { fs.mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: path.join(SHOTS, `top-${width}.png`) }); }

  // 基本呈現
  const meta = await page.locator('#metaInfo').innerText();
  ok(meta.includes(`共 ${items.length} 件`), `${tag} meta總件數一致`, meta.slice(0, 80));
  if (data.public_delay_hours > 0) ok(meta.includes(`免費版延遲 ${data.public_delay_hours} 小時`), `${tag} 延遲標示存在`);
  if (width < 600) {
    const sticky = await page.evaluate(() => {
      window.scrollTo(0, 1500);
      const bar = document.querySelector('.controls-bar');
      const r = bar.getBoundingClientRect();
      const visible = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
      window.scrollTo(0, 0);
      return { pos: getComputedStyle(bar).position, visibleRatio: visible / innerHeight };
    });
    ok(sticky.visibleRatio < 0.3, `${tag} 手機篩選列捲動後不擋畫面`, JSON.stringify(sticky));
  }
  const legal = await page.locator('.legal-note p').count();
  ok(legal >= 6, `${tag} 免責聲明6點`, `p=${legal}`);
  const footLegal = await page.evaluate(() => {
    const foot = document.querySelector('footer.site-foot');
    const text = foot ? foot.textContent : '';
    const mail = foot ? foot.querySelector('a[href="mailto:muse-84tc@muse.ai"]') : null;
    const tg = foot ? foot.querySelector('a[href="https://t.me/playhere888_trial2_bot"]') : null;
    return {
      copyright: text.includes('著作權聲明') && text.includes('© 2026') && text.includes('未經本站事前書面授權'),
      takedown: text.includes('權利人通知下架') && text.includes('儘速查證'),
      disclaimer: text.includes('免責聲明') && text.includes('聯絡方式'),
      mail: !!mail, tg: !!tg,
      mailH: mail ? Math.round(mail.getBoundingClientRect().height) : 0,
      tgH: tg ? Math.round(tg.getBoundingClientRect().height) : 0,
    };
  });
  ok(footLegal.copyright && footLegal.takedown && footLegal.disclaimer, `${tag} 頁尾著作權/下架/免責/聯絡段落`, JSON.stringify(footLegal));
  ok(footLegal.mail && footLegal.tg && footLegal.mailH >= 36 && footLegal.tgH >= 36, `${tag} 頁尾聯絡連結可點(mailto+TG)`, JSON.stringify(footLegal));
  const og = await page.evaluate(() => Object.fromEntries([...document.querySelectorAll('meta[property^="og:"],meta[name^="twitter:"]')].map(m => [m.getAttribute('property') || m.getAttribute('name'), m.content])));
  ok(!!(og['og:title'] && og['og:description'] && og['og:image'] && og['twitter:card']), `${tag} OG標籤完整`, JSON.stringify(Object.keys(og)));
  const favicon = await page.evaluate(() => !!document.querySelector('link[rel~="icon"]'));
  ok(favicon, `${tag} favicon存在(免404)`);
  const emerald = await page.evaluate(() => getComputedStyle(document.querySelector('.masthead')).backgroundImage);
  ok(/13, 43, 35|14, 42, 33/.test(emerald), `${tag} 祖母綠配色`, emerald.slice(0, 60));

  // 版面:橫向捲動/吃字/重疊
  const layout = await page.evaluate(() => {
    const de = document.documentElement;
    const overflowEls = [];
    document.querySelectorAll('.brand,.price,.badge,.tab-btn,.action-btn,.meta,.eyebrow,h1,.link-btn,.more-btn,.join-btn,.foot-sources,.legal-title').forEach(el => {
      if (el.offsetParent === null && getComputedStyle(el).position !== 'fixed') return;
      if (el.scrollWidth > el.clientWidth + 2) overflowEls.push(el.className + ':' + el.textContent.trim().slice(0, 24) + ` ${el.scrollWidth}>${el.clientWidth}`);
    });
    const smallTargets = [];
    document.querySelectorAll('button,select,input,a.link-btn,a.join-btn').forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.width && r.height && r.height < 36) smallTargets.push((el.id || el.className || el.tagName) + ':' + Math.round(r.height) + 'px');
    });
    const inputFont = Math.min(...[...document.querySelectorAll('input,select')].map(el => parseFloat(getComputedStyle(el).fontSize)));
    return { scrollW: de.scrollWidth, clientW: de.clientWidth, overflowEls: [...new Set(overflowEls)].slice(0, 8), smallTargets: [...new Set(smallTargets)].slice(0, 10), inputFont };
  });
  ok(layout.scrollW <= layout.clientW + 1, `${tag} 無橫向捲動`, `${layout.scrollW} vs ${layout.clientW}`);
  ok(layout.overflowEls.length === 0, `${tag} 文字不吃字/不截斷`, layout.overflowEls.join(' | '));
  ok(layout.smallTargets.length === 0, `${tag} 觸控目標≥36px`, layout.smallTargets.join(' | '));
  if (width < 600) ok(layout.inputFont >= 16, `${tag} 輸入框字級≥16px(iOS不自動縮放)`, layout.inputFont + 'px');

  // 圖片
  await page.evaluate(() => window.scrollTo(0, 1200)); await page.waitForTimeout(1500);
  const imgs = await page.evaluate(() => {
    const all = [...document.querySelectorAll('#grid .thumb img')];
    const done = all.filter(i => i.complete);
    return { total: all.length, done: done.length, broken: done.filter(i => i.naturalWidth === 0).length,
             hiddenBroken: all.filter(i => i.classList.contains('broken')).length,
             noImgCards: [...document.querySelectorAll('#grid .thumb')].filter(t => !t.querySelector('img')).length };
  });
  if (width === WIDTHS[0]) R.metrics.images_first_page = imgs;
  ok(imgs.broken === 0, `${tag} 已載入圖片無破圖`, JSON.stringify(imgs));
  await page.evaluate(() => window.scrollTo(0, 0)); await page.waitForTimeout(300);

  // 狀態按鈕計數與實算一致
  const btnText = id => page.locator('#' + id).innerText();
  ok((await btnText('btnStatusAll')).includes(`(${items.length})`), `${tag} 全部狀態計數`, await btnText('btnStatusAll'));
  ok((await btnText('btnStatusBargain')).includes(`(${R.metrics.bargains40})`), `${tag} 撿漏計數與實算一致`, await btnText('btnStatusBargain'));
  ok((await btnText('btnStatusNew')).includes(`(${R.metrics.new_count})`), `${tag} 新上架計數`, await btnText('btnStatusNew'));
  ok((await btnText('btnStatusDrop')).includes(`(${R.metrics.drop_count})`), `${tag} 已降價計數`, await btnText('btnStatusDrop'));

  // 新版面:價值主張/試用入口/篩選收納/首屏
  const tagline = await page.locator('.tagline').innerText();
  ok(tagline.includes('三站聚合') && tagline.includes('撿漏評分'), `${tag} 價值主張`, tagline);
  const trialTop = await page.evaluate(() => document.querySelector('.title-actions a[href="https://t.me/playhere888_trial2_bot"]')?.textContent || '');
  ok(trialTop.includes('免費試用'), `${tag} 首屏試用入口`, trialTop);
  const firstScreen = await page.evaluate(() => {
    const vh = innerHeight;
    const cards = [...document.querySelectorAll('#grid .card')].map(c => c.getBoundingClientRect());
    const head = document.querySelector('.masthead').getBoundingClientRect().height;
    const bar = document.querySelector('.controls-bar').getBoundingClientRect().height;
    return { full: cards.filter(r => r.top >= 0 && r.bottom <= vh).length,
             visible: cards.filter(r => r.top < vh && r.bottom > 0).length,
             firstTop: Math.round(cards[0]?.top || 0), pct: Math.round((head + bar) / vh * 100) };
  });
  if (width === WIDTHS[0]) R.metrics.first_screen_390 = firstScreen;
  ok(firstScreen.full >= 2, `${tag} 首屏完整看到≥2張卡`, JSON.stringify(firstScreen));
  const adminVisible = await page.evaluate(() => getComputedStyle(document.querySelector('.admin-box')).display !== 'none' && document.body.classList.contains('admin'));
  ok(!adminVisible, `${tag} 管理者區塊預設隱藏`);
  if (width < 600) {
    ok(!(await page.locator('#filterPanel').isVisible()), `${tag} 手機篩選預設收納`);
    await page.click('#filterToggleBtn'); await page.waitForTimeout(200);
    ok(await page.locator('#filterPanel').isVisible(), `${tag} 篩選展開`);
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `filters-${width}.png`) });
  } else {
    ok(await page.locator('#filterPanel').isVisible(), `${tag} 桌機篩選外露`);
  }

  // 逐鍵:來源分頁
  for (const s of ['2ndstreet', 'eco', 'brandoff']) {
    await page.click(`.tab-group[data-filter="source"] .tab-btn[data-value="${s}"]`);
    await page.waitForTimeout(250);
    const expect = Math.min(bySrc[s] || 0, 60);
    ok(await cards(page) === expect, `${tag} 來源分頁 ${s}`, `cards=${await cards(page)} expect=${expect}`);
    const srcTags = await page.evaluate(() => [...document.querySelectorAll('#grid .card .source-tag')].map(b => b.textContent));
    const label = { '2ndstreet': '2ND STREET', eco: 'ECO', brandoff: 'BRAND OFF' }[s];
    ok(srcTags.length > 0 && srcTags.every(b => b === '來源 ' + label), `${tag} 來源分頁 ${s} 卡片來源正確`);
    const imgBadges = await page.evaluate(() => [...document.querySelectorAll('#grid .card .badges .badge')].map(b => b.textContent));
    ok(imgBadges.every(b => !/2ND STREET|BRAND OFF|^ECO$/.test(b)), `${tag} 圖片徽章只留主要標籤`);
  }
  await page.click('.tab-group[data-filter="source"] .tab-btn[data-value="all"]'); await page.waitForTimeout(250);

  // 逐鍵:狀態分頁
  for (const [v, n] of [['new', R.metrics.new_count], ['drop', R.metrics.drop_count], ['bargain', R.metrics.bargains40]]) {
    await page.click(`.tab-group[data-filter="status"] .tab-btn[data-value="${v}"]`);
    await page.waitForTimeout(250);
    ok(await cards(page) === Math.min(n, 60), `${tag} 狀態分頁 ${v}`, `cards=${await cards(page)} expect=${Math.min(n, 60)}`);
    if (v === 'bargain') {
      const pcts = await page.evaluate(() => [...document.querySelectorAll('#grid .badge-bargain')].map(b => parseInt(b.textContent.replace(/[^\d]/g, ''))));
      ok(pcts.length === await cards(page) && pcts.every(p => p >= 40), `${tag} 撿漏卡皆有≥40%徽章`, `badges=${pcts.length}`);
    }
  }
  await page.click('#btnStatusAll'); await page.waitForTimeout(250);

  // 品牌/排序/搜尋
  const brandOpts = await page.evaluate(() => [...document.querySelectorAll('#brandFilter option')].map(o => o.value).filter(Boolean));
  ok(brandOpts.length >= 5, `${tag} 品牌選單有選項`, `brands=${brandOpts.length}`);
  const someBrand = brandOpts.find(b => items.filter(i => (i.brand || '').trim() === b).length >= 3) || brandOpts[0];
  await page.selectOption('#brandFilter', someBrand); await page.waitForTimeout(250);
  const cardBrands = await page.evaluate(() => [...document.querySelectorAll('#grid .card .brand')].map(b => b.textContent.trim()));
  ok(cardBrands.length > 0 && cardBrands.every(b => b.toUpperCase() === someBrand.toUpperCase()), `${tag} 品牌篩選 ${someBrand}`, `cards=${cardBrands.length}`);
  await page.selectOption('#brandFilter', ''); await page.waitForTimeout(200);

  const prices = () => page.evaluate(() => [...document.querySelectorAll('#grid .card .price')].map(p => Number(p.textContent.replace(/[^\d]/g, ''))));
  await page.selectOption('#sortFilter', 'price_asc'); await page.waitForTimeout(250);
  let ps = await prices(); ok(ps.every((v, i) => i === 0 || ps[i - 1] <= v), `${tag} 排序金額低→高`);
  await page.selectOption('#sortFilter', 'price_desc'); await page.waitForTimeout(250);
  ps = await prices(); ok(ps.every((v, i) => i === 0 || ps[i - 1] >= v), `${tag} 排序金額高→低`);
  await page.selectOption('#sortFilter', 'bargain'); await page.waitForTimeout(250);
  const firstBadge = await page.evaluate(() => document.querySelector('#grid .card .badge-bargain')?.textContent || '');
  ok(/-\d+%/.test(firstBadge), `${tag} 排序撿漏優先首卡有徽章`, firstBadge);
  await page.selectOption('#sortFilter', 'default'); await page.waitForTimeout(200);

  await page.fill('#searchInput', 'zzzz不存在的包款zzzz'); await page.waitForTimeout(500);
  ok(await cards(page) === 0 && await page.locator('#emptyState').isVisible(), `${tag} 搜尋無結果顯示空狀態`);
  await page.click('#emptyClearBtn'); await page.waitForTimeout(300);
  ok(await cards(page) > 0, `${tag} 空狀態清除篩選回到全部`, `cards=${await cards(page)}`);
  await page.fill('#searchInput', 'CHANEL'); await page.waitForTimeout(500);
  const searchCards = await page.evaluate(() => [...document.querySelectorAll('#grid .card')].map(c => c.textContent.toUpperCase().includes('CHANEL')));
  ok(searchCards.length > 0 && searchCards.every(Boolean), `${tag} 搜尋CHANEL有結果且相關`, `cards=${searchCards.length}`);
  await page.fill('#searchInput', ''); await page.waitForTimeout(500);

  // 個人化篩選:品類/尺寸/價格/評分/只看我的
  await page.selectOption('#priceFilter', '10000'); await page.waitForTimeout(250);
  ps = await prices(); ok(ps.length > 0 && ps.every(v => v <= 10000), `${tag} 價格上限1萬`, `cards=${ps.length} max=${Math.max(...ps, 0)}`);
  ok((await page.locator('#filterCountBadge').innerText()) === '1', `${tag} 篩選徽章計數1`);
  ok(await page.locator('#activeChips .active-chip').isVisible(), `${tag} 已選標籤列可見`);
  await page.click('#activeChips .active-chip'); await page.waitForTimeout(250);
  ok((await page.locator('#filterCountBadge').innerText()) === '0', `${tag} 點標籤移除篩選`);
  await page.selectOption('#discountFilter', '40'); await page.waitForTimeout(250);
  ok(await cards(page) === Math.min(R.metrics.bargains40, 60), `${tag} 評分篩選40%+`, `cards=${await cards(page)}`);
  await page.selectOption('#discountFilter', '0'); await page.waitForTimeout(200);
  for (const [id, val] of [['#catFilter', '肩背'], ['#sizeFilter', 'small']]) {
    await page.selectOption(id, val); await page.waitForTimeout(250);
    const n = await cards(page);
    const emptyVisible = await page.locator('#emptyState').isVisible();
    ok(n > 0 || emptyVisible, `${tag} 篩選 ${id}=${val} 有反應`, `cards=${n}`);
    await page.selectOption(id, ''); await page.waitForTimeout(200);
  }
  await page.click('#myBargainBtn'); await page.waitForTimeout(250);
  ok(await cards(page) === Math.min(R.metrics.bargains40, 60), `${tag} ⭐只看我的🔥`, `cards=${await cards(page)}`);
  ok(await page.evaluate(() => document.getElementById('myBargainBtn').classList.contains('active')), `${tag} ⭐按鈕active狀態`);
  await page.click('#myBargainBtn'); await page.waitForTimeout(250);

  // 訂閱面板/重新整理/顯示更多
  await page.click('#notifyToggleBtn'); await page.waitForTimeout(200);
  ok(await page.locator('#notifyPanel').isVisible(), `${tag} 訂閱面板開啟`);
  const joinHref = await page.evaluate(() => document.querySelector('#subJoinBtns a.join-btn')?.href || '');
  ok(/^https:\/\/t\.me\//.test(joinHref), `${tag} 訂閱連結存在(不點開)`, joinHref.replace(/t\.me\/\+.*/, 't.me/+…'));
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, `notify-${width}.png`) });
  await page.click('#notifyToggleBtn'); await page.waitForTimeout(200);
  ok(!(await page.locator('#notifyPanel').isVisible()), `${tag} 訂閱面板關閉`);

  const before = await cards(page);
  if (await page.locator('#moreWrap').isVisible()) {
    await page.click('#moreBtn'); await page.waitForTimeout(300);
    ok(await cards(page) > before, `${tag} 顯示更多`, `${before}→${await cards(page)}`);
  } else warn(`${tag} 顯示更多按鈕未顯示`, `cards=${before}`);

  await page.click('#refreshBtn');
  await page.waitForFunction(() => !document.getElementById('refreshBtn').disabled, null, { timeout: 20000 });
  ok(await cards(page) > 0, `${tag} 重新整理後有卡片`, `cards=${await cards(page)}`);

  // 卡片連結
  const links = await page.evaluate(() => [...document.querySelectorAll('#grid .card a.link-btn')].map(a => a.href));
  ok(links.length > 0 && links.every(h => /^https?:\/\//.test(h)), `${tag} 卡片商品連結皆為http(s)`, `links=${links.length}`);

  const realErrs = errs.filter(e => !/favicon/.test(e));
  ok(realErrs.length === 0, `${tag} 無console/page錯誤`, realErrs.slice(0, 3).join(' | '));
  const realFailed = failed.filter(f => !/favicon/.test(f));
  if (realFailed.length) warn(`${tag} 失敗請求`, realFailed.slice(0, 5).join(' | '));
  if (width === WIDTHS[0]) { R.metrics.controls = await page.evaluate(() => document.querySelectorAll('button,select,input,a[href]').length); }
  await ctx.close();
}

// 追蹤上新（手機寬度全流程）
{
  const tsOf = it => { const t = String(it.first_seen || '').trim().replace(' ', 'T');
    const d = new Date(/[zZ]|[+-]\d{2}:\d{2}$/.test(t) ? t : `${t}+08:00`); return isNaN(d) ? 0 : d.getTime(); };
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await ctx.newPage();
  const errs = [];
  page.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
  page.on('pageerror', e => errs.push('pageerror: ' + e.message));
  await installRoutes(page);
  await load(page);
  ok((await page.locator('#followCountBadge').innerText()) === '0', '[follow] 初始徽章0');
  await page.click('#followToggleBtn'); await page.waitForTimeout(200);
  ok(await page.locator('#followPanel').isVisible(), '[follow] 面板開啟');
  ok(await page.locator('#followEmpty').isVisible(), '[follow] 無追蹤顯示引導');
  const help = await page.locator('#followHelp').innerText();
  ok(help.includes('免費版延遲 1 小時'), '[follow] 誠實延遲文案', help.slice(0, 60));
  const trialHref = await page.evaluate(() => document.querySelector('#followPanel a.join-btn')?.href || '');
  ok(trialHref === 'https://t.me/playhere888_trial2_bot', '[follow] 試用入口連結', trialHref);
  const baseline = await page.evaluate(() => JSON.parse(localStorage.getItem('2ndstreet-follow-v1')).baselineAt);
  ok(Math.abs(Date.now() - 24 * 3600e3 - baseline) < 120000, '[follow] 首次基準=最近24小時');
  // 關鍵字追蹤（含空白/大小寫）
  await page.fill('#followKeywordInput', ' chanel ');
  await page.click('#followAddKeywordBtn'); await page.waitForTimeout(300);
  const expectKw = items.filter(i => tsOf(i) > baseline &&
    `${i.brand || ''} ${i.name || i.title || ''} ${i.model_key || ''}`.toLowerCase().includes('chanel')).length;
  ok((await page.locator('#followCountBadge').innerText()) === String(expectKw), '[follow] 關鍵字徽章與實算一致', `badge=${await page.locator('#followCountBadge').innerText()} expect=${expectKw}`);
  ok(await cards(page) === Math.min(expectKw, 60), '[follow] 追蹤區只顯示符合上新', `cards=${await cards(page)}`);
  const notes = await page.evaluate(() => [...document.querySelectorAll('#grid .follow-note')].map(n => n.textContent));
  ok(notes.length === await cards(page) && notes.every(n => n.includes('關鍵字') && /上架/.test(n)), '[follow] 卡片標示條件與上架時間', notes[0] || '');
  const tss = await page.evaluate(() => [...document.querySelectorAll('#grid .card')].map(c => Number(c.dataset.ts)));
  ok(tss.every((v, i) => i === 0 || tss[i - 1] >= v), '[follow] 上架時間新到舊');
  if (SHOTS) { await page.evaluate(() => window.scrollTo(0, 0)); await page.waitForTimeout(300);
    await page.screenshot({ path: path.join(SHOTS, 'follow-390.png') }); }
  // 刪追蹤
  await page.click('#followChips [data-follow-remove="keywords"]'); await page.waitForTimeout(300);
  ok((await page.locator('#followCountBadge').innerText()) === '0', '[follow] 刪關鍵字後徽章0');
  ok(await page.locator('#emptyState').isVisible(), '[follow] 無追蹤空狀態引導');
  // 品牌追蹤 + 重新整理持久化
  const recentByBrand = {};
  items.filter(i => tsOf(i) > baseline).forEach(i => { const b = (i.brand || '').trim(); if (b) recentByBrand[b] = (recentByBrand[b] || 0) + 1; });
  const followBrand = Object.entries(recentByBrand).sort((a, b) => b[1] - a[1])[0][0];
  await page.selectOption('#followBrandSelect', followBrand);
  await page.click('#followAddBrandBtn'); await page.waitForTimeout(300);
  const expectBrand = recentByBrand[followBrand];
  ok((await page.locator('#followCountBadge').innerText()) === String(expectBrand), '[follow] 品牌徽章與實算一致', `${followBrand} expect=${expectBrand}`);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.querySelectorAll('#grid .card').length > 0, null, { timeout: 30000 });
  await page.waitForTimeout(400);
  ok((await page.locator('#followCountBadge').innerText()) === String(expectBrand), '[follow] 重新整理後追蹤與徽章還在');
  // 標記已看
  ok(await page.locator('#followBar').isVisible(), '[follow] 追蹤列顯示');
  await page.click('#followBarSeenBtn'); await page.waitForTimeout(300);
  ok((await page.locator('#followCountBadge').innerText()) === '0', '[follow] 標記已看後徽章0');
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(1200);
  ok((await page.locator('#followCountBadge').innerText()) === '0', '[follow] 已看狀態重新整理後保留');
  // 卡片上已無「＋追蹤上新」藥丸標籤（2026-12-22 使用者要求刪除，追蹤改由面板操作）
  await page.click('#btnStatusAll'); await page.waitForTimeout(300);
  const pillCount = await page.evaluate(() => document.querySelectorAll('#grid [data-follow-brand], #grid .follow-brand-btn').length);
  ok(pillCount === 0, '[follow] 卡片無追蹤藥丸標籤', `count=${pillCount}`);
  const storedBrands = await page.evaluate(() => JSON.parse(localStorage.getItem('2ndstreet-follow-v1')).brands);
  ok(storedBrands.length > 0, '[follow] 面板追蹤品牌仍保存', storedBrands.join(','));
  ok(errs.filter(e => !/favicon/.test(e)).length === 0, '[follow] 無console錯誤', errs.slice(0, 2).join(' | '));
  await ctx.close();
  // localStorage 壞資料不崩
  const ctx2 = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page2 = await ctx2.newPage();
  await installRoutes(page2);
  await page2.addInitScript(() => { try { localStorage.setItem('2ndstreet-follow-v1', '{壞資料'); } catch {} });
  await load(page2);
  ok(await cards(page2) > 0 && (await page2.locator('#followCountBadge').innerText()) === '0', '[follow] 壞資料不崩、徽章0');
  await ctx2.close();
}

// 深色模式 + 偏好還原（桌機寬度）
{
  const { ctx, page, errs } = await newPage(1280, { dark: true });
  await load(page);
  const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  ok(bg === 'rgb(8, 26, 21)', '[dark] 深色背景', bg);
  const layout = await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1);
  ok(layout, '[dark] 無橫向捲動');
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'dark-1280.png') });
  ok(errs.filter(e => !/favicon/.test(e)).length === 0, '[dark] 無console錯誤', errs.slice(0, 2).join(' | '));
  await ctx.close();
}
{
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await ctx.newPage();
  await installRoutes(page);
  await page.goto(base + '?admin', { waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.querySelectorAll('#grid .card').length > 0, null, { timeout: 30000 });
  await page.click('#notifyToggleBtn'); await page.waitForTimeout(200);
  ok(await page.locator('.admin-box').isVisible(), '[admin] ?admin才顯示管理者區塊');
  await ctx.close();
}
{
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const page = await ctx.newPage();
  await installRoutes(page);
  await load(page);
  await page.click('.tab-group[data-filter="source"] .tab-btn[data-value="eco"]');
  await page.waitForTimeout(400);
  await page.reload({ waitUntil: 'domcontentloaded' });
  await page.waitForFunction(() => document.querySelectorAll('#grid .card').length > 0, null, { timeout: 30000 });
  await page.waitForTimeout(400);
  const restored = await page.evaluate(() => document.querySelector('.tab-group[data-filter="source"] .tab-btn.active')?.dataset.value);
  ok(restored === 'eco', '[prefs] 偏好還原(來源=ECO)', restored);
  await ctx.close();
}

await browser.close();
if (server) server.close();
console.log(`\nPASS ${R.pass} / FAIL ${R.fail} / WARN ${R.warnings.length}`);
R.failures.forEach(f => console.log('FAIL: ' + f));
console.log(JSON.stringify({ pass: R.pass, fail: R.fail, warnings: R.warnings, metrics: R.metrics }));
process.exit(R.fail ? 1 : 0);
