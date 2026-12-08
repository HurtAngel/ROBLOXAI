const serverUrlEl = document.getElementById("server-url");
const passwordEl = document.getElementById("password");
const modelEl = document.getElementById("model");
const promptEl = document.getElementById("prompt");
const solveBtn = document.getElementById("solve-btn");
const clearBtn = document.getElementById("clear-btn");
const statusEl = document.getElementById("status");

function setStatus(msg, type = "") {
  statusEl.style.display = "block";
  statusEl.className = `status ${type}`.trim();
  statusEl.textContent = msg;
}

// Load saved settings
chrome.storage.local.get(["serverUrl", "password", "model", "token"], (res) => {
  serverUrlEl.value = res.serverUrl || "http://localhost:8000";
  passwordEl.value = res.password || "456456456";
  if (res.model) modelEl.value = res.model;
});

function saveSettings() {
  chrome.storage.local.set({
    serverUrl: serverUrlEl.value.trim().replace(/\/+$/, ""),
    password: passwordEl.value,
    model: modelEl.value,
  });
}

serverUrlEl.addEventListener("change", saveSettings);
passwordEl.addEventListener("change", saveSettings);
modelEl.addEventListener("change", saveSettings);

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
    throw new Error(loginData.detail || "Giriş başarısız (şifreyi veya sunucuyu kontrol edin).");
  }
  await chrome.storage.local.set({ token: loginData.token, tokenUrl: baseUrl });
  return loginData.token;
}

// Self-contained function injected into the active tab
function injectOverlayOnPage(annotations, answerText) {
  const OVERLAY_ID = "__pdf_ai_tab_overlay__";
  const old = document.getElementById(OVERLAY_ID);
  if (old) old.remove();

  const root = document.createElement("div");
  root.id = OVERLAY_ID;
  root.style.cssText = [
    "position:fixed",
    "inset:0",
    "z-index:2147483647",
    "pointer-events:none",
    "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif",
  ].join(";");

  const layer = document.createElement("div");
  layer.id = "__pdf_ai_tab_layer__";
  layer.style.cssText = "position:absolute;inset:0;pointer-events:none;";

  const svgNS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 100 100");
  svg.setAttribute("preserveAspectRatio", "none");
  svg.style.cssText = "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;";

  const colorMap = {
    blue: "#1552dc",
    red: "#dc1e1e",
    green: "#10943d",
  };

  (annotations || []).forEach((ann) => {
    const type = String(ann.type || "").toLowerCase();
    const col = colorMap[String(ann.color || "blue").toLowerCase()] || colorMap.blue;

    if (type === "line") {
      const line = document.createElementNS(svgNS, "line");
      line.setAttribute("x1", String(ann.x1 ?? 0));
      line.setAttribute("y1", String(ann.y1 ?? 0));
      line.setAttribute("x2", String(ann.x2 ?? 0));
      line.setAttribute("y2", String(ann.y2 ?? 0));
      line.setAttribute("stroke", col);
      line.setAttribute("stroke-width", "0.35");
      if (ann.dashed) line.setAttribute("stroke-dasharray", "1,0.7");
      svg.appendChild(line);

      if (ann.label) {
        const lbl = document.createElement("div");
        const mx = ((Number(ann.x1 || 0) + Number(ann.x2 || 0)) / 2).toFixed(2);
        const my = ((Number(ann.y1 || 0) + Number(ann.y2 || 0)) / 2).toFixed(2);
        lbl.textContent = String(ann.label);
        lbl.style.cssText = `position:absolute;left:${mx}%;top:${my}%;color:${col};font-weight:700;font-size:13px;background:rgba(255,255,255,0.88);padding:1px 4px;border-radius:4px;transform:translate(4px,-10px);`;
        layer.appendChild(lbl);
      }
    } else if (type === "circle") {
      const el = document.createElement("div");
      const rPct = Math.max(1.0, Math.min(12, Number(ann.r || 2.2)));
      const d = rPct * 2;
      el.style.cssText = [
        "position:absolute",
        `left:${Number(ann.x || 0)}%`,
        `top:${Number(ann.y || 0)}%`,
        `width:${d}vmin`,
        `height:${d}vmin`,
        "transform:translate(-50%,-50%)",
        `border:3px solid ${col}`,
        "border-radius:9999px",
        "box-shadow:0 0 0 1px rgba(255,255,255,0.65)",
      ].join(";");
      layer.appendChild(el);
    } else if (type === "text") {
      const txt = String(ann.text || "").trim();
      if (!txt) return;
      const box = document.createElement("div");
      box.textContent = txt;
      box.style.cssText = [
        "position:absolute",
        `left:${Math.max(1, Math.min(92, Number(ann.x || 5)))}%`,
        `top:${Math.max(1, Math.min(95, Number(ann.y || 5)))}%`,
        `color:${col}`,
        "font-size:14px",
        "font-weight:700",
        "line-height:1.25",
        "background:rgba(255,255,255,0.92)",
        `border:1.5px solid ${col}`,
        "border-radius:6px",
        "padding:3px 7px",
        "max-width:44vw",
        "box-shadow:0 2px 8px rgba(0,0,0,0.22)",
        "transform:translateY(-40%)",
      ].join(";");
      layer.appendChild(box);
    }
  });

  layer.prepend(svg);
  root.appendChild(layer);

  // Floating control bar
  const bar = document.createElement("div");
  bar.style.cssText = [
    "position:fixed",
    "top:12px",
    "right:12px",
    "z-index:2147483647",
    "pointer-events:auto",
    "display:flex",
    "gap:6px",
    "background:#0d1117",
    "color:#fff",
    "border:1px solid #30363d",
    "border-radius:10px",
    "padding:6px 8px",
    "box-shadow:0 6px 20px rgba(0,0,0,0.45)",
    "font-size:12px",
  ].join(";");

  const toggleBtn = document.createElement("button");
  toggleBtn.textContent = "Gizle";
  toggleBtn.style.cssText = "background:#21262d;color:#fff;border:1px solid #30363d;border-radius:6px;padding:4px 8px;cursor:pointer;font-weight:600;";
  toggleBtn.onclick = () => {
    const hidden = layer.style.display === "none";
    layer.style.display = hidden ? "block" : "none";
    toggleBtn.textContent = hidden ? "Gizle" : "Göster";
  };

  const closeBtn = document.createElement("button");
  closeBtn.textContent = "✕ Kapat";
  closeBtn.style.cssText = "background:#da3633;color:#fff;border:none;border-radius:6px;padding:4px 8px;cursor:pointer;font-weight:600;";
  closeBtn.onclick = () => root.remove();

  bar.appendChild(toggleBtn);
  bar.appendChild(closeBtn);
  root.appendChild(bar);
  document.documentElement.appendChild(root);
}

