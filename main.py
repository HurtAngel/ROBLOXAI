from __future__ import annotations
# PDF AI Vision Solver (WearOS + Desktop)

import base64
import hashlib
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

import fitz  # PyMuPDF
import httpx
from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

# ==============================================================================
# CONFIGURATION (Direct as requested)
# ==============================================================================
SITE_PASSWORD = "456456456"
VENICE_API_KEY = "VENICE_INFERENCE_KEY_YMM8dq9zA1jFqtR0ud_DAzxB0gx-WogpOxHNYNWGdh"
VENICE_API_URL = "https://api.venice.ai/api/v1/chat/completions"

ALLOWED_MODELS = {
    "claude-haiku-5-5": {
        "id": "claude-haiku-5-5",
        "label": "Claude Haiku 5.5",
        "short": "Haiku 5.5",
        "reasoning_disabled": False,
    },
    "claude-opus-5-5": {
        "id": "claude-opus-5-5",
        "label": "Claude Opus 5.5",
        "short": "Opus 5.5",
        "reasoning_disabled": True,
    },
}

SESSION_TOKEN = hashlib.sha256(f"{SITE_PASSWORD}:pdf-ai-solver-v1".encode("utf-8")).hexdigest()

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
STORAGE_DIR = BASE_DIR / "pdf_storage"
CACHE_DIR = STORAGE_DIR / "page_cache"
META_FILE = STORAGE_DIR / "library.json"
HISTORY_FILE = STORAGE_DIR / "history.json"

STORAGE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

_META_LOCK = threading.Lock()
_HISTORY_LOCK = threading.Lock()
_MAX_PAGES_PER_SOLVE = 6
_MAX_CACHE_FILES = 180

SOLVER_SYSTEM_PROMPT = """Sen uzman bir ders kitabı, soru bankası ve sınav çözüm asistanısın.
Ana görevin (%99): Kullanıcının seçtiği PDF sayfa görüntüsündeki (veya yüklediği fotoğraftaki) soruyu/soruları eksiksiz çözmek veya kullanıcının verdiği özel komutu (özet, açıklama, araştırma, formül vb.) uygulamaktır.

GÖRSEL ANALİZ KURALLARI:
1. Görüntü her zaman birincil kaynaktır. Şekilleri, açıları, harfleri, kesirleri, üstleri, grafikleri, şıkları (A-B-C-D-E) ve soru numaralarını dikkatle oku.
2. Kullanıcı belirli bir soru numarası veya özel bir kısım belirttiyse SADECE o soruya odaklan. Belirtmediyse sayfadaki soruyu/soruları sırayla ve net biçimde çöz.

ÇIKTI FORMATI (SAAT / MOBİL / MASAÜSTÜ OKUNABİLİRLİK):
1. En üstte mutlaka net sonuç satırı ver:
   - Tek soruysa: **✅ CEVAP: [Şık veya Sonuç]** (örn: **✅ CEVAP: C (12)**)
   - Birden fazla soruysa: **✅ CEVAPLAR:** 1-C, 2-A, 3-D ...
2. Ardından kısa, net, adım adım çözümü yaz. Gereksiz laf kalabalığı yapma.
3. Matematiksel ifadelerde temiz gösterim kullan (ör. `√2`, `π`, `30°`, `x²`, ya da kısa LaTeX `$...$`).

GEOMETRİ, FİZİK VE ŞEKİL ÇİZİM MOTORU (INLINE SVG):
- Eğer soru bir **geometri sorusu** (üçgen, dik üçgen, ikizkenar/eşkenar, dörtgen, çember, açı, benzerlik, alan, analitik geometri, yardımcı çizgi gerektiren sorular) veya **şekil/grafik/vektör/devre** çizerek anlatılması gereken bir soruysa, cevabının içine mutlaka temiz, kendi kendine yeten bir ```svg ... ``` bloğu ekle!
- SVG çizim kuralları:
  * Her zaman `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 280">` kullan.
  * Koyu arka plan koy: `<rect width="360" height="280" rx="14" fill="#0b1120"/>`
  * Ana şekil kenarları net beyaz veya açık mavi olsun (`stroke="#e2e8f0"` veya `stroke="#38bdf8"`, `stroke-width="2.5"`, dolgu hafif `fill="rgba(56,189,248,0.09)"`).
  * Çözüm için çektiğin **yardımcı çizgiler** (yükseklik, dikme, açıortay, kenarortay, paralel doğru, uzantı) kesikli sarı/turuncu olsun (`stroke="#fbbf24"`, `stroke-dasharray="6,4"`, `stroke-width="2.3"`).
  * Bulunan sonuç / istenen kenar veya açı parlak yeşil olsun (`stroke="#4ade80"` / `fill="#4ade80"`).
  * Dik açıları küçük kare işaretiyle, açıları küçük yaylarla (`<path>`) göster.
  * Tüm köşe harflerini (`A, B, C, D, H...`), kenar uzunluklarını (`6`, `8`, `x = 10`) ve açıları (`30°`, `60°`, `90°`) çakışmayacak koordinatlara `font-family="sans-serif" font-size="14" font-weight="700"` ile yerleştir.
  * Tüm çizim `viewBox` içine bol kenar boşluğuyla (x: 35..325, y: 35..245) sığsın, taşmasın.
- Geometri veya görsel çizim gerektirmeyen düz sözel/tarih/edebiyat/paragraf sorularında boşuna SVG çizme; doğrudan net, temiz metin cevabı ver.

WEB ARAŞTIRMASI:
- Web araması açıksa güncel bilgileri veya kaynak doğrulamasını kullan ve cevabın sonunda kısa kaynak notu ekle.
- Türkçe yanıt ver (kullanıcı başka dil istemedikçe)."""

