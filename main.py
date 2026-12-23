from __future__ import annotations
# PDF AI Vision Solver (WearOS + Desktop)

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import secrets
import threading
import time
import uuid
import zipfile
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
DAILY_USER_PAGE_LIMIT = 30
VENICE_API_KEY = "VENICE_INFERENCE_KEY_YMM8dq9zA1jFqtR0ud_DAzxB0gx-WogpOxHNYNWGdh"
VENICE_API_URL = "https://api.venice.ai/api/v1/chat/completions"

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://u_dsrlrq:PFlZwJrVetRx@sql.freedb.tech:5432/freedb_kwixmoro",
)

try:
    import psycopg
    from psycopg.types.json import Jsonb
except Exception:
    psycopg = None
    Jsonb = None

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
_MAX_PAGES_PER_SOLVE = 10
_MAX_CACHE_FILES = 180
SOLVED_DIR = STORAGE_DIR / "solved"
SOLVED_DIR.mkdir(parents=True, exist_ok=True)

SOLVER_SYSTEM_PROMPT = """Sen ultra-kısa ve net bir sınav/ders çözüm asistanısın.
Görevin (%99): Seçilen PDF sayfa görüntüsündeki (veya fotoğraftaki) HER sorunun DOĞRUDAN CEVABINI en üste yazmak, altına sadece kağıda yazılacak 1-2 satır ana işlemi koymak ve sayfa üzeri notları üretmek.

KESİN ÇIKTI KURALI (HER SORU İÇİN SABİT FORMAT — UZATMA YASAK):
1. Sayfadaki HER soru için mutlaka şu 2 parçalı formatı kullan (CEVAP HER ZAMAN EN ÜSTTE):
   **CEVAP 1: C (12)**
   • `x² + 8² = 17² → x = 15`

   **CEVAP 2: A**
   • `F = m·a → 20 = 4·a → a = 5`

   (Tek soru varsa sadece **CEVAP: C (12)** yaz.)
2. **UZUN ÇÖZÜM YASAK:** Soru başına en fazla **1–2 kısa satır** (maksimum 15–20 kelime) yaz!
   - Toplama, çıkarma, sadeleştirme, içler dışlar gibi basit ara işlemleri ASLA yazma.
   - "Verilenler:", "İstenen:", "Çözüm Adımları:" gibi başlıklar veya uzun cümleler kurma.
   - Kullanıcı özellikle "detaylı anlat" demedikçe sadece ana formül/denklem + sonucu yaz.
3. Matematikte kısa ve okunaklı yaz (`√2`, `π`, `30°`, `x²` veya kısa `$...$`).

GEOMETRİ / ŞEKİL ÇİZİMİ (INLINE SVG):
- Soru **geometri** (üçgen, dik üçgen, çember, açı, benzerlik, alan, yardımcı çizgi) veya şekil gerektiren fizik/grafik sorusuysa cevabın içine tek bir ```svg ... ``` bloğu ekle.
- SVG Kuralları:
  * `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 260">`
  * Arka plan: `<rect width="360" height="260" rx="12" fill="#090b10"/>`
  * Ana şekil: `stroke="#f8fafc"` veya `#60a5fa`, `stroke-width="2.4"`, `fill="rgba(96,165,250,0.08)"`.
  * Yardımcı çizgiler: kesikli `#fbbf24` (`stroke-dasharray="5,4"`). Bulunan sonuç: `#4ade80`.
  * Köşe harfleri, kenar uzunlukları ve açılar taşmayacak şekilde (x: 35..325, y: 30..230) yazılsın.

KİTABA YAZILACAK (SAYFA ÜZERİ ÖĞRENCİ NOTU — ZORUNLU):
- Her zaman cevabının en sonuna tek bir ```kitap ... ``` JSON bloğu ekle. Bu blok, gönderilen sayfa görüntüsünün BİREBİR ÜZERİNE öğrencinin tükenmez kalemle yazacağı en kısa ve ikna edici çözümü çizer!
- Koordinatlar gönderilen görüntünün **%0 – %100** aralığındadır (`x`: soldan sağa yüzde, `y`: yukarıdan aşağıya yüzde).
- Mümkün olduğunca sorunun hemen altındaki/üstündeki/yanındaki **boş beyaz alana** yerleştir, yazının üstüne bindirme!
- Format (geçerli JSON):
```kitap
{
  "annotations": [
    {"type": "line", "x1": 28, "y1": 24, "x2": 28, "y2": 39, "dashed": true, "label": "h", "color": "red"},
    {"type": "text", "x": 18, "y": 46, "text": "x² + 8² = 17² → x = 15", "color": "blue"},
    {"type": "text", "x": 18, "y": 51, "text": "Alan = (15·8)/2 = 60", "color": "blue"},
    {"type": "circle", "x": 21, "y": 64, "r": 2.2, "color": "red"}
  ]
}
```
- Kurallar:
  * `text`: Öğrencinin kitaba yazacağı en kısa, hocayı/kendini ikna edici 1–3 satır (her satır ayrı `text` öğesi olabilir, `y` araları ~4-5 birim). Ara toplama/çıkarmaları yazma!
  * `circle`: Doğru şıkkın (A, B, C, D, E) harfinin tam üstünü yuvarlak içine al (`r`: 1.8–2.8 arası).
  * `line`: Sadece geometri/şekil üzerinde yardımcı çizgi (dikme, uzantı, paralel) gerekiyorsa kullan; gerekmiyorsa ekleme.
  * `color`: `"blue"` (çözüm yazısı), `"red"` (doğru şık / yardımcı çizgi), `"green"` (sonuç vurgusu).

WEB ARAŞTIRMASI:
- Web araması açıksa doğrulanmış bilgiyi kullan ve en alta tek satır kaynak linki ekle.
- Türkçe yanıt ver."""