function removeOverlayOnPage() {
  const old = document.getElementById("__pdf_ai_tab_overlay__");
  if (old) old.remove();
}

solveBtn.addEventListener("click", async () => {
  const baseUrl = serverUrlEl.value.trim().replace(/\/+$/, "");
  const password = passwordEl.value;
  const model = modelEl.value;
  const prompt = promptEl.value.trim();

  if (!baseUrl) {
    setStatus("Sunucu adresini girin.", "err");
    return;
  }
  saveSettings();

  solveBtn.disabled = true;
  solveBtn.textContent = "Analiz Ediliyor...";
  setStatus("Ekran görüntüsü alınıyor ve çözülüyor...");

  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || !tab.id) throw new Error("Aktif sekme bulunamadı.");

    const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, {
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
        prompt,
        custom_image_b64: dataUrl,
      }),
    });

    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || `Sunucu hatası (${res.status})`);
    }

    const annotations = Array.isArray(data.annotations) ? data.annotations : [];
    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: injectOverlayOnPage,
      args: [annotations, data.answer || ""],
    });

    const cleanAnswer = String(data.answer || "")
      .replace(/```kitap[\s\S]*?```/gi, "")
      .trim();
    setStatus(
      `✓ ${annotations.length} işaret sekme üzerine çizildi (${data.elapsed || 0}s).\n\n${cleanAnswer}`,
      "ok"
    );
  } catch (err) {
    setStatus(`Hata: ${err.message || String(err)}`, "err");
  } finally {
    solveBtn.disabled = false;
    solveBtn.textContent = "Sekmeyi Analiz Et & Üstüne Yaz";
  }
});

clearBtn.addEventListener("click", async () => {
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tab && tab.id) {
      await chrome.scripting.executeScript({
        target: { tabId: tab.id },
        func: removeOverlayOnPage,
      });
    }
    setStatus("Sekme üzerindeki çizimler temizlendi.");
  } catch (err) {
    setStatus(`Hata: ${err.message || String(err)}`, "err");
  }
});
