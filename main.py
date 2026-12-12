import os
import sqlite3
import secrets
from datetime import datetime, date
from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import httpx

app = FastAPI(title="CODEX-2027 1.0 Enterprise Core")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# মাস্টার পাসওয়ার্ডটি শুধুমাত্র ব্যাকএন্ড সার্ভারে সুরক্ষিত থাকবে
MASTER_PASSWORD = os.getenv("MASTER_PASSWORD", "@sakibbhaiwuu")
DB_FILE = "codex_database.db"

def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS provider_keys (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        api_key TEXT UNIQUE NOT NULL,
        custom_model TEXT DEFAULT 'gemini-2.0-flash',
        added_at TEXT
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS client_keys (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        client_name TEXT NOT NULL,
        api_key TEXT UNIQUE NOT NULL,
        plan TEXT NOT NULL,
        daily_limit INTEGER NOT NULL,
        used_today INTEGER DEFAULT 0,
        enable_vision INTEGER DEFAULT 1,
        enable_websearch INTEGER DEFAULT 1,
        last_used_date TEXT
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS access_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ip_address TEXT,
        action TEXT,
        timestamp TEXT
    )''')
    conn.commit()
    conn.close()

init_db()

def get_client_ip(request: Request) -> str:
    x_forwarded = request.headers.get("x-forwarded-for")
    if x_forwarded:
        return x_forwarded.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"

# ================= Schemas =================
class LoginReq(BaseModel):
    password: str

class AddProviderKeyReq(BaseModel):
    provider: str
    api_key: str
    custom_model: str = "gemini-2.0-flash"

class CreateClientKeyReq(BaseModel):
    client_name: str
    plan: str = "VIP"
    daily_limit: int = 500
    enable_vision: bool = True
    enable_websearch: bool = True

class ChatRequest(BaseModel):
    model: str = "codex-2027-1.0"
    messages: list
    web_search: bool = False
    temperature: float = 0.7

# ================= অথেন্টিকেশন =================
@app.post("/api/login")
async def login(req: LoginReq, request: Request):
    ip = get_client_ip(request)
    if req.password != MASTER_PASSWORD:
        raise HTTPException(status_code=401, detail="Access Denied: Invalid Credentials")
    
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO access_logs (ip_address, action, timestamp) VALUES (?, ?, ?)",
              (ip, "ADMIN_AUTHENTICATED", datetime.now().isoformat()))
    conn.commit()
    conn.close()
    return {"status": "success", "token": MASTER_PASSWORD, "ip": ip}

@app.get("/api/dashboard/stats")
async def get_dashboard_stats(authorization: str = Header(None), request: Request = None):
    if authorization != f"Bearer {MASTER_PASSWORD}":
        raise HTTPException(status_code=401, detail="Unauthorized")

    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("SELECT id, provider, api_key, custom_model FROM provider_keys ORDER BY id DESC")
    provider_keys = [{"id": r[0], "provider": r[1], "api_key": r[2], "custom_model": r[3]} for r in c.fetchall()]

    c.execute("SELECT id, client_name, api_key, plan, daily_limit, used_today, enable_vision, enable_websearch FROM client_keys ORDER BY id DESC")
    client_keys = [
        {
            "id": r[0], "client_name": r[1], "api_key": r[2], "plan": r[3],
            "daily_limit": r[4], "used_today": r[5], "vision": bool(r[6]), "websearch": bool(r[7])
        } for r in c.fetchall()
    ]
    conn.close()

    gemini_count = sum(1 for k in provider_keys if k["provider"] == "gemini")
    groq_count = sum(1 for k in provider_keys if k["provider"] == "groq")
    total_reqs = (gemini_count * 1500) + (groq_count * 4000)

    return {
        "ip_address": get_client_ip(request),
        "total_requests": total_reqs,
        "total_words_capacity": f"{(total_reqs * 1000):,} শব্দ",
        "gemini_keys": gemini_count,
        "groq_keys": groq_count,
        "provider_keys": provider_keys,
        "client_keys": client_keys
    }

@app.post("/api/providers/add")
async def add_provider_key(data: AddProviderKeyReq, authorization: str = Header(None)):
    if authorization != f"Bearer {MASTER_PASSWORD}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    try:
        c.execute("INSERT INTO provider_keys (provider, api_key, custom_model, added_at) VALUES (?, ?, ?, ?)",
                  (data.provider.lower(), data.api_key.strip(), data.custom_model.strip(), datetime.now().isoformat()))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        raise HTTPException(status_code=400, detail="Key already exists in system")
    conn.close()
    return {"status": "success"}

@app.delete("/api/providers/{key_id}")
async def delete_provider_key(key_id: int, authorization: str = Header(None)):
    if authorization != f"Bearer {MASTER_PASSWORD}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("DELETE FROM provider_keys WHERE id = ?", (key_id,))
    conn.commit()
    conn.close()
    return {"status": "success"}

@app.post("/api/clients/create")
async def create_client_key(data: CreateClientKeyReq, authorization: str = Header(None)):
    if authorization != f"Bearer {MASTER_PASSWORD}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    
    new_key = f"codex_{data.plan.lower()}_{secrets.token_hex(12)}"
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''INSERT INTO client_keys (client_name, api_key, plan, daily_limit, used_today, enable_vision, enable_websearch, last_used_date) 
                 VALUES (?, ?, ?, ?, 0, ?, ?, ?)''',
              (data.client_name, new_key, data.plan.upper(), data.daily_limit, int(data.enable_vision), int(data.enable_websearch), str(date.today())))
    conn.commit()
    conn.close()
    return {"status": "success", "api_key": new_key}

