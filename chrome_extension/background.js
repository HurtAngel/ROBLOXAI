async function ensureToken(baseUrl, password) {
  const stored = await chrome.storage.local.get(["token", "tokenUrl"]);
  if (stored.token && stored.tokenUrl === baseUrl) {
    try {
      const chk = await fetch(`${baseUrl}/api/auth/check`, {
        headers: { "x-auth-token": stored.token },
      });
      if (chk.ok) {
        const d = await chk.json();
        if (d.authenticated) return stored.token;
      }
    } catch (_) {}
  }

  const loginRes = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password }),
  });
  const loginData = await loginRes.json().catch(() => ({}));
  if (!loginRes.ok || !loginData.token) {
    throw new Error(loginData.detail || "Giriş başarısız (eklenti ayarlarından sunucu/şifre kontrol edin).");
  }
  await chrome.storage.local.set({ token: loginData.token, tokenUrl: baseUrl });
  return loginData.token;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || msg.action !== "solve_tab") return;

  (async () => {
    try {
      const cfg = await chrome.storage.local.get(["serverUrl", "password", "model"]);
      const baseUrl = (cfg.serverUrl || "http://localhost:8000").trim().replace(/\/+$/, "");
      const password = cfg.password || "456456456";
      const model = cfg.model || "claude-haiku-5-5";

      const windowId = sender.tab ? sender.tab.windowId : undefined;
      const dataUrl = await chrome.tabs.captureVisibleTab(windowId, {
        format: "jpeg",
        quality: 88,
      });

      const token = await ensureToken(baseUrl, password);

      const res = await fetch(`${baseUrl}/api/solve`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "x-auth-token": token,
        },
        body: JSON.stringify({
          model,
          prompt: msg.prompt || "",
          custom_image_b64: dataUrl,
        }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `Sunucu hatası (${res.status})`);
      }

      sendResponse({
        ok: true,
        annotations: Array.isArray(data.annotations) ? data.annotations : [],
        answer: data.answer || "",
        elapsed: data.elapsed || 0,
      });
    } catch (err) {
      sendResponse({
        ok: false,
        error: err.message || String(err),
      });
    }
  })();

  return true; // keep channel open for async sendResponse
});
