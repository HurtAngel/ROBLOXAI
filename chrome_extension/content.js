(() => {
  if (window.top !== window.self) return;
  if (document.getElementById("__pdf_ai_side_btn__")) return;

  const OVERLAY_ID = "__pdf_ai_tab_overlay__";
  let state = "idle"; // idle | solving | solved

  const btn = document.createElement("button");
  btn.id = "__pdf_ai_side_btn__";
  btn.textContent = "Çöz";
  btn.title = "Ekranı Çöz / Eski Haline Döndür";
  btn.style.cssText = [
    "position:fixed",
    "right:10px",
    "top:50%",
    "transform:translateY(-50%)",
    "z-index:2147483647",
    "background:#111827",
    "color:#fff",
    "border:1.5px solid #3b82f6",
    "border-radius:999px",
    "padding:10px 14px",
    "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif",
    "font-size:13px",
    "font-weight:700",
    "cursor:pointer",
    "box-shadow:0 6px 20px rgba(0,0,0,0.45)",
    "opacity:0.88",
    "transition:all 0.15s ease",
    "user-select:none",
  ].join(";");

  btn.addEventListener("mouseenter", () => { btn.style.opacity = "1"; });
  btn.addEventListener("mouseleave", () => { btn.style.opacity = "0.88"; });

  function removeOverlay() {
    const old = document.getElementById(OVERLAY_ID);
    if (old) old.remove();
  }

  function renderOverlay(annotations) {
    removeOverlay();
    const root = document.createElement("div");
    root.id = OVERLAY_ID;
    root.style.cssText = [
      "position:fixed",
      "inset:0",
      "z-index:2147483646",
      "pointer-events:none",
      "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif",
    ].join(";");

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
          lbl.style.cssText = `position:absolute;left:${mx}%;top:${my}%;color:${col};font-weight:700;font-size:13px;background:rgba(255,255,255,0.9);padding:1px 4px;border-radius:4px;transform:translate(4px,-10px);`;
          root.appendChild(lbl);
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
          "box-shadow:0 0 0 1px rgba(255,255,255,0.7)",
        ].join(";");
        root.appendChild(el);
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
        root.appendChild(box);
      }
    });

    root.prepend(svg);
    document.documentElement.appendChild(root);
  }

  function showToast(msg) {
    const t = document.createElement("div");
    t.textContent = msg;
    t.style.cssText = [
      "position:fixed",
      "right:16px",
      "bottom:16px",
      "z-index:2147483647",
      "background:#991b1b",
      "color:#fff",
      "padding:8px 12px",
      "border-radius:8px",
      "font-size:12px",
      "font-weight:600",
      "box-shadow:0 4px 12px rgba(0,0,0,0.4)",
    ].join(";");
    document.documentElement.appendChild(t);
    setTimeout(() => t.remove(), 3500);
  }

  btn.addEventListener("click", () => {
    if (state === "solving") return;

    if (state === "solved") {
      removeOverlay();
      state = "idle";
      btn.textContent = "Çöz";
      btn.style.background = "#111827";
      btn.style.borderColor = "#3b82f6";
      return;
    }

    state = "solving";
    btn.textContent = "Çözülüyor...";
    btn.style.background = "#1e3a8a";
    btn.style.opacity = "0.75";

    // Briefly hide button so it's not in the screenshot
    const prevDisplay = btn.style.visibility;
    btn.style.visibility = "hidden";

    requestAnimationFrame(() => {
      chrome.runtime.sendMessage({ action: "solve_tab" }, (resp) => {
        btn.style.visibility = prevDisplay || "visible";
        btn.style.opacity = "0.92";

        if (chrome.runtime.lastError) {
          state = "idle";
          btn.textContent = "Çöz";
          btn.style.background = "#111827";
          showToast("Eklenti hatası: " + chrome.runtime.lastError.message);
          return;
        }
        if (!resp || !resp.ok) {
          state = "idle";
          btn.textContent = "Çöz";
          btn.style.background = "#111827";
          showToast((resp && resp.error) || "Çözüm başarısız.");
          return;
        }

        renderOverlay(resp.annotations || []);
        state = "solved";
        btn.textContent = "Eski Hali";
        btn.style.background = "#166534";
        btn.style.borderColor = "#4ade80";
      });
    });
  });

  document.documentElement.appendChild(btn);
})();
