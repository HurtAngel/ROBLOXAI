const VENICE_API_KEY = "VENICE_INFERENCE_KEY_YMM8dq9zA1jFqtR0ud_DAzxB0gx-WogpOxHNYNWGdh";
const VENICE_API_URL = "https://api.venice.ai/api/v1/chat/completions";

const SOLVER_SYSTEM_PROMPT = `Sen ultra-kısa ve net bir sınav/ders çözüm asistanısın.
Görevin (%99): Gönderilen ekran görüntüsündeki HER sorunun DOĞRUDAN CEVABINI en üste yazmak, altına sadece kağıda yazılacak 1-2 satır ana işlemi koymak ve sayfa üzeri notları üretmek.

KESİN ÇIKTI KURALI (HER SORU İÇİN SABİT FORMAT — UZATMA YASAK):
1. Sayfadaki HER soru için mutlaka şu 2 parçalı formatı kullan (CEVAP HER ZAMAN EN ÜSTTE):
   **CEVAP 1: C (12)**
   • \`x² + 8² = 17² → x = 15\`

   **CEVAP 2: A**
   • \`F = m·a → 20 = 4·a → a = 5\`

   (Tek soru varsa sadece **CEVAP: C (12)** yaz.)
2. **UZUN ÇÖZÜM YASAK:** Soru başına en fazla **1–2 kısa satır** (maksimum 15–20 kelime) yaz!
   - Toplama, çıkarma, sadeleştirme, içler dışlar gibi basit ara işlemleri ASLA yazma.
   - "Verilenler:", "İstenen:", "Çözüm Adımları:" gibi başlıklar veya uzun cümleler kurma.
   - Kullanıcı özellikle "detaylı anlat" demedikçe sadece ana formül/denklem + sonucu yaz.
3. Matematikte kısa ve okunaklı yaz (\`√2\`, \`π\`, \`30°\`, \`x²\`).

KİTABA YAZILACAK (SAYFA ÜZERİ ÖĞRENCİ NOTU — ZORUNLU):
- Her zaman cevabının en sonuna tek bir \`\`\`kitap ... \`\`\` JSON bloğu ekle. Bu blok, gönderilen ekran görüntüsünün BİREBİR ÜZERİNE öğrencinin tükenmez kalemle yazacağı en kısa ve ikna edici çözümü çizer!
- Koordinatlar gönderilen görüntünün **%0 – %100** aralığındadır (\`x\`: soldan sağa yüzde, \`y\`: yukarıdan aşağıya yüzde).
- Mümkün olduğunca sorunun hemen altındaki/üstündeki/yanındaki **boş beyaz alana** yerleştir, yazının üstüne bindirme!
- Format (geçerli JSON, ters eğik çizgi kullanma):
\`\`\`kitap
{
  "annotations": [
    {"type": "line", "x1": 28, "y1": 24, "x2": 28, "y2": 39, "dashed": true, "label": "h", "color": "red"},
    {"type": "text", "x": 18, "y": 46, "text": "x² + 8² = 17² → x = 15", "color": "blue"},
    {"type": "text", "x": 18, "y": 51, "text": "Alan = (15·8)/2 = 60", "color": "blue"},
    {"type": "circle", "x": 21, "y": 64, "r": 2.2, "color": "red"}
  ]
}
\`\`\`
- Kurallar:
  * \`text\`: Öğrencinin kağıda yazacağı en kısa 1–3 satır (ara toplama/çıkarmaları yazma).
  * \`circle\`: Doğru şıkkın (A, B, C, D, E) harfinin tam üstünü yuvarlak içine al (\`r\`: 1.8–2.8 arası).
  * \`line\`: Sadece geometri/şekil üzerinde yardımcı çizgi (dikme, uzantı, paralel) gerekiyorsa kullan.
  * \`color\`: \`"blue"\` (çözüm yazısı), \`"red"\` (doğru şık / yardımcı çizgi), \`"green"\` (sonuç vurgusu).
- Türkçe yanıt ver.`;

