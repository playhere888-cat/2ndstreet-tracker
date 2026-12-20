// 2ndstreet-tracker 付費頻道 2 天試用機器人（Cloudflare Worker + KV）
//
// 流程：
//   1. 使用者私訊機器人 /start → 檢查是否試用過 → 發一次性邀請連結（1 人、1 小時內有效）
//   2. 使用者點連結加入付費頻道 → chat_member 事件記錄加入時間，到期 = 加入 + 2 天
//   3. 每小時 cron 掃描：到期者移出頻道（ban+unban）並私訊訂閱入口
//   4. 每個 Telegram 帳號限試用一次（KV 記錄，過期後不能再領）
//
// 之後接付費會員：付款成功時把 KV 紀錄 status 改成 "paid" 並寫入 expires_at，
// cron 只踢 status="active" 的試用者，付費者由付款系統續期/到期處理。
//
// 需要的 secrets（Dashboard → Worker → Settings → Variables and Secrets）：
//   BOT_TOKEN       試用機器人的 token（跟爬蟲推播機器人分開，避免 webhook 與 getUpdates 衝突）
//   CHANNEL_ID      付費頻道 ID（-100 開頭）
//   ADMIN_ID        管理者 Telegram user id（可用 /grant /stats）
//   WEBHOOK_SECRET  自訂隨機字串，setWebhook 時一起設定
//   SUBSCRIBE_URL   訂閱入口連結（到期私訊附上；還沒定案可先留空）
// 需要的 KV binding：TRIALS

const TRIAL_DAYS = 2;
const LINK_TTL_SECONDS = 3600; // 邀請連結 1 小時內要點，過期重領（不算用掉試用）

async function tg(env, method, payload) {
  const res = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!data.ok) throw new Error(`Telegram ${method} failed: ${JSON.stringify(data)}`);
  return data.result;
}

const dm = (env, chatId, text) =>
  tg(env, "sendMessage", { chat_id: chatId, text, disable_web_page_preview: true }).catch(() => {});

// 固定時間比對字串，避免用回應時間猜出 secret
function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

const key = (userId) => `user:${userId}`;
const load = async (env, userId) => {
  const raw = await env.TRIALS.get(key(userId));
  return raw ? JSON.parse(raw) : null;
};
const save = (env, userId, rec) => env.TRIALS.put(key(userId), JSON.stringify(rec));

function subscribeLine(env) {
  return env.SUBSCRIBE_URL ? `\n訂閱入口：${env.SUBSCRIBE_URL}` : "";
}

async function handleTrialRequest(env, user) {
  if (String(user.id) === String(env.ADMIN_ID)) {
    return dm(env, user.id, "你是管理者，不需要領試用。/stats 看統計、/sweep 手動掃描到期者。");
  }
  const rec = await load(env, user.id);
  const now = Math.floor(Date.now() / 1000);
  if (rec?.status === "paid") {
    return dm(env, user.id, "你已經是付費會員，不需要試用，直接進頻道看即時推播就好。");
  }
  if (rec?.status === "active" && rec.expires_at > now) {
    const left = Math.ceil((rec.expires_at - now) / 3600);
    return dm(env, user.id, `你的試用進行中，約剩 ${left} 小時到期。到期前訂閱就不會中斷。${subscribeLine(env)}`);
  }
  if (rec?.trial_used) {
    return dm(env, user.id, `你的 2 天試用已經用過了。想繼續即時收到撿漏推播，歡迎訂閱。${subscribeLine(env)}`);
  }
  // 發一次性邀請連結；試用在「實際加入」時才開始計時，沒點連結不算用掉
  const link = await tg(env, "createChatInviteLink", {
    chat_id: env.CHANNEL_ID,
    name: `trial:${user.id}`,
    expire_date: now + LINK_TTL_SECONDS,
    member_limit: 1,
  });
  await save(env, user.id, {
    status: "pending", trial_used: false, username: user.username || "",
    link_created_at: now,
  });
  return dm(env, user.id,
    `這是你的 2 天試用邀請（1 小時內有效，加入後開始計時）：\n${link.invite_link}\n\n` +
    `試用期間即時收到新上架、降價與 🔥 撿漏推播；到期會自動移出頻道，每個帳號限試用一次。`);
}

async function handleChatMember(env, update) {
  const cm = update.chat_member;
  if (!cm || String(cm.chat.id) !== String(env.CHANNEL_ID)) return;
  const user = cm.new_chat_member?.user;
  const joined = cm.new_chat_member?.status === "member" &&
                 cm.old_chat_member?.status !== "member";
  if (!user || user.is_bot || !joined) return;
  if (String(user.id) === String(env.ADMIN_ID)) return; // 管理者永遠不算試用、不踢
  const linkName = cm.invite_link?.name || "";
  const rec = await load(env, user.id);
  // 只處理試用連結加入的人；付費/管理者手動加入的不動
  if (linkName !== `trial:${user.id}` && rec?.status !== "pending") return;
  if (rec?.status === "paid") return;
  const now = Math.floor(Date.now() / 1000);
  const expires = now + TRIAL_DAYS * 86400;
  await save(env, user.id, {
    status: "active", trial_used: true, username: user.username || "",
    joined_at: now, expires_at: expires,
  });
  const when = new Date(expires * 1000).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" });
  await dm(env, user.id, `試用開始！即時推播到 ${when} 為止。到期前訂閱就不會中斷。${subscribeLine(env)}`);
}