app = FastAPI(title="PDF AI Çözücü (WearOS + Desktop)")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==============================================================================
# STORAGE HELPERS
# ==============================================================================
def _load_library() -> list[dict[str, Any]]:
    with _META_LOCK:
        if not META_FILE.exists():
            return []
        try:
            items = json.loads(META_FILE.read_text(encoding="utf-8"))
        except Exception:
            items = []
        valid = [it for it in items if (STORAGE_DIR / f"{it.get('id')}.pdf").exists()]
        if len(valid) != len(items):
            META_FILE.write_text(json.dumps(valid, ensure_ascii=False, indent=2), encoding="utf-8")
        return valid


def _save_library(items: list[dict[str, Any]]) -> None:
    with _META_LOCK:
        META_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _get_pdf_meta(pdf_id: str) -> Optional[dict[str, Any]]:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", pdf_id or "")
    for item in _load_library():
        if item.get("id") == safe_id:
            return item
    return None


def _load_history() -> list[dict[str, Any]]:
    with _HISTORY_LOCK:
        if not HISTORY_FILE.exists():
            return []
        try:
            return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []


def _append_history(entry: dict[str, Any]) -> None:
    with _HISTORY_LOCK:
        items = []
        if HISTORY_FILE.exists():
            try:
                items = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
            except Exception:
                items = []
        items.insert(0, entry)
        items = items[:30]
        HISTORY_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _prune_cache() -> None:
    try:
        files = sorted(CACHE_DIR.glob("*.jpg"), key=lambda p: p.stat().st_mtime)
        if len(files) > _MAX_CACHE_FILES:
            for f in files[: len(files) - _MAX_CACHE_FILES]:
                f.unlink(missing_ok=True)
    except Exception:
        pass


# ==============================================================================
# AUTHENTICATION
# ==============================================================================
def _is_authenticated(request: Request, x_auth_token: Optional[str] = Header(None)) -> bool:
    token = x_auth_token or request.cookies.get("pdf_ai_auth") or request.query_params.get("token")
    return token == SESSION_TOKEN


def require_auth(request: Request, x_auth_token: Optional[str] = Header(None)) -> None:
    if not _is_authenticated(request, x_auth_token):
        raise HTTPException(status_code=401, detail="Şifre doğrulaması gerekli.")


class LoginBody(BaseModel):
    password: str


@app.post("/api/auth/login")
async def login(body: LoginBody):
    if (body.password or "").strip() != SITE_PASSWORD:
        raise HTTPException(status_code=401, detail="Hatalı şifre!")
    res = JSONResponse({"ok": True, "token": SESSION_TOKEN})
    res.set_cookie(
        key="pdf_ai_auth",
        value=SESSION_TOKEN,
        httponly=False,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )
    return res