function extractKitapAnnotations(answer) {
  if (!answer) return [];
  const regex = /```(?:kitap|json)\s*([\s\S]*?)```/gi;
  let m;
  while ((m = regex.exec(answer)) !== null) {
    const raw = (m[1] || "").trim();
    if (!raw || !raw.includes("annotations")) continue;
    const candidates = [
      raw,
      raw.replace(/\\(?!["\\/bfnrtu])/g, "\\\\"),
      raw.replace(/\\(?!["\\/bfnrtu])/g, "\\\\").replace(/,\s*([}\]])/g, "$1"),
    ];
    for (const cand of candidates) {
      try {
        const data = JSON.parse(cand);
        if (data && Array.isArray(data.annotations) && data.annotations.length > 0) {
          return data.annotations.filter((a) => a && typeof a === "object");
        }
      } catch (_) {}
    }
  }

  // Fallback: extract CEVAP / bullet lines so the screen is never blank
  const fallback = [];
  let y = 6;
  for (const rawLine of answer.split(/\r?\n/)) {
    const ln = rawLine.trim();
    if (!ln || ln.startsWith("```")) continue;
    const clean = ln.replace(/[`*]/g, "").trim();
    if (!clean) continue;
    const isCevap = clean.toUpperCase().startsWith("CEVAP");
    if (isCevap || clean.startsWith("•") || clean.startsWith("-")) {
      fallback.push({
        type: "text",
        x: 4,
        y,
        text: clean.slice(0, 110),
        color: isCevap ? "red" : "blue",
      });
      y += 4.5;
      if (y > 90) break;
    }
  }
  return fallback;
}

async function callVenice(imageDataUrl, model, userPrompt) {
  const promptText = userPrompt
    ? `Ekrandaki soruları çöz.\nKULLANICI KOMUTU:\n${userPrompt}`
    : "Gönderilen ekran görüntüsündeki soruyu/soruları dikkatlice incele, doğru cevabı en üstte net şekilde ver, 1-2 satır kısa çöz ve mutlaka ```kitap ... ``` JSON anotasyonlarını üret.";

  const payload = {
    model: model || "claude-haiku-5-5",
    messages: [
      { role: "system", content: SOLVER_SYSTEM_PROMPT },
      {
        role: "user",
        content: [
          { type: "text", text: promptText },
          { type: "image_url", image_url: { url: imageDataUrl, detail: "high" } },
        ],
      },
    ],
    max_completion_tokens: 4096,
    temperature: 0.2,
    venice_parameters: {
      include_venice_system_prompt: false,
      enable_web_search: "off",
    },
  };

  if (payload.model === "claude-opus-5-5") {
    payload.reasoning = { enabled: false };
    payload.venice_parameters.disable_thinking = true;
    payload.venice_parameters.strip_thinking_response = true;
  }

  let resp = await fetch(VENICE_API_URL, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${VENICE_API_KEY}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  if (resp.status === 400 && payload.model === "claude-opus-5-5") {
    delete payload.venice_parameters.disable_thinking;
    delete payload.venice_parameters.strip_thinking_response;
    resp = await fetch(VENICE_API_URL, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${VENICE_API_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
    });
  }

  if (!resp.ok) {
    const errTxt = await resp.text().catch(() => `HTTP ${resp.status}`);
    throw new Error(`Venice API Hatası (${resp.status}): ${errTxt.slice(0, 250)}`);
  }

  const data = await resp.json();
  const choice = (data.choices && data.choices[0]) || {};
  const msg = choice.message || {};
  let answer = "";
  if (typeof msg.content === "string") {
    answer = msg.content;
  } else if (Array.isArray(msg.content)) {
    answer = msg.content
      .filter((p) => p && p.type === "text")
      .map((p) => p.text || "")
      .join("\n");
  }
  answer = answer.replace(/<think>[\s\S]*?<\/think>/g, "").trim();
  return {
    answer,
    annotations: extractKitapAnnotations(answer),
  };
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || msg.action !== "solve_tab") return;

  (async () => {
    try {
      const cfg = await chrome.storage.local.get(["model", "prompt"]);
      const model = msg.model || cfg.model || "claude-haiku-5-5";
      const prompt = msg.prompt || cfg.prompt || "";

      const windowId = sender.tab ? sender.tab.windowId : undefined;
      const dataUrl = await chrome.tabs.captureVisibleTab(windowId, {
        format: "jpeg",
        quality: 88,
      });

      const result = await callVenice(dataUrl, model, prompt);
      sendResponse({
        ok: true,
        annotations: result.annotations,
        answer: result.answer,
      });
    } catch (err) {
      sendResponse({
        ok: false,
        error: err.message || String(err),
      });
    }
  })();

  return true;
});