async function sweepExpired(env) {
  const now = Math.floor(Date.now() / 1000);
  let kicked = 0, cursor;
  do {
    const page = await env.TRIALS.list({ prefix: "user:", cursor });
    cursor = page.list_complete ? undefined : page.cursor;
    for (const { name } of page.keys) {
      const rec = JSON.parse((await env.TRIALS.get(name)) || "null");
      if (!rec || rec.status !== "active" || rec.expires_at > now) continue;
      const userId = name.slice("user:".length);
      try {
        await tg(env, "banChatMember", { chat_id: env.CHANNEL_ID, user_id: userId });
        await tg(env, "unbanChatMember", {
          chat_id: env.CHANNEL_ID, user_id: userId, only_if_banned: true,
        });
      } catch (e) {
        console.log(`kick ${userId} failed: ${e.message}`);
        continue; // 下一輪 cron 再試，不先標記過期
      }
      rec.status = "expired";
      await save(env, userId, rec);
      kicked++;
      await dm(env, userId,
        `你的 2 天試用結束了，已移出即時頻道。免費頻道與圖鑑還是可以看（延遲版）。\n` +
        `想繼續即時抓撿漏，歡迎訂閱。${subscribeLine(env)}`);
    }
  } while (cursor);
  return kicked;
}

async function handleAdmin(env, msg) {
  const [cmd, arg1, arg2] = (msg.text || "").trim().split(/\s+/);
  if (cmd === "/stats") {
    let total = 0, active = 0, expired = 0, paid = 0, cursor;
    do {
      const page = await env.TRIALS.list({ prefix: "user:", cursor });
      cursor = page.list_complete ? undefined : page.cursor;
      for (const { name } of page.keys) {
        const rec = JSON.parse((await env.TRIALS.get(name)) || "null");
        if (!rec) continue;
        total++;
        if (rec.status === "active") active++;
        else if (rec.status === "expired") expired++;
        else if (rec.status === "paid") paid++;
      }
    } while (cursor);
    return dm(env, msg.chat.id, `試用紀錄 ${total} 人｜試用中 ${active}｜已到期 ${expired}｜付費 ${paid}`);
  }
  if (cmd === "/grant" && arg1) {
    // /grant <user_id> <days>：手動開通付費（人工收款驗證期用）
    const days = Number(arg2 || 30);
    if (!Number.isFinite(days) || days <= 0 || days > 3650) {
      return dm(env, msg.chat.id, "天數不正確，用法：/grant <user_id> <days>（1-3650）");
    }
    const now = Math.floor(Date.now() / 1000);
    const rec = (await load(env, arg1)) || {};
    await save(env, arg1, { ...rec, status: "paid", trial_used: true,
                            expires_at: now + days * 86400 });
    return dm(env, msg.chat.id, `已開通 ${arg1} 付費 ${days} 天。記得把頻道邀請連結給他。`);
  }
  if (cmd === "/sweep") {
    const kicked = await sweepExpired(env);
    return dm(env, msg.chat.id, `掃描完成，移出 ${kicked} 位到期試用者。`);
  }
}

async function handleMessage(env, msg) {
  if (!msg?.from || msg.chat.type !== "private") return;
  const text = (msg.text || "").trim();
  if (String(msg.from.id) === String(env.ADMIN_ID) &&
      ["/stats", "/grant", "/sweep"].some((c) => text.startsWith(c))) {
    return handleAdmin(env, msg);
  }
  if (text.startsWith("/start") || text.startsWith("/trial")) {
    return handleTrialRequest(env, msg.from);
  }
  if (text.startsWith("/status")) {
    const rec = await load(env, msg.from.id);
    const now = Math.floor(Date.now() / 1000);
    if (rec?.status === "active" && rec.expires_at > now) {
      return dm(env, msg.chat.id,
        `試用中，到期時間 ${new Date(rec.expires_at * 1000).toLocaleString("zh-TW", { timeZone: "Asia/Taipei" })}。${subscribeLine(env)}`);
    }
    if (rec?.status === "paid") return dm(env, msg.chat.id, "你是付費會員。");
    return dm(env, msg.chat.id, "你目前沒有進行中的試用。傳 /trial 領取 2 天試用（每帳號一次）。");
  }
  return dm(env, msg.chat.id, "傳 /trial 領取 2 天即時推播試用（每帳號一次），/status 查看試用狀態。");
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET") return new Response("trial bot ok");
    if (url.pathname !== "/webhook") return new Response("not found", { status: 404 });
    // 沒設定 WEBHOOK_SECRET 時一律拒絕：否則任何人都能偽造「管理者」訊息（例如 /grant）領到付費頻道
    if (!env.WEBHOOK_SECRET) {
      console.log("WEBHOOK_SECRET 未設定，拒絕所有 webhook（請在 Worker 設定 secret 並重新 setWebhook）");
      return new Response("webhook secret not configured", { status: 503 });
    }
    if (!safeEqual(request.headers.get("x-telegram-bot-api-secret-token") || "", env.WEBHOOK_SECRET)) {
      return new Response("forbidden", { status: 403 });
    }
    const update = await request.json().catch(() => ({}));
    try {
      if (update.message) await handleMessage(env, update.message);
      if (update.chat_member) await handleChatMember(env, update);
    } catch (e) {
      console.log(`webhook error: ${e.message}`);
    }
    return new Response("ok"); // 永遠回 200，避免 Telegram 重送造成重複處理
  },
  async scheduled(event, env, ctx) {
    ctx.waitUntil(sweepExpired(env).then((n) => console.log(`sweep kicked ${n}`)));
  },
};

// 供本機測試
export const _test = { handleTrialRequest, handleChatMember, sweepExpired, handleMessage };