app = FastAPI(title="PDF AI Çözücü (WearOS + Desktop)")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==============================================================================
# STORAGE HELPERS (PostgreSQL + Local JSON Fallback)
# ==============================================================================
_DB_READY = False
_DB_INIT_LOCK = threading.Lock()


def _get_db_conn():
    if psycopg is None or not DATABASE_URL:
        return None
    return psycopg.connect(DATABASE_URL, connect_timeout=5)


def _init_db() -> bool:
    global _DB_READY
    if _DB_READY:
        return True
    if psycopg is None or not DATABASE_URL:
        return False
    with _DB_INIT_LOCK:
        if _DB_READY:
            return True
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS pdf_library (
                            id TEXT PRIMARY KEY,
                            filename TEXT NOT NULL,
                            page_count INTEGER NOT NULL,
                            size_bytes BIGINT NOT NULL,
                            uploaded_at TEXT NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        )
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS solve_history (
                            id SERIAL PRIMARY KEY,
                            entry JSONB NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        )
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS one_time_codes (
                            code TEXT PRIMARY KEY,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                            used_at TIMESTAMPTZ NULL,
                            used_by_token TEXT NULL
                        )
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS user_devices (
                            token TEXT PRIMARY KEY,
                            code_used TEXT NOT NULL,
                            daily_limit INTEGER NOT NULL DEFAULT 30,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        )
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS user_daily_usage (
                            token TEXT NOT NULL,
                            usage_date TEXT NOT NULL,
                            pages_used INTEGER NOT NULL DEFAULT 0,
                            PRIMARY KEY (token, usage_date)
                        )
                        """
                    )
                    cur.execute(
                        """
                        CREATE TABLE IF NOT EXISTS pdf_files (
                            id TEXT PRIMARY KEY,
                            content BYTEA NOT NULL,
                            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                        )
                        """
                    )
                conn.commit()
            _DB_READY = True
            return True
        except Exception as exc:
            print(f"[DB] PostgreSQL bağlantısı kurulamadı, JSON fallback kullanılıyor: {exc}")
            return False


def _save_pdf_bytes(pdf_id: str, pdf_path: Path) -> bool:
    if not _init_db():
        return False
    try:
        raw = pdf_path.read_bytes()
        with _get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO pdf_files (id, content)
                    VALUES (%s, %s)
                    ON CONFLICT (id) DO UPDATE SET content = EXCLUDED.content
                    """,
                    (pdf_id, raw),
                )
            conn.commit()
        return True
    except Exception as exc:
        print(f"[DB] pdf_files yazma hatası ({pdf_id}): {exc}")
        return False


def _delete_pdf_bytes(pdf_id: str) -> None:
    if not _init_db():
        return
    try:
        with _get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM pdf_files WHERE id = %s", (pdf_id,))
            conn.commit()
    except Exception as exc:
        print(f"[DB] pdf_files silme hatası ({pdf_id}): {exc}")


def _ensure_pdf_local(pdf_id: str) -> Path:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", pdf_id or "")
    pdf_path = STORAGE_DIR / f"{safe_id}.pdf"
    if pdf_path.exists():
        return pdf_path
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT content FROM pdf_files WHERE id = %s", (safe_id,))
                    row = cur.fetchone()
            if row and row[0]:
                pdf_path.write_bytes(bytes(row[0]))
                return pdf_path
        except Exception as exc:
            print(f"[DB] pdf_files okuma hatası ({safe_id}): {exc}")
    return pdf_path


def _load_library() -> list[dict[str, Any]]:
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT l.id, l.filename, l.page_count, l.size_bytes, l.uploaded_at, "
                        "(f.id IS NOT NULL) AS in_db "
                        "FROM pdf_library l "
                        "LEFT JOIN pdf_files f ON f.id = l.id "
                        "ORDER BY l.created_at DESC"
                    )
                    rows = cur.fetchall()
            items = []
            for r in rows:
                it = {
                    "id": r[0],
                    "filename": r[1],
                    "page_count": r[2],
                    "size_bytes": r[3],
                    "uploaded_at": r[4],
                }
                if r[5] or (STORAGE_DIR / f"{it['id']}.pdf").exists():
                    items.append(it)
            return items
        except Exception as exc:
            print(f"[DB] pdf_library okuma hatası: {exc}")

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
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    ids = [it.get("id") for it in items if it.get("id")]
                    if ids:
                        cur.execute("DELETE FROM pdf_library WHERE NOT (id = ANY(%s))", (ids,))
                    else:
                        cur.execute("DELETE FROM pdf_library")
                    for it in items:
                        cur.execute(
                            """
                            INSERT INTO pdf_library (id, filename, page_count, size_bytes, uploaded_at)
                            VALUES (%s, %s, %s, %s, %s)
                            ON CONFLICT (id) DO UPDATE SET
                                filename = EXCLUDED.filename,
                                page_count = EXCLUDED.page_count,
                                size_bytes = EXCLUDED.size_bytes,
                                uploaded_at = EXCLUDED.uploaded_at
                            """,
                            (
                                it["id"],
                                it["filename"],
                                int(it["page_count"]),
                                int(it["size_bytes"]),
                                it["uploaded_at"],
                            ),
                        )
                conn.commit()
        except Exception as exc:
            print(f"[DB] pdf_library yazma hatası: {exc}")

    with _META_LOCK:
        META_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _get_pdf_meta(pdf_id: str) -> Optional[dict[str, Any]]:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", pdf_id or "")
    for item in _load_library():
        if item.get("id") == safe_id:
            return item
    return None


