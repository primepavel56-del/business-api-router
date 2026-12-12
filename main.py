import os
import sqlite3
import secrets
from datetime import datetime, date
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Header, Request
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import httpx

DB_FILE = "codex_database.db"
MASTER_PASSWORD = os.getenv("MASTER_PASSWORD", "@sakibbhaiwuu")

# গ্লোবাল সুপারফাস্ট কানেকশন পুল (Latency কমানোর জন্য)
http_client: httpx.AsyncClient = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    global http_client
    # কানেকশন কিপ-অ্যালাইভ পুলিং (সুপারফাস্ট স্পিড)
    http_client = httpx.AsyncClient(
        timeout=25.0,
        limits=httpx.Limits(max_keepalive_connections=30, max_connections=60)
    )
    init_db()
    yield
    await http_client.aclose()

app = FastAPI(title="CODEX-2027 Ultra-Fast Core", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ================= ডাটাবেজ প্রটেকশন (ডাটা কখনোই ডিলিট হবে না) =================
def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    # IF NOT EXISTS নিশ্চিত করে আগের সেভ করা কি অক্ষত থাকবে
    c.execute('''CREATE TABLE IF NOT EXISTS provider_keys (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        api_key TEXT UNIQUE NOT NULL,
        custom_model TEXT DEFAULT 'gemini-3.8-flash',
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

def get_client_ip(request: Request) -> str:
    x_forwarded = request.headers.get("x-forwarded-for")
    if x_forwarded:
        return x_forwarded.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"

# ================= Pydantic Schemas =================
class LoginReq(BaseModel):
    password: str

class AddProviderKeyReq(BaseModel):
    provider: str
    api_key: str
    custom_model: str = "default"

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

# ================= Auth & Dashboard API =================
@app.post("/api/login")
async def login(req: LoginReq, request: Request):
    ip = get_client_ip(request)
    if req.password != MASTER_PASSWORD:
        raise HTTPException(status_code=401, detail="ভুল পাসওয়ার্ড!")
    
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute("INSERT INTO access_logs (ip_address, action, timestamp) VALUES (?, ?, ?)",
              (ip, "ADMIN_LOGIN_SUCCESS", datetime.now().isoformat()))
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

    total_reqs = 0
    counts = {"gemini": 0, "openrouter": 0, "groq": 0, "openai": 0, "deepseek": 0, "grok": 0}

    for k in provider_keys:
        p = k["provider"].lower()
        if p in counts: counts[p] += 1
        if p == "gemini": total_reqs += 1500
        elif p == "groq": total_reqs += 4000
        else: total_reqs += 1000

    return {
        "ip_address": get_client_ip(request),
        "total_requests": total_reqs,
        "total_words_capacity": f"{(total_reqs * 1000):,} শব্দ",
        "counts": counts,
        "provider_keys": provider_keys,
        "client_keys": client_keys
    }

@app.post("/api/providers/add")
async def add_provider_key(data: AddProviderKeyReq, authorization: str = Header(None)):
    if authorization != f"Bearer {MASTER_PASSWORD}":
        raise HTTPException(status_code=401, detail="Unauthorized")
    
    clean_key = data.api_key.strip().strip("'").strip('"')
    safe_model = data.custom_model.strip()
    
    if data.provider.lower() == "gemini" and (safe_model == "default" or "1.5" in safe_model or "2.0" in safe_model):
        safe_model = "gemini-3.8-flash"
    elif data.provider.lower() == "openrouter" and safe_model == "default":
        safe_model = "meta-llama/llama-3.3-70b-instruct:free"

    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    try:
        c.execute("INSERT INTO provider_keys (provider, api_key, custom_model, added_at) VALUES (?, ?, ?, ?)",
                  (data.provider.lower(), clean_key, safe_model, datetime.now().isoformat()))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.close()
        raise HTTPException(status_code=400, detail="এই Key অলরেডি ডাটাবেজে রয়েছে!")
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
    
    new_key = f"codex_{data.plan.lower()}_{secrets.token_hex(10)}"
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

# ================= আল্ট্রা-ফাস্ট কোর রাউটার লজিক =================
async def execute_chat_logic(req: ChatRequest, authorization: str):
    if not authorization:
        raise HTTPException(status_code=401, detail="API Key দিন!")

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
            raise HTTPException(status_code=401, detail="অবৈধ API Key!")

        c_id, limit, used, v_perm, s_perm, last_date = row
        allow_vision = bool(v_perm)
        allow_search = bool(s_perm)

        if last_date != today_str:
            used = 0
            c.execute("UPDATE client_keys SET used_today = 0, last_used_date = ? WHERE id = ?", (today_str, c_id))

        if used >= limit:
            conn.close()
            raise HTTPException(status_code=429, detail="দৈনিক লিমিট শেষ! VIP প্ল্যানে আপগ্রেড করুন।")

        c.execute("UPDATE client_keys SET used_today = used_today + 1 WHERE id = ?", (c_id,))
        conn.commit()

    # স্পিডের জন্য দ্রুতগতির ইঞ্জিনগুলো আগে প্রায়োরিটি পাবে
    c.execute("""
        SELECT provider, api_key, custom_model FROM provider_keys 
        ORDER BY CASE 
            WHEN provider = 'groq' THEN 1 
            WHEN provider = 'gemini' THEN 2 
            WHEN provider = 'openrouter' THEN 3 
            ELSE 4 
        END, RANDOM()
    """)
    keys_pool = c.fetchall()
    conn.close()

    if not keys_pool:
        raise HTTPException(status_code=500, detail="কোনো AI Engine Key যুক্ত নেই! ড্যাশবোর্ডে গিয়ে Key যুক্ত করুন।")

    last_msg = req.messages[-1]
    gemini_parts = []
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
                url_data = item["image_url"]["url"]
                if "base64," in url_data:
                    mime_type = url_data.split(";")[0].replace("data:", "")
                    b64_data = url_data.split("base64,")[1]
                    gemini_parts.append({"inline_data": {"mime_type": mime_type, "data": b64_data}})

    ai_reply = None
    detailed_errors = []

    for provider, p_key, c_model in keys_pool:
        clean_api_key = p_key.strip().strip("'").strip('"')

        try:
            # ১. Groq (বিশ্বের সবচেয়ে দ্রুতগতির ০.৩ সেকেন্ড রেসপন্স ইঞ্জিন)
            if provider == "groq":
                target = c_model if (c_model and c_model != "default") else "deepseek-r1-distill-llama-70b"
                resp = await http_client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {clean_api_key}"},
                    json={"model": target, "messages": req.messages}
                )
                if resp.status_code == 200:
                    ai_reply = resp.json()["choices"][0]["message"]["content"]
                    break
                else:
                    detailed_errors.append(f"Groq {resp.status_code}")

            # ২. Google Gemini (লেটেস্ট ৩.৮ ও ৩.৫ মডেল)
            elif provider == "gemini":
                models_to_test = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash"]
                if c_model and not any(old in c_model for old in ["1.5", "2.0", "2.5", "default"]):
                    models_to_test.insert(0, c_model)

                for g_model in models_to_test:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{g_model}:generateContent?key={clean_api_key}"
                    payload = {"contents": [{"parts": gemini_parts}]}

                    resp = await http_client.post(url, json=payload, headers={"Content-Type": "application/json"})
                    if resp.status_code == 200:
                        candidates = resp.json().get("candidates", [])
                        if candidates:
                            parts = candidates[0].get("content", {}).get("parts", [])
                            ai_reply = "".join([p.get("text", "") for p in parts if "text" in p]).strip()
                            if ai_reply: break
                    else:
                        detailed_errors.append(f"Gemini[{g_model}]: {resp.status_code}")

                if ai_reply: break

            # ৩. OpenRouter (সব মডেল এক ছাদের নিচে)
            elif provider == "openrouter":
                target = c_model if (c_model and c_model != "default") else "meta-llama/llama-3.3-70b-instruct:free"
                headers = {
                    "Authorization": f"Bearer {clean_api_key}",
                    "HTTP-Referer": "https://codex2027.com",
                    "X-Title": "CODEX-2027",
                    "Content-Type": "application/json"
                }
                resp = await http_client.post(
                    "https://openrouter.ai/api/v1/chat/completions",
                    headers=headers,
                    json={"model": target, "messages": req.messages}
                )
                if resp.status_code == 200:
                    ai_reply = resp.json()["choices"][0]["message"]["content"]
                    break
                else:
                    detailed_errors.append(f"OpenRouter {resp.status_code}")

            # ৪. OpenAI (ChatGPT-4o)
            elif provider == "openai":
                target = c_model if (c_model and c_model != "default") else "gpt-4o"
                resp = await http_client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {clean_api_key}"},
                    json={"model": target, "messages": req.messages}
                )
                if resp.status_code == 200:
                    ai_reply = resp.json()["choices"][0]["message"]["content"]
                    break

            # ৫. DeepSeek Official
            elif provider == "deepseek":
                target = c_model if (c_model and c_model != "default") else "deepseek-chat"
                resp = await http_client.post(
                    "https://api.deepseek.com/chat/completions",
                    headers={"Authorization": f"Bearer {clean_api_key}"},
                    json={"model": target, "messages": req.messages}
                )
                if resp.status_code == 200:
                    ai_reply = resp.json()["choices"][0]["message"]["content"]
                    break

        except Exception as e:
            detailed_errors.append(str(e))
            continue

    if not ai_reply:
        error_summary = " | ".join(detailed_errors) if detailed_errors else "AI সংযোগ ব্যাহত হয়েছে।"
        raise HTTPException(status_code=502, detail=error_summary)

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

# ================= মাল্টি-এন্ডপয়েন্ট (405 এরর চিরতরে বন্ধ) =================
# কেউ রুট URL বা ফুল URL যেখানেই POST করুক না কেন, সরাসরি উত্তর যাবে!
@app.post("/v1/chat/completions")
@app.post("/v1/chat/completions/")
@app.post("/")
async def chat_endpoint(req: ChatRequest, authorization: str = Header(None)):
    return await execute_chat_logic(req, authorization)

# ড্যাশবোর্ড রেন্ডার
@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
async def serve_dashboard():
    if os.path.exists("index.html"):
        with open("index.html", "r", encoding="utf-8") as f:
            return f.read()
    return "<h1>index.html পাওয়া যায়নি!</h1>"