@app.delete("/api/clients/{client_id}")
async def delete_client_key(client_id: int, authorization: str = Header(None)):
    if authorization != f"Bearer {MASTER_PASSWORD}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("DELETE FROM client_keys WHERE id = ?", (client_id,))
    conn.commit()
    conn.close()
    return {"status": "success"}

# ================= UNIVERSAL AI ENGINE =================
@app.post("/v1/chat/completions")
async def universal_chat(req: ChatRequest, authorization: str = Header(None)):
    if not authorization:
        raise HTTPException(status_code=401, detail="Missing API Key")

    key = authorization.replace("Bearer ", "").strip()
    is_admin = (key == MASTER_PASSWORD)

    today_str = str(date.today())
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    allow_vision = True
    allow_search = True

    if not is_admin:
        c.execute("SELECT id, daily_limit, used_today, enable_vision, enable_websearch, last_used_date FROM client_keys WHERE api_key = ?", (key,))
        row = c.fetchone()
        if not row:
            conn.close()
            raise HTTPException(status_code=401, detail="Invalid API Key")

        c_id, limit, used, v_perm, s_perm, last_date = row
        allow_vision = bool(v_perm)
        allow_search = bool(s_perm)

        if last_date != today_str:
            used = 0
            c.execute("UPDATE client_keys SET used_today = 0, last_used_date = ? WHERE id = ?", (today_str, c_id))

        if used >= limit:
            conn.close()
            raise HTTPException(status_code=429, detail="Daily quota exceeded. Upgrade to VIP.")

        c.execute("UPDATE client_keys SET used_today = used_today + 1 WHERE id = ?", (c_id,))
        conn.commit()

    c.execute("SELECT provider, api_key, custom_model FROM provider_keys ORDER BY RANDOM()")
    keys_pool = c.fetchall()
    conn.close()

    if not keys_pool:
        raise HTTPException(status_code=500, detail="No active AI Provider keys configured in Dashboard")

    last_msg = req.messages[-1]
    gemini_parts = []
    has_image = False
    text_prompt = ""

    if isinstance(last_msg["content"], str):
        text_prompt = last_msg["content"]
        gemini_parts.append({"text": text_prompt})
    elif isinstance(last_msg["content"], list):
        for item in last_msg["content"]:
            if item.get("type") == "text":
                text_prompt += item.get("text", "") + " "
                gemini_parts.append({"text": item.get("text", "")})
            elif item.get("type") == "image_url" and allow_vision:
                has_image = True
                url_data = item["image_url"]["url"]
                if "base64," in url_data:
                    mime_type = url_data.split(";")[0].replace("data:", "")
                    b64_data = url_data.split("base64,")[1]
                    gemini_parts.append({
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": b64_data
                        }
                    })

    needs_websearch = req.web_search or any(w in text_prompt.lower() for w in ["search", "web", "today", "news", "price", "খবর", "লাইভ"])
    is_coding = any(k in text_prompt.lower() for k in ["code", "python", "javascript", "function", "bug", "def ", "class ", "html", "react"])

    ai_reply = None

    async with httpx.AsyncClient(timeout=60.0) as client:
        # ১. ইমেজ ও লাইভ সার্চ (Gemini 2.0 Flash)
        if has_image or (needs_websearch and allow_search):
            for provider, p_key, c_model in keys_pool:
                if provider == "gemini":
                    try:
                        target_model = c_model if "gemini" in c_model else "gemini-2.0-flash"
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent?key={p_key}"
                        payload = {"contents": [{"parts": gemini_parts}]}
                        if needs_websearch and allow_search:
                            payload["tools"] = [{"google_search": {}}]

                        resp = await client.post(url, json=payload)
                        if resp.status_code == 200:
                            candidate = resp.json().get("candidates", [{}])[0]
                            parts = candidate.get("content", {}).get("parts", [])
                            text_items = [p.get("text", "") for p in parts if "text" in p and not p.get("thought", False)]
                            ai_reply = "".join(text_items).strip()
                            if ai_reply:
                                break
                    except Exception:
                        continue

        # ২. কোডিং রিজনিং (DeepSeek R1)
        elif is_coding and not has_image:
            for provider, p_key, c_model in keys_pool:
                if provider == "groq":
                    try:
                        resp = await client.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={"Authorization": f"Bearer {p_key}"},
                            json={"model": "deepseek-r1-distill-llama-70b", "messages": req.messages}
                        )
                        if resp.status_code == 200:
                            ai_reply = resp.json()["choices"][0]["message"]["content"]
                            break
                    except Exception:
                        continue

        # ৩. ফাস্ট চ্যাট ফলব্যাক
        if not ai_reply:
            for provider, p_key, c_model in keys_pool:
                try:
                    if provider == "gemini":
                        target_model = c_model if "gemini" in c_model else "gemini-2.0-flash"
                        url = f"https://generativelanguage.googleapis.com/v1beta/models/{target_model}:generateContent?key={p_key}"
                        resp = await client.post(url, json={"contents": [{"parts": gemini_parts}]})
                        if resp.status_code == 200:
                            candidate = resp.json().get("candidates", [{}])[0]
                            parts = candidate.get("content", {}).get("parts", [])
                            ai_reply = "".join([p.get("text", "") for p in parts if "text" in p and not p.get("thought", False)]).strip()
                            break
                    elif provider == "groq":
                        resp = await client.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={"Authorization": f"Bearer {p_key}"},
                            json={"model": "llama-3.3-70b-versatile", "messages": req.messages}
                        )
                        if resp.status_code == 200:
                            ai_reply = resp.json()["choices"][0]["message"]["content"]
                            break
                except Exception:
                    continue

    if not ai_reply:
        raise HTTPException(status_code=502, detail="Upstream AI Providers busy. Please retry.")

    return {
        "id": f"codex-{secrets.token_hex(6)}",
        "object": "chat.completion",
        "created": int(datetime.now().timestamp()),
        "model": "codex-2027-1.0",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": ai_reply},
            "finish_reason": "stop"
        }]
    }

@app.get("/", response_class=HTMLResponse)
async def serve_dashboard():
    if os.path.exists("index.html"):
        with open("index.html", "r", encoding="utf-8") as f:
            return f.read()
    return "<h1>index.html not found!</h1>"