def _load_history() -> list[dict[str, Any]]:
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT entry FROM solve_history ORDER BY id DESC LIMIT 30")
                    rows = cur.fetchall()
            return [r[0] for r in rows if isinstance(r[0], dict)]
        except Exception as exc:
            print(f"[DB] solve_history okuma hatası: {exc}")

    with _HISTORY_LOCK:
        if not HISTORY_FILE.exists():
            return []
        try:
            return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []


def _append_history(entry: dict[str, Any]) -> None:
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("INSERT INTO solve_history (entry) VALUES (%s)", (Jsonb(entry),))
                    cur.execute(
                        """
                        DELETE FROM solve_history
                        WHERE id NOT IN (SELECT id FROM solve_history ORDER BY id DESC LIMIT 30)
                        """
                    )
                conn.commit()
        except Exception as exc:
            print(f"[DB] solve_history yazma hatası: {exc}")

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
# AUTHENTICATION & QUOTA (Admin + Permanent One-Time Code Users)
# ==============================================================================
AUTH_FILE = STORAGE_DIR / "auth_state.json"
_AUTH_LOCK = threading.Lock()


def _today_str() -> str:
    return time.strftime("%Y-%m-%d")


def _load_auth_file() -> dict[str, Any]:
    with _AUTH_LOCK:
        if not AUTH_FILE.exists():
            return {"codes": {}, "devices": {}, "usage": {}}
        try:
            data = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
            data.setdefault("codes", {})
            data.setdefault("devices", {})
            data.setdefault("usage", {})
            return data
        except Exception:
            return {"codes": {}, "devices": {}, "usage": {}}


def _save_auth_file(data: dict[str, Any]) -> None:
    with _AUTH_LOCK:
        AUTH_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _create_one_time_code() -> str:
    for _ in range(20):
        code = f"{secrets.randbelow(900000) + 100000}"
        created_at = time.strftime("%Y-%m-%d %H:%M")
        if _init_db():
            try:
                with _get_db_conn() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "INSERT INTO one_time_codes (code) VALUES (%s) ON CONFLICT (code) DO NOTHING",
                            (code,),
                        )
                        if cur.rowcount == 1:
                            conn.commit()
                            return code
            except Exception as exc:
                print(f"[DB] one_time_codes yazma hatası: {exc}")
        data = _load_auth_file()
        if code not in data["codes"] and code != SITE_PASSWORD:
            data["codes"][code] = {"code": code, "created_at": created_at, "used_at": None, "used_by_token": None}
            _save_auth_file(data)
            return code
    raise HTTPException(status_code=500, detail="Kod üretilemedi.")


def _list_one_time_codes() -> list[dict[str, Any]]:
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT code, TO_CHAR(created_at, 'YYYY-MM-DD HH24:MI'), "
                        "CASE WHEN used_at IS NULL THEN NULL ELSE TO_CHAR(used_at, 'YYYY-MM-DD HH24:MI') END "
                        "FROM one_time_codes ORDER BY created_at DESC LIMIT 30"
                    )
                    rows = cur.fetchall()
            return [{"code": r[0], "created_at": r[1], "used_at": r[2]} for r in rows]
        except Exception as exc:
            print(f"[DB] one_time_codes okuma hatası: {exc}")
    data = _load_auth_file()
    items = list(data["codes"].values())
    items.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return [{"code": it["code"], "created_at": it.get("created_at"), "used_at": it.get("used_at")} for it in items[:30]]


def _consume_one_time_code(code: str) -> Optional[dict[str, Any]]:
    code = (code or "").strip()
    if not code or code == SITE_PASSWORD:
        return None
    device_token = f"usr_{secrets.token_hex(24)}"
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE one_time_codes SET used_at = NOW(), used_by_token = %s "
                        "WHERE code = %s AND used_at IS NULL RETURNING code",
                        (device_token, code),
                    )
                    if cur.fetchone():
                        cur.execute(
                            "INSERT INTO user_devices (token, code_used, daily_limit) VALUES (%s, %s, %s)",
                            (device_token, code, DAILY_USER_PAGE_LIMIT),
                        )
                        conn.commit()
                        return {"token": device_token, "daily_limit": DAILY_USER_PAGE_LIMIT}
                    conn.rollback()
                    return None
        except Exception as exc:
            print(f"[DB] one_time_codes doğrulama hatası: {exc}")

    data = _load_auth_file()
    entry = data["codes"].get(code)
    if entry and not entry.get("used_at"):
        entry["used_at"] = time.strftime("%Y-%m-%d %H:%M")
        entry["used_by_token"] = device_token
        data["devices"][device_token] = {
            "token": device_token,
            "code_used": code,
            "daily_limit": DAILY_USER_PAGE_LIMIT,
            "created_at": entry["used_at"],
        }
        _save_auth_file(data)
        return {"token": device_token, "daily_limit": DAILY_USER_PAGE_LIMIT}
    return None


def _get_user_device(token: str) -> Optional[dict[str, Any]]:
    if not token or not token.startswith("usr_"):
        return None
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT token, daily_limit FROM user_devices WHERE token = %s",
                        (token,),
                    )
                    row = cur.fetchone()
            if row:
                return {"token": row[0], "daily_limit": int(row[1])}
            return None
        except Exception as exc:
            print(f"[DB] user_devices okuma hatası: {exc}")
    data = _load_auth_file()
    dev = data["devices"].get(token)
    if dev:
        return {"token": token, "daily_limit": int(dev.get("daily_limit", DAILY_USER_PAGE_LIMIT))}
    return None