@app.get("/api/auth/check")
async def auth_check(request: Request, x_auth_token: Optional[str] = Header(None)):
    return {"authenticated": _is_authenticated(request, x_auth_token)}


@app.post("/api/auth/logout")
async def logout():
    res = JSONResponse({"ok": True})
    res.delete_cookie("pdf_ai_auth")
    return res


# ==============================================================================
# PDF RENDERING & PAGE PARSING
# ==============================================================================
def _crop_rect(rect: fitz.Rect, crop: str) -> fitz.Rect:
    w, h = rect.width, rect.height
    x0, y0 = rect.x0, rect.y0
    c = (crop or "full").lower().strip()
    if c == "top":
        return fitz.Rect(x0, y0, x0 + w, y0 + h * 0.54)
    if c == "bottom":
        return fitz.Rect(x0, y0 + h * 0.46, x0 + w, y0 + h)
    if c == "left":
        return fitz.Rect(x0, y0, x0 + w * 0.54, y0 + h)
    if c == "right":
        return fitz.Rect(x0 + w * 0.46, y0, x0 + w, y0 + h)
    if c == "tl":
        return fitz.Rect(x0, y0, x0 + w * 0.54, y0 + h * 0.54)
    if c == "tr":
        return fitz.Rect(x0 + w * 0.46, y0, x0 + w, y0 + h * 0.54)
    if c == "bl":
        return fitz.Rect(x0, y0 + h * 0.46, x0 + w * 0.54, y0 + h)
    if c == "br":
        return fitz.Rect(x0 + w * 0.46, y0 + h * 0.46, x0 + w, y0 + h)
    return rect


def render_pdf_page_jpeg(
    pdf_id: str,
    page_num: int,
    dpi: int = 150,
    crop: str = "full",
    max_edge: int = 1600,
    quality: int = 86,
) -> bytes:
    dpi = max(72, min(260, int(dpi)))
    crop_clean = re.sub(r"[^a-z]", "", (crop or "full").lower()) or "full"
    cache_key = f"{pdf_id}_p{page_num}_d{dpi}_{crop_clean}_m{max_edge}.jpg"
    cache_path = CACHE_DIR / cache_key
    if cache_path.exists():
        return cache_path.read_bytes()

    pdf_path = STORAGE_DIR / f"{pdf_id}.pdf"
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail="PDF dosyası bulunamadı.")

    with fitz.open(pdf_path) as doc:
        if page_num < 1 or page_num > doc.page_count:
            raise HTTPException(status_code=400, detail=f"Geçersiz sayfa: {page_num} (1-{doc.page_count})")
        page = doc.load_page(page_num - 1)
        clip = _crop_rect(page.rect, crop_clean)
        zoom = dpi / 72.0
        est_w = clip.width * zoom
        est_h = clip.height * zoom
        longest = max(est_w, est_h, 1.0)
        if longest > max_edge:
            zoom *= max_edge / longest
        mat = fitz.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, clip=clip, alpha=False)
        jpg_bytes = pix.tobytes("jpeg", jpg_quality=quality)

    try:
        cache_path.write_bytes(jpg_bytes)
        _prune_cache()
    except Exception:
        pass
    return jpg_bytes


def extract_page_text_hint(pdf_id: str, page_num: int, crop: str = "full") -> str:
    pdf_path = STORAGE_DIR / f"{pdf_id}.pdf"
    if not pdf_path.exists():
        return ""
    try:
        with fitz.open(pdf_path) as doc:
            if page_num < 1 or page_num > doc.page_count:
                return ""
            page = doc.load_page(page_num - 1)
            clip = _crop_rect(page.rect, crop)
            txt = page.get_text("text", clip=clip) or ""
            txt = re.sub(r"\s+\n", "\n", txt).strip()
            return txt[:2500]
    except Exception:
        return ""


