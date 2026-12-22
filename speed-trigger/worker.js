// 2ndstreet-tracker 外部觸發器（Cloudflare Workers Cron）
// 每 30 分鐘檢查：若上一個 crawl run 已結束，就觸發新的 workflow_dispatch。
// GitHub 內建排程（*/30，實際中位間隔約 114 分鐘）留作備援，不用刪。
//
// 需要的 secret（wrangler secret put GH_TOKEN）：
//   GitHub fine-grained PAT，只給 playhere888-cat/2ndstreet-tracker
//   的 Actions: Read and write 權限，其他一律不給。

const OWNER = "playhere888-cat";
const REPO = "2ndstreet-tracker";
const WORKFLOW = "crawl.yml";
const API = `https://api.github.com/repos/${OWNER}/${REPO}`;

async function gh(env, path, init = {}) {
  return fetch(`${API}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "Content-Type": "application/json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "2ndstreet-tracker-trigger",
      ...(init.headers || {}),
    },
  });
}

async function maybeDispatch(env) {
  // 台北時間 08:00-20:00 才觸發（UTC 00:00-12:00，與 crawler 的掃入時段一致；
  // 20:05 之後觸發只會讓 workflow 空跑安裝步驟，爬蟲本身會直接略過）
  const now = new Date();
  const utcMinutes = now.getUTCHours() * 60 + now.getUTCMinutes();
  if (utcMinutes > 12 * 60) return "outside hours";
  if (now.getUTCHours() === 1) return "skip: 09:00-09:59 沒有上新";

  // 上一個 run 還在跑/排隊就跳過，避免 queue 堆積（workflow 有 concurrency 保護，
  // 但堆太多會讓通知變成批次、失去即時性）
  const res = await gh(env, `/actions/workflows/${WORKFLOW}/runs?per_page=1`);
  if (!res.ok) return `list runs failed: ${res.status}`;
  const data = await res.json();
  const last = data.workflow_runs && data.workflow_runs[0];
  if (last && (last.status === "in_progress" || last.status === "queued")) {
    return `skip: run ${last.id} is ${last.status}`;
  }
  // 距上次啟動不到 60 秒才跳過（防同一分鐘重複觸發）。
  // 原本 4 分鐘會遺失整輪：GitHub 內建排程常延遲到整點前 1~3 分鐘才啟動
  // （2026-12-20 實測 13:27、15:27、17:59），那個遲到 run 被爬蟲的
  // 「距上次掃描太近」擋下只跑 30 秒，這裡再因「剛有 run」不補觸發，
  // 該時段就沒人掃（當天 3 輪變成 60 分鐘一輪）。60 秒只擋真正的重複觸發，
  // 遲到排程的 run 建立已超過 60 秒時照常補觸發；爬蟲端另有掃描間隔閘門
  // 防止同一時段重複掃描。
  if (last && Date.now() - new Date(last.created_at).getTime() < 60 * 1000) {
    return "skip: last run too recent";
  }

  const dispatch = await gh(env, `/actions/workflows/${WORKFLOW}/dispatches`, {
    method: "POST",
    body: JSON.stringify({ ref: "main" }),
  });
  return dispatch.status === 204
    ? "dispatched"
    : `dispatch failed: ${dispatch.status} ${await dispatch.text()}`;
}

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(maybeDispatch(env).then((r) => console.log(r)));
  },
  // 手動測試：部署後打開 worker 網址即可觸發一次檢查
  async fetch(request, env) {
    const result = await maybeDispatch(env);
    return new Response(result, { headers: { "content-type": "text/plain" } });
  },
};