def _get_daily_usage(token: str) -> int:
    today = _today_str()
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT pages_used FROM user_daily_usage WHERE token = %s AND usage_date = %s",
                        (token, today),
                    )
                    row = cur.fetchone()
            return int(row[0]) if row else 0
        except Exception as exc:
            print(f"[DB] user_daily_usage okuma hatası: {exc}")
    data = _load_auth_file()
    return int(data["usage"].get(f"{token}:{today}", 0))


def _increment_daily_usage(token: str, count: int) -> int:
    today = _today_str()
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO user_daily_usage (token, usage_date, pages_used)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (token, usage_date)
                        DO UPDATE SET pages_used = user_daily_usage.pages_used + EXCLUDED.pages_used
                        RETURNING pages_used
                        """,
                        (token, today, int(count)),
                    )
                    val = int(cur.fetchone()[0])
                conn.commit()
            return val
        except Exception as exc:
            print(f"[DB] user_daily_usage yazma hatası: {exc}")
    data = _load_auth_file()
    key = f"{token}:{today}"
    new_val = int(data["usage"].get(key, 0)) + int(count)
    data["usage"][key] = new_val
    _save_auth_file(data)
    return new_val


def _extract_token(request: Request, x_auth_token: Optional[str] = Header(None)) -> Optional[str]:
    return x_auth_token or request.cookies.get("pdf_ai_auth") or request.query_params.get("token")


def _get_session(request: Request, x_auth_token: Optional[str] = Header(None)) -> Optional[dict[str, Any]]:
    token = _extract_token(request, x_auth_token)
    if not token:
        return None
    if token == SESSION_TOKEN:
        return {
            "token": token,
            "role": "admin",
            "daily_limit": None,
            "pages_used": 0,
            "pages_remaining": None,
        }
    dev = _get_user_device(token)
    if dev:
        limit = dev["daily_limit"]
        used = _get_daily_usage(token)
        return {
            "token": token,
            "role": "user",
            "daily_limit": limit,
            "pages_used": used,
            "pages_remaining": max(0, limit - used),
        }
    return None


def _is_authenticated(request: Request, x_auth_token: Optional[str] = Header(None)) -> bool:
    return _get_session(request, x_auth_token) is not None


def require_auth(request: Request, x_auth_token: Optional[str] = Header(None)) -> dict[str, Any]:
    session = _get_session(request, x_auth_token)
    if not session:
        raise HTTPException(status_code=401, detail="Şifre doğrulaması gerekli.")
    return session


def require_admin(request: Request, x_auth_token: Optional[str] = Header(None)) -> dict[str, Any]:
    session = require_auth(request, x_auth_token)
    if session.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Bu işlem için admin yetkisi gerekli.")
    return session


def _consume_quota(session: dict[str, Any], page_count: int) -> dict[str, Any]:
    if session.get("role") != "user":
        return {"role": "admin", "daily_limit": None, "pages_used": 0, "pages_remaining": None}
    limit = int(session["daily_limit"])
    used = _get_daily_usage(session["token"])
    remaining = max(0, limit - used)
    if used + page_count > limit:
        raise HTTPException(
            status_code=429,
            detail=f"Günlük {limit} sayfa limitine ulaştınız. Kalan hakkınız: {remaining} sayfa.",
        )
    new_used = _increment_daily_usage(session["token"], page_count)
    return {
        "role": "user",
        "daily_limit": limit,
        "pages_used": new_used,
        "pages_remaining": max(0, limit - new_used),
    }


class LoginBody(BaseModel):
    password: str


@app.post("/api/auth/login")
async def login(body: LoginBody):
    pw = (body.password or "").strip()
    if pw == SITE_PASSWORD:
        res = JSONResponse(
            {
                "ok": True,
                "token": SESSION_TOKEN,
                "role": "admin",
                "daily_limit": None,
                "pages_used": 0,
                "pages_remaining": None,
            }
        )
        res.set_cookie(
            key="pdf_ai_auth",
            value=SESSION_TOKEN,
            httponly=False,
            samesite="lax",
            max_age=60 * 60 * 24 * 365,
        )
        return res

    consumed = _consume_one_time_code(pw)
    if consumed:
        token = consumed["token"]
        limit = consumed["daily_limit"]
        res = JSONResponse(
            {
                "ok": True,
                "token": token,
                "role": "user",
                "daily_limit": limit,
                "pages_used": 0,
                "pages_remaining": limit,
            }
        )
        res.set_cookie(
            key="pdf_ai_auth",
            value=token,
            httponly=False,
            samesite="lax",
            max_age=60 * 60 * 24 * 365 * 10,  # Kalıcı cihaz tanıma
        )
        return res

    raise HTTPException(status_code=401, detail="Hatalı veya kullanılmış şifre!")


@app.get("/api/auth/check")
async def auth_check(request: Request, x_auth_token: Optional[str] = Header(None)):
    session = _get_session(request, x_auth_token)
    if not session:
        return {"authenticated": False}
    return {
        "authenticated": True,
        "role": session["role"],
        "daily_limit": session["daily_limit"],
        "pages_used": session["pages_used"],
        "pages_remaining": session["pages_remaining"],
    }


@app.post("/api/auth/logout")
async def logout():
    res = JSONResponse({"ok": True})
    res.delete_cookie("pdf_ai_auth")
    return res


@app.post("/api/admin/codes", dependencies=[Depends(require_admin)])
async def admin_create_code():
    code = _create_one_time_code()
    return {"code": code, "daily_limit": DAILY_USER_PAGE_LIMIT}


@app.get("/api/admin/codes", dependencies=[Depends(require_admin)])
async def admin_list_codes():
    return {"codes": _list_one_time_codes(), "daily_limit": DAILY_USER_PAGE_LIMIT}


def _list_user_devices() -> list[dict[str, Any]]:
    today = _today_str()
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT d.token, d.code_used, d.daily_limit, "
                        "COALESCE(u.pages_used, 0), "
                        "TO_CHAR(d.created_at, 'YYYY-MM-DD HH24:MI') "
                        "FROM user_devices d "
                        "LEFT JOIN user_daily_usage u "
                        "ON u.token = d.token AND u.usage_date = %s "
                        "ORDER BY d.created_at DESC",
                        (today,),
                    )
                    rows = cur.fetchall()
            return [
                {
                    "token": r[0],
                    "code_used": r[1],
                    "daily_limit": int(r[2]),
                    "pages_used": int(r[3]),
                    "pages_remaining": max(0, int(r[2]) - int(r[3])),
                    "created_at": r[4],
                }
                for r in rows
            ]
        except Exception as exc:
            print(f"[DB] user_devices listeleme hatası: {exc}")

    data = _load_auth_file()
    out = []
    for tok, dev in data["devices"].items():
        lim = int(dev.get("daily_limit", DAILY_USER_PAGE_LIMIT))
        used = int(data["usage"].get(f"{tok}:{today}", 0))
        out.append(
            {
                "token": tok,
                "code_used": dev.get("code_used", ""),
                "daily_limit": lim,
                "pages_used": used,
                "pages_remaining": max(0, lim - used),
                "created_at": dev.get("created_at", ""),
            }
        )
    out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return out


class UpdateDeviceBody(BaseModel):
    daily_limit: Optional[int] = None
    reset_usage: bool = False


@app.get("/api/admin/devices", dependencies=[Depends(require_admin)])
async def admin_list_devices():
    return {"devices": _list_user_devices()}


@app.patch("/api/admin/devices/{token}", dependencies=[Depends(require_admin)])
async def admin_update_device(token: str, body: UpdateDeviceBody):
    safe_tok = (token or "").strip()
    if not safe_tok.startswith("usr_"):
        raise HTTPException(status_code=400, detail="Geçersiz cihaz token.")
    today = _today_str()
    new_limit = None
    if body.daily_limit is not None:
        new_limit = max(0, min(10000, int(body.daily_limit)))

    updated = False
    if _init_db():
        try:
            with _get_db_conn() as conn:
                with conn.cursor() as cur:
                    if new_limit is not None:
                        cur.execute(
                            "UPDATE user_devices SET daily_limit = %s WHERE token = %s",
                            (new_limit, safe_tok),
                        )
                        if cur.rowcount > 0:
                            updated = True
                    if body.reset_usage:
                        cur.execute(
                            "DELETE FROM user_daily_usage WHERE token = %s AND usage_date = %s",
                            (safe_tok, today),
                        )
                        updated = True
                conn.commit()
        except Exception as exc:
            print(f"[DB] user_devices güncelleme hatası: {exc}")

    if not updated:
        data = _load_auth_file()
        dev = data["devices"].get(safe_tok)
        if not dev:
            raise HTTPException(status_code=404, detail="Cihaz bulunamadı.")
        if new_limit is not None:
            dev["daily_limit"] = new_limit
        if body.reset_usage:
            data["usage"].pop(f"{safe_tok}:{today}", None)
        _save_auth_file(data)

    return {"ok": True, "devices": _list_user_devices()}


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

    pdf_path = _ensure_pdf_local(pdf_id)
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
    pdf_path = _ensure_pdf_local(pdf_id)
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
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= max_page and p not in seen:
                seen.add(p)
                result.append(p)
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
    _save_pdf_bytes(pdf_id, dest_path)
    return entry


@app.delete("/api/pdfs/{pdf_id}", dependencies=[Depends(require_auth)])
async def delete_pdf(pdf_id: str):
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", pdf_id or "")
    lib = _load_library()
    new_lib = [it for it in lib if it.get("id") != safe_id]
    _save_library(new_lib)
    _delete_pdf_bytes(safe_id)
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
    pdf_path = _ensure_pdf_local(meta['id'])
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


@app.post("/api/solve")
async def solve(req: SolveRequest, session: dict[str, Any] = Depends(require_auth)):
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
        quota_info = _consume_quota(session, len(selected_pages))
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
        "annotations": _extract_kitap_annotations(answer),
    }
    _append_history(record)
    if not req.pdf_id:
        quota_info = _consume_quota(session, 1)
    record["quota"] = quota_info
    return record


@app.get("/api/history", dependencies=[Depends(require_auth)])
async def get_history():
    return {"history": _load_history()}


@app.delete("/api/history", dependencies=[Depends(require_auth)])
async def clear_history():
    with _HISTORY_LOCK:
        HISTORY_FILE.write_text("[]", encoding="utf-8")
    return {"ok": True}


class SolvePdfRequest(BaseModel):
    pdf_id: str
    pages: str = "all"
    model: str = "claude-haiku-5-5"
    page_models: dict[str, str] = {}
    web_search: str = "off"
    prompt: str = ""


def _extract_kitap_annotations(answer: str) -> list[dict[str, Any]]:
    if not answer:
        return []
    blocks = re.findall(r"```(?:kitap|json)\s*([\s\S]*?)```", answer, re.IGNORECASE)
    for raw in blocks:
        raw = raw.strip()
        if not raw or "annotations" not in raw:
            continue
        # Try direct parse first, then repair unescaped backslashes / trailing commas
        candidates = [
            raw,
            re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", raw),
            re.sub(r",\s*([}\]])", r"\1", re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", raw)),
        ]
        for cand in candidates:
            try:
                data = json.loads(cand)
                if isinstance(data, dict) and isinstance(data.get("annotations"), list):
                    anns = [a for a in data["annotations"] if isinstance(a, dict)]
                    if anns:
                        return anns
            except Exception:
                continue

    # Fallback: extract CEVAP / bullet lines from answer so the page is never left blank
    fallback: list[dict[str, Any]] = []
    lines = [ln.strip() for ln in answer.splitlines() if ln.strip()]
    y_pos = 4.0
    for ln in lines:
        if ln.startswith("```"):
            continue
        clean = re.sub(r"[`*]", "", ln).strip()
        if not clean:
            continue
        is_cevap = clean.upper().startswith("CEVAP")
        if is_cevap or clean.startswith("•") or clean.startswith("-"):
            fallback.append({
                "type": "text",
                "x": 4,
                "y": round(y_pos, 1),
                "text": clean[:110],
                "color": "red" if is_cevap else "blue",
            })
            y_pos += 4.2
            if y_pos > 90:
                break
    return fallback


def _kitap_color(name: str) -> tuple[float, float, float]:
    c = (name or "blue").strip().lower()
    if c == "red":
        return (0.86, 0.12, 0.12)
    if c == "green":
        return (0.06, 0.58, 0.24)
    return (0.08, 0.32, 0.86)


def _annotate_pdf_page(page: fitz.Page, annotations: list[dict[str, Any]]) -> int:
    rect = page.rect
    w, h = float(rect.width), float(rect.height)
    if w <= 0 or h <= 0:
        return 0
    stroke_w = max(1.8, min(w, h) * 0.0032)
    fontsize = max(9.5, w * 0.017)
    count = 0
    for ann in annotations:
        atype = (ann.get("type") or "").strip().lower()
        col = _kitap_color(str(ann.get("color") or "blue"))
        try:
            if atype == "line":
                x1 = max(0.0, min(100.0, float(ann.get("x1", 0)))) / 100.0 * w
                y1 = max(0.0, min(100.0, float(ann.get("y1", 0)))) / 100.0 * h
                x2 = max(0.0, min(100.0, float(ann.get("x2", 0)))) / 100.0 * w
                y2 = max(0.0, min(100.0, float(ann.get("y2", 0)))) / 100.0 * h
                dashed = bool(ann.get("dashed", False))
                page.draw_line(
                    fitz.Point(x1, y1),
                    fitz.Point(x2, y2),
                    color=col,
                    width=stroke_w,
                    dashes="[4 3]" if dashed else None,
                )
                label = str(ann.get("label") or "").strip()
                if label:
                    mx, my = (x1 + x2) / 2.0, (y1 + y2) / 2.0
                    page.insert_text(fitz.Point(mx + 3, my - 3), label, fontsize=fontsize, color=col)
                count += 1
            elif atype == "circle":
                cx = max(0.0, min(100.0, float(ann.get("x", 0)))) / 100.0 * w
                cy = max(0.0, min(100.0, float(ann.get("y", 0)))) / 100.0 * h
                r_pct = max(0.8, min(12.0, float(ann.get("r", 2.2))))
                radius = r_pct / 100.0 * min(w, h)
                page.draw_circle(fitz.Point(cx, cy), radius, color=col, width=stroke_w * 1.2)
                count += 1
            elif atype == "text":
                txt = str(ann.get("text") or "").strip()
                if not txt:
                    continue
                px = max(1.0, min(92.0, float(ann.get("x", 5)))) / 100.0 * w
                py = max(2.0, min(96.0, float(ann.get("y", 5)))) / 100.0 * h
                box_w = max(w * 0.25, w - px - w * 0.02)
                box_h = fontsize * 3.6
                box_rect = fitz.Rect(px, max(2.0, py - fontsize * 0.9), min(w - 2.0, px + box_w), min(h - 2.0, py + box_h))
                bg_w = min(box_w, max(fontsize * 3.0, len(txt) * fontsize * 0.56 + fontsize))
                bg_rect = fitz.Rect(max(1.0, px - 3.0), max(1.0, py - fontsize), min(w - 1.0, px + bg_w), min(h - 1.0, py + fontsize * 0.6))
                page.draw_rect(bg_rect, color=col, width=0.5, fill=(1.0, 1.0, 1.0), fill_opacity=0.88)
                placed = False
                if hasattr(page, "insert_htmlbox"):
                    hex_col = "#{:02x}{:02x}{:02x}".format(int(col[0] * 255), int(col[1] * 255), int(col[2] * 255))
                    safe_txt = (
                        txt.replace("&", "&amp;")
                        .replace("<", "&lt;")
                        .replace(">", "&gt;")
                    )
                    html = f'<div style="font-family:sans-serif;font-size:{fontsize:.1f}pt;font-weight:bold;color:{hex_col};line-height:1.15;">{safe_txt}</div>'
                    try:
                        res_box = page.insert_htmlbox(box_rect, html)
                        if isinstance(res_box, tuple) and res_box[0] >= 0:
                            placed = True
                    except Exception:
                        placed = False
                if not placed:
                    page.insert_text(fitz.Point(px, py), txt, fontsize=fontsize, color=col)
                count += 1
        except Exception:
            continue
    return count


async def _solve_single_page_for_pdf(
    sem: asyncio.Semaphore,
    meta: dict[str, Any],
    page_num: int,
    model: str,
    web_search: str,
    user_prompt: str,
) -> dict[str, Any]:
    async with sem:
        jpg = render_pdf_page_jpeg(
            meta["id"],
            page_num,
            dpi=190,
            crop="full",
            max_edge=1568,
            quality=88,
        )
        b64 = base64.b64encode(jpg).decode("ascii")
        hint = extract_page_text_hint(meta["id"], page_num, crop="full")

        prompt_parts = [
            f"Kaynak PDF: {meta['filename']} | Sayfa: {page_num}/{meta['page_count']}",
        ]
        user_content: list[dict[str, Any]] = []

        if page_num > 1:
            prev_num = page_num - 1
            prev_jpg = render_pdf_page_jpeg(
                meta["id"],
                prev_num,
                dpi=130,
                crop="full",
                max_edge=1200,
                quality=78,
            )
            prev_b64 = base64.b64encode(prev_jpg).decode("ascii")
            prev_hint = extract_page_text_hint(meta["id"], prev_num, crop="full")
            prompt_parts.append(
                f"BAĞLAM BİLGİSİ: İlk görsel ÖNCEKİ SAYFA ({prev_num}. sayfa) olup SADECE referans/veri içindir. "
                f"Önceki sayfadaki soruları ÇÖZME ve ona anotasyon üretme! "
                f"Eğer {page_num}. sayfadaki bir soru önceki sayfadaki metin/tablo/şekil/veriye atıf yapıyorsa onu kullan."
            )
            if prev_hint:
                prompt_parts.append(f"\n---\n(Önceki sayfa {prev_num} metin ipucu):\n{prev_hint[:1000]}")
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{prev_b64}", "detail": "low"},
                }
            )

        prompt_parts.append(
            f"ASIL GÖREV: Son görseldeki {page_num}. sayfadaki TÜM soruları çöz. "
            f"Her sorunun cevabını en üste yaz, kısa çözümünü ekle ve SADECE {page_num}. sayfa üzerindeki boş alanlara + doğru şıkların üstüne gelecek şekilde ```kitap ... ``` JSON anotasyonlarını eksiksiz üret."
        )
        if user_prompt:
            prompt_parts.append(f"KULLANICI KOMUTU:\n{user_prompt}")
        if hint:
            prompt_parts.append(f"\n---\n(Sayfa {page_num} yardımcı metin ipucu):\n{hint[:1500]}")

        user_content.insert(0, {"type": "text", "text": "\n\n".join(prompt_parts)})
        user_content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"},
            }
        )

        messages = [
            {"role": "system", "content": SOLVER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": user_content,
            },
        ]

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
        if model == "claude-opus-5-5":
            payload["reasoning"] = {"enabled": False}
            payload["venice_parameters"]["disable_thinking"] = True
            payload["venice_parameters"]["strip_thinking_response"] = True

        data = await _call_venice(payload)
        choices = data.get("choices") or []
        answer = ""
        if choices:
            answer = (choices[0].get("message") or {}).get("content") or ""
        annotations = _extract_kitap_annotations(answer)
        return {
            "page": page_num,
            "answer": answer,
            "annotations": annotations,
        }


@app.post("/api/solve-pdf", dependencies=[Depends(require_auth)])
async def solve_pdf_full(req: SolvePdfRequest):
    t0 = time.time()
    meta = _get_pdf_meta(req.pdf_id)
    if not meta:
        raise HTTPException(status_code=404, detail="Seçilen PDF bulunamadı.")

    model = req.model if req.model in ALLOWED_MODELS else "claude-haiku-5-5"
    web_search = req.web_search if req.web_search in ("off", "auto", "on") else "off"

    pages_spec = (req.pages or "").strip().lower()
    if pages_spec in ("", "all", "tumu", "tümü"):
        selected_pages = list(range(1, meta["page_count"] + 1))
    else:
        selected_pages = parse_pages_spec(req.pages, meta["page_count"])

    if not selected_pages:
        raise HTTPException(
            status_code=400,
            detail=f"Geçerli sayfa numarası girin (1 - {meta['page_count']}).",
        )

    sem = asyncio.Semaphore(3)
    tasks = []
    for p in selected_pages:
        p_model = (req.page_models or {}).get(str(p), model)
        if p_model not in ALLOWED_MODELS:
            p_model = model
        tasks.append(_solve_single_page_for_pdf(sem, meta, p, p_model, web_search, req.prompt.strip()))
    page_results = await asyncio.gather(*tasks)

    pdf_path = _ensure_pdf_local(meta['id'])
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail="PDF dosyası bulunamadı.")

    out_filename = f"solved_{meta['id']}_{uuid.uuid4().hex[:8]}.pdf"
    out_path = SOLVED_DIR / out_filename

    total_annotations = 0
    with fitz.open(pdf_path) as doc:
        for res in page_results:
            p_idx = res["page"] - 1
            if 0 <= p_idx < len(doc):
                drawn = _annotate_pdf_page(doc[p_idx], res["annotations"])
                res["annotations_drawn"] = drawn
                total_annotations += drawn
        doc.save(out_path, garbage=3, deflate=True)

    elapsed = round(time.time() - t0, 2)
    return {
        "ok": True,
        "download_url": f"/api/solved-pdfs/{out_filename}",
        "filename": f"cozumlu_{meta['filename']}",
        "pages_solved": selected_pages,
        "total_annotations": total_annotations,
        "elapsed": elapsed,
        "page_results": [
            {
                "page": r["page"],
                "annotations_count": len(r["annotations"]),
                "annotations_drawn": r.get("annotations_drawn", 0),
                "answer": r["answer"],
            }
            for r in page_results
        ],
    }


class PhotoPageItem(BaseModel):
    image_b64: str
    model: str = "claude-haiku-5-5"
    prompt: str = ""


class SolvePhotosPdfRequest(BaseModel):
    pages: list[PhotoPageItem]
    web_search: str = "off"
    prompt: str = ""
    filename: str = "odev_cozumlu.pdf"


def _decode_data_url(data_url: str) -> bytes:
    if "," in data_url:
        _, b64_part = data_url.split(",", 1)
    else:
        b64_part = data_url
    return base64.b64decode(b64_part)


async def _solve_single_photo_for_pdf(
    sem: asyncio.Semaphore,
    idx: int,
    total: int,
    item: PhotoPageItem,
    web_search: str,
    global_prompt: str,
) -> dict[str, Any]:
    async with sem:
        model = item.model if item.model in ALLOWED_MODELS else "claude-haiku-5-5"
        prompt_parts = [
            f"Fotoğraf Sayfa: {idx}/{total}",
            "Bu sayfadaki TÜM soruları çöz. Her sorunun cevabını en üste yaz, kısa çözümünü ekle ve sayfa üzerindeki boş alanlara + doğru şıkların üstüne gelecek şekilde ```kitap ... ``` JSON anotasyonlarını eksiksiz üret.",
        ]
        combined_prompt = (item.prompt or "").strip() or global_prompt
        if combined_prompt:
            prompt_parts.append(f"KULLANICI KOMUTU:\n{combined_prompt}")

        messages = [
            {"role": "system", "content": SOLVER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "\n\n".join(prompt_parts)},
                    {
                        "type": "image_url",
                        "image_url": {"url": item.image_b64, "detail": "high"},
                    },
                ],
            },
        ]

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
        if model == "claude-opus-5-5":
            payload["reasoning"] = {"enabled": False}
            payload["venice_parameters"]["disable_thinking"] = True
            payload["venice_parameters"]["strip_thinking_response"] = True

        data = await _call_venice(payload)
        choices = data.get("choices") or []
        answer = ""
        if choices:
            answer = (choices[0].get("message") or {}).get("content") or ""
        annotations = _extract_kitap_annotations(answer)
        return {
            "page": idx,
            "model": model,
            "answer": answer,
            "annotations": annotations,
        }


@app.post("/api/solve-photos-pdf", dependencies=[Depends(require_auth)])
async def solve_photos_pdf(req: SolvePhotosPdfRequest):
    t0 = time.time()
    if not req.pages:
        raise HTTPException(status_code=400, detail="En az bir fotoğraf ekleyin.")

    web_search = req.web_search if req.web_search in ("off", "auto", "on") else "off"
    sem = asyncio.Semaphore(3)
    total = len(req.pages)
    tasks = [
        _solve_single_photo_for_pdf(sem, i + 1, total, item, web_search, req.prompt.strip())
        for i, item in enumerate(req.pages)
    ]
    page_results = await asyncio.gather(*tasks)

    out_filename = f"photos_{uuid.uuid4().hex[:10]}.pdf"
    out_path = SOLVED_DIR / out_filename

    total_annotations = 0
    with fitz.open() as doc:
        for i, item in enumerate(req.pages):
            res = page_results[i]
            img_bytes = _decode_data_url(item.image_b64)
            pix = fitz.Pixmap(img_bytes)
            w, h = float(pix.width), float(pix.height)
            if w <= 0 or h <= 0:
                w, h = 595.0, 842.0
            max_edge = max(w, h)
            if max_edge > 842.0:
                scale = 842.0 / max_edge
                w, h = w * scale, h * scale
            page = doc.new_page(width=w, height=h)
            page.insert_image(page.rect, stream=img_bytes)
            drawn = _annotate_pdf_page(page, res["annotations"])
            res["annotations_drawn"] = drawn
            total_annotations += drawn
        doc.save(out_path, garbage=3, deflate=True)

    dl_name = Path(req.filename or "odev_cozumlu.pdf").name
    if not dl_name.lower().endswith(".pdf"):
        dl_name += ".pdf"

    elapsed = round(time.time() - t0, 2)
    return {
        "ok": True,
        "download_url": f"/api/solved-pdfs/{out_filename}",
        "filename": dl_name,
        "pages_solved": list(range(1, total + 1)),
        "total_annotations": total_annotations,
        "elapsed": elapsed,
        "page_results": [
            {
                "page": r["page"],
                "model": r["model"],
                "annotations_count": len(r["annotations"]),
                "annotations_drawn": r.get("annotations_drawn", 0),
                "answer": r["answer"],
            }
            for r in page_results
        ],
    }


@app.get("/api/solved-pdfs/{filename}", dependencies=[Depends(require_auth)])
async def download_solved_pdf(filename: str, name: Optional[str] = Query(default=None)):
    safe_name = Path(filename).name
    if not safe_name.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Geçersiz dosya adı.")
    file_path = SOLVED_DIR / safe_name
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Çözümlü PDF bulunamadı.")
    dl_name = Path(name).name if name else safe_name
    if not dl_name.lower().endswith(".pdf"):
        dl_name += ".pdf"
    return FileResponse(file_path, media_type="application/pdf", filename=dl_name)


@app.get("/api/extension.zip", dependencies=[Depends(require_auth)])
async def download_extension_zip():
    ext_dir = BASE_DIR / "chrome_extension"
    if not ext_dir.exists():
        raise HTTPException(status_code=404, detail="Eklenti klasörü bulunamadı.")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(ext_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, arcname=f"pdf-ai-eklenti/{file_path.relative_to(ext_dir)}")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="pdf-ai-chrome-eklenti.zip"'},
    )


# ==============================================================================
# FRONTEND SERVING
# ==============================================================================
@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html; charset=utf-8")


@app.get("/health")
async def health():
    return {"ok": True, "models": list(ALLOWED_MODELS.keys())}
