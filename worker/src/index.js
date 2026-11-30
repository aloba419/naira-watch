// naira-watch: starts the hourly GitHub Actions run on time.
// GitHub's own cron scheduler ran this workflow hours late or not at all,
// so the dashboard went stale. This Worker's cron dispatches it instead.
// GET /health shows the last dispatch result (no secrets).

async function dispatch(env) {
  const r = await fetch(
    `https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.WORKFLOW}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "User-Agent": "naira-watch-cron",
        "X-GitHub-Api-Version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "main", inputs: { telegram: "false" } }),
    },
  );
  const ok = r.status === 204;
  if (!ok) console.error(`dispatch failed: ${r.status} ${await r.text()}`);
  return { ok, status: r.status, at: new Date().toISOString() };
}

let last = null; // per-isolate; good enough for a quick health look

export default {
  async scheduled(event, env, ctx) {
    ctx.waitUntil(dispatch(env).then((res) => { last = res; }));
  },
  async fetch(request) {
    const url = new URL(request.url);
    if (url.pathname === "/health") {
      return Response.json({ worker: "naira-watch-cron", last_dispatch_in_this_isolate: last });
    }
    return new Response("naira-watch-cron: starts the hourly naira-watch update.\n");
  },
};