def parse_pages_spec(spec: str, max_page: int) -> list[int]:
    if not spec or not spec.strip():
        return [1]
    result: list[int] = []
    seen: set[int] = set()
    parts = re.split(r"[,;\s]+", spec.strip())
    for part in parts:
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            if bounds[0].isdigit() and bounds[1].isdigit():
                a, b = int(bounds[0]), int(bounds[1])
                if a > b:
                    a, b = b, a
                for p in range(max(1, a), min(max_page, b) + 1):
                    if p not in seen:
                        seen.add(p)
                        result.append(p)
                    if len(result) >= _MAX_PAGES_PER_SOLVE:
                        return result
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= max_page and p not in seen:
                seen.add(p)
                result.append(p)
                if len(result) >= _MAX_PAGES_PER_SOLVE:
                    return result
    return result


# ==============================================================================
# PDF ENDPOINTS
# ==============================================================================
@app.get("/api/pdfs", dependencies=[Depends(require_auth)])
async def list_pdfs():
    return {"pdfs": _load_library(), "models": list(ALLOWED_MODELS.values())}


@app.post("/api/pdfs/upload", dependencies=[Depends(require_auth)])
async def upload_pdf(file: UploadFile = File(...)):
    orig_name = Path(file.filename or "kitap.pdf").name
    if not orig_name.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Sadece .pdf dosyaları yüklenebilir.")

    pdf_id = uuid.uuid4().hex[:12]
    dest_path = STORAGE_DIR / f"{pdf_id}.pdf"
    total_size = 0

    try:
        with dest_path.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)  # 1MB streaming chunks for huge textbooks
                if not chunk:
                    break
                out.write(chunk)
                total_size += len(chunk)
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Yükleme hatası: {exc}")
    finally:
        await file.close()

    if total_size == 0:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Boş dosya yüklendi.")

    try:
        with fitz.open(dest_path) as doc:
            page_count = doc.page_count
            if page_count < 1:
                raise ValueError("PDF sayfası bulunamadı.")
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Geçersiz veya bozuk PDF: {exc}")

    entry = {
        "id": pdf_id,
        "filename": orig_name,
        "page_count": page_count,
        "size_bytes": total_size,
        "uploaded_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    lib = _load_library()
    lib.insert(0, entry)
    _save_library(lib)
    return entry


@app.delete("/api/pdfs/{pdf_id}", dependencies=[Depends(require_auth)])
async def delete_pdf(pdf_id: str):
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", pdf_id or "")
    lib = _load_library()
    new_lib = [it for it in lib if it.get("id") != safe_id]
    _save_library(new_lib)
    (STORAGE_DIR / f"{safe_id}.pdf").unlink(missing_ok=True)
    for cached in CACHE_DIR.glob(f"{safe_id}_*.jpg"):
        cached.unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/pdfs/{pdf_id}/page/{page_num}", dependencies=[Depends(require_auth)])
async def get_pdf_page(
    pdf_id: str,
    page_num: int,
    dpi: int = Query(140, ge=72, le=240),
    crop: str = Query("full"),
):
    meta = _get_pdf_meta(pdf_id)
    if not meta:
        raise HTTPException(status_code=404, detail="PDF bulunamadı.")
    jpg = render_pdf_page_jpeg(meta["id"], page_num, dpi=dpi, crop=crop, max_edge=1400, quality=84)
    return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=3600"})


@app.get("/api/pdfs/{pdf_id}/search", dependencies=[Depends(require_auth)])
async def search_pdf(pdf_id: str, q: str = Query(..., min_length=2)):
    meta = _get_pdf_meta(pdf_id)
    if not meta:
        raise HTTPException(status_code=404, detail="PDF bulunamadı.")
    needle = q.strip().lower()
    pdf_path = STORAGE_DIR / f"{meta['id']}.pdf"
    matches: list[dict[str, Any]] = []
    with fitz.open(pdf_path) as doc:
        for idx in range(doc.page_count):
            text = doc.load_page(idx).get_text("text") or ""
            pos = text.lower().find(needle)
            if pos != -1:
                start = max(0, pos - 40)
                end = min(len(text), pos + len(needle) + 80)
                snippet = re.sub(r"\s+", " ", text[start:end]).strip()
                matches.append({"page": idx + 1, "snippet": snippet})
                if len(matches) >= 25:
                    break
    return {"query": q, "matches": matches}


# ==============================================================================
# VENICE.AI VISION SOLVER
# ==============================================================================
class SolveRequest(BaseModel):
    pdf_id: Optional[str] = None
    pages: str = "1"
    crop: str = "full"
    question_no: str = ""
    prompt: str = ""
    model: str = "claude-haiku-5-5"
    web_search: str = "off"  # off | auto | on
    custom_image_b64: Optional[str] = None  # optional direct photo data URL
    follow_up_history: list[dict[str, str]] = []


async def _call_venice(payload: dict[str, Any]) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {VENICE_API_KEY}",
        "Content-Type": "application/json",
    }
    timeout = httpx.Timeout(connect=20.0, read=180.0, write=60.0, pool=20.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(VENICE_API_URL, json=payload, headers=headers)
        if resp.status_code == 400 and payload.get("model") == "claude-opus-5-5":
            # Fallback if a specific extra thinking flag is rejected, keeping reasoning=False strictly set
            retry_payload = dict(payload)
            vp = dict(retry_payload.get("venice_parameters") or {})
            vp.pop("disable_thinking", None)
            vp.pop("strip_thinking_response", None)
            retry_payload["venice_parameters"] = vp
            retry_payload["reasoning"] = {"enabled": False}
            resp2 = await client.post(VENICE_API_URL, json=retry_payload, headers=headers)
            if resp2.status_code < 400:
                return resp2.json()
            try:
                err_txt = resp2.text[:600]
            except Exception:
                err_txt = f"HTTP {resp2.status_code}"
            raise HTTPException(status_code=502, detail=f"Venice API Hatası ({resp2.status_code}): {err_txt}")

        if resp.status_code >= 400:
            try:
                err_txt = resp.text[:600]
            except Exception:
                err_txt = f"HTTP {resp.status_code}"
            raise HTTPException(status_code=502, detail=f"Venice API Hatası ({resp.status_code}): {err_txt}")

        return resp.json()


@app.post("/api/solve", dependencies=[Depends(require_auth)])
async def solve(req: SolveRequest):
    t0 = time.time()
    model = req.model if req.model in ALLOWED_MODELS else "claude-haiku-5-5"
    web_search = req.web_search if req.web_search in ("off", "auto", "on") else "off"

    user_content: list[dict[str, Any]] = []
    selected_pages: list[int] = []
    pdf_name = ""
    text_hints: list[str] = []

    if req.pdf_id:
        meta = _get_pdf_meta(req.pdf_id)
        if not meta:
            raise HTTPException(status_code=404, detail="Seçilen PDF bulunamadı.")
        pdf_name = meta["filename"]
        selected_pages = parse_pages_spec(req.pages, meta["page_count"])
        if not selected_pages:
            raise HTTPException(
                status_code=400,
                detail=f"Geçerli sayfa numarası girin (1 - {meta['page_count']}).",
            )
        for p in selected_pages:
            # High quality image for crisp geometry numbers/angles
            jpg = render_pdf_page_jpeg(
                meta["id"],
                p,
                dpi=190,
                crop=req.crop,
                max_edge=1568,
                quality=88,
            )
            b64 = base64.b64encode(jpg).decode("ascii")
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/jpeg;base64,{b64}",
                        "detail": "high",
                    },
                }
            )
            hint = extract_page_text_hint(meta["id"], p, crop=req.crop)
            if hint:
                text_hints.append(f"[Sayfa {p} gömülü metin ipucu]:\n{hint}")

    if req.custom_image_b64 and req.custom_image_b64.startswith("data:image/"):
        user_content.append(
            {
                "type": "image_url",
                "image_url": {
                    "url": req.custom_image_b64,
                    "detail": "high",
                },
            }
        )

    prompt_parts: list[str] = []
    if pdf_name:
        crop_info = f" (Bölge: {req.crop})" if req.crop and req.crop != "full" else ""
        prompt_parts.append(f"Kaynak PDF: {pdf_name} | Seçilen Sayfa(lar): {', '.join(map(str, selected_pages))}{crop_info}")
    if req.question_no.strip():
        prompt_parts.append(f"ODAKLANILACAK SORU NO: {req.question_no.strip()}")

    user_prompt = req.prompt.strip()
    if user_prompt:
        prompt_parts.append(f"KULLANICI KOMUTU:\n{user_prompt}")
    else:
        if req.question_no.strip():
            prompt_parts.append(
                f"Görseldeki {req.question_no.strip()} numaralı soruyu dikkatlice incele, doğru cevabı en üstte net şekilde ver, adım adım çöz ve geometri/şekil gerektiriyorsa temiz SVG çizimi ekle."
            )
        else:
            prompt_parts.append(
                "Gönderilen sayfa görselindeki soruyu/soruları dikkatlice incele, doğru cevabı en üstte net şekilde ver, adım adım çöz ve geometri/şekil gerektiriyorsa temiz SVG çizimi ekle."
            )

    if text_hints:
        prompt_parts.append("\n---\n(Not: Aşağıdaki metin sadece yardımcı ipucudur, asıl doğruluk görseldedir.)\n" + "\n\n".join(text_hints[:3]))

    # Put text instruction first followed by images
    final_user_content: list[dict[str, Any]] = [{"type": "text", "text": "\n\n".join(prompt_parts)}] + user_content

    if not user_content and not user_prompt:
        raise HTTPException(status_code=400, detail="En az bir PDF sayfası, fotoğraf veya metin komutu seçin.")

    messages: list[dict[str, Any]] = [{"role": "system", "content": SOLVER_SYSTEM_PROMPT}]
    for turn in (req.follow_up_history or [])[-6:]:
        role = turn.get("role")
        content = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:6000]})
    messages.append({"role": "user", "content": final_user_content if user_content else "\n\n".join(prompt_parts)})

    venice_parameters: dict[str, Any] = {
        "include_venice_system_prompt": False,
        "enable_web_search": web_search,
    }
    if web_search in ("auto", "on"):
        venice_parameters["enable_web_citations"] = True

    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": 4096,
        "temperature": 0.2,
        "venice_parameters": venice_parameters,
    }

    # Explicit user requirement: if model is claude-opus-5-5, add reasoning parameter and set false
    if model == "claude-opus-5-5":
        payload["reasoning"] = {"enabled": False}
        payload["venice_parameters"]["disable_thinking"] = True
        payload["venice_parameters"]["strip_thinking_response"] = True

    data = await _call_venice(payload)
    choices = data.get("choices") or []
    answer = ""
    if choices:
        msg = choices[0].get("message") or {}
        raw_content = msg.get("content")
        if isinstance(raw_content, str):
            answer = raw_content
        elif isinstance(raw_content, list):
            answer = "\n".join(
                part.get("text", "") for part in raw_content if isinstance(part, dict) and part.get("type") == "text"
            )
    # Strip any stray <think>...</think> blocks if returned
    answer = re.sub(r"<think>[\s\S]*?</think>", "", answer).strip()

    citations = []
    vp_resp = data.get("venice_parameters") or {}
    if isinstance(vp_resp.get("web_search_citations"), list):
        citations = vp_resp["web_search_citations"]

    elapsed = round(time.time() - t0, 2)
    usage = data.get("usage") or {}

    record = {
        "id": uuid.uuid4().hex[:10],
        "created_at": time.strftime("%H:%M:%S"),
        "pdf_id": req.pdf_id or "",
        "pdf_name": pdf_name or ("Fotoğraf" if req.custom_image_b64 else "Genel Soru"),
        "pages": selected_pages,
        "crop": req.crop,
        "question_no": req.question_no.strip(),
        "prompt": user_prompt,
        "model": model,
        "reasoning_disabled": model == "claude-opus-5-5",
        "web_search": web_search,
        "elapsed": elapsed,
        "usage": usage,
        "citations": citations,
        "answer": answer,
    }
    _append_history(record)
    return record


@app.get("/api/history", dependencies=[Depends(require_auth)])
async def get_history():
    return {"history": _load_history()}


@app.delete("/api/history", dependencies=[Depends(require_auth)])
async def clear_history():
    with _HISTORY_LOCK:
        HISTORY_FILE.write_text("[]", encoding="utf-8")
    return {"ok": True}


# ==============================================================================
# FRONTEND SERVING
# ==============================================================================
@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")


@app.get("/health")
async def health():
    return {"ok": True, "models": list(ALLOWED_MODELS.keys())}
