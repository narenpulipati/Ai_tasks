import json
import os
import re
from datetime import datetime
from typing import Dict, List, Optional
from urllib.parse import quote_plus

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from playwright.async_api import async_playwright, BrowserContext, Page, Playwright
from pydantic import BaseModel

app = FastAPI(title="CareerConnect AI Cloud & Local Agent")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILE_ROOT = os.path.join(BASE_DIR, "browser_profiles")
os.makedirs(PROFILE_ROOT, exist_ok=True)

HEADLESS = os.getenv("HEADLESS", "false").lower() == "true"

PLATFORM_URLS = {
    "linkedin": {
        "login": "https://www.linkedin.com/login",
        "home": "https://www.linkedin.com/feed/",
    },
    "naukri": {
        "login": "https://www.naukri.com/nlogin/login",
        "home": "https://www.naukri.com/mnjuser/homepage",
    },
}


class ChatRequest(BaseModel):
    platform: str
    message: str
    from_date: Optional[str] = None
    to_date: Optional[str] = None


class ApplyRequest(BaseModel):
    platform: str
    job_url: str


class CookieImportRequest(BaseModel):
    cookies_json: str


class BrowserManager:
    def __init__(self) -> None:
        self.playwright: Optional[Playwright] = None
        self.contexts: Dict[str, BrowserContext] = {}
        self.pages: Dict[str, Page] = {}

    async def ensure_playwright(self) -> Playwright:
        if self.playwright is None:
            self.playwright = await async_playwright().start()
        return self.playwright

    async def get_or_open_page(self, platform: str, target_url: Optional[str] = None) -> Page:
        if platform not in PLATFORM_URLS:
            raise HTTPException(status_code=400, detail="Unsupported platform")

        pw = await self.ensure_playwright()
        ctx = self.contexts.get(platform)

        if ctx is None:
            user_data_dir = os.path.join(PROFILE_ROOT, platform)
            os.makedirs(user_data_dir, exist_ok=True)
            ctx = await pw.chromium.launch_persistent_context(
                user_data_dir=user_data_dir,
                headless=HEADLESS,
                viewport={"width": 1280, "height": 840},
            )
            self.contexts[platform] = ctx

        pages = ctx.pages
        page = pages[0] if pages else await ctx.new_page()
        self.pages[platform] = page

        if target_url:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30000)

        return page

    async def is_logged_in(self, platform: str) -> bool:
        page = self.pages.get(platform)
        if page is None or page.is_closed():
            return False
        url = page.url.lower()
        if platform == "linkedin":
            return "linkedin.com" in url and "/login" not in url and "/checkpoint" not in url
        if platform == "naukri":
            return "naukri.com" in url and "nlogin" not in url
        return False

    async def close_platform(self, platform: str) -> None:
        ctx = self.contexts.pop(platform, None)
        self.pages.pop(platform, None)
        if ctx is not None:
            await ctx.close()


manager = BrowserManager()


@app.on_event("shutdown")
async def shutdown_event() -> None:
    for platform in list(manager.contexts.keys()):
        await manager.close_platform(platform)
    if manager.playwright is not None:
        await manager.playwright.stop()


@app.get("/health")
async def health_check() -> dict:
    return {"status": "ok", "headless": HEADLESS}


@app.get("/")
async def serve_frontend() -> FileResponse:
    return FileResponse(os.path.join(BASE_DIR, "index.html"))


@app.post("/api/connect/{platform}")
async def connect_platform(platform: str) -> dict:
    if platform not in PLATFORM_URLS:
        raise HTTPException(status_code=400, detail="Unsupported platform")

    page = await manager.get_or_open_page(platform, PLATFORM_URLS[platform]["home"])
    logged_in = await manager.is_logged_in(platform)
    if not logged_in and not HEADLESS:
        await page.goto(PLATFORM_URLS[platform]["login"], wait_until="domcontentloaded", timeout=30000)

    return {
        "platform": platform,
        "headless": HEADLESS,
        "browser_open": True,
        "logged_in": logged_in,
        "current_url": page.url,
    }


@app.post("/api/import-cookies/{platform}")
async def import_cookies(platform: str, req: CookieImportRequest) -> dict:
    if platform not in PLATFORM_URLS:
        raise HTTPException(status_code=400, detail="Unsupported platform")
    try:
        raw_cookies = json.loads(req.cookies_json)
        if not isinstance(raw_cookies, list):
            raise ValueError("Cookies JSON must be a list")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid cookies JSON: {exc}")

    page = await manager.get_or_open_page(platform)
    sanitized = []
    for c in raw_cookies:
        if not isinstance(c, dict) or "name" not in c or "value" not in c:
            continue
        item = {
            "name": str(c["name"]),
            "value": str(c["value"]),
            "domain": c.get("domain", f".{platform}.com"),
            "path": c.get("path", "/"),
            "secure": bool(c.get("secure", True)),
            "httpOnly": bool(c.get("httpOnly", False)),
        }
        sanitized.append(item)

    if not sanitized:
        raise HTTPException(status_code=400, detail="No valid cookie objects found")

    await manager.contexts[platform].add_cookies(sanitized)
    await page.goto(PLATFORM_URLS[platform]["home"], wait_until="domcontentloaded", timeout=30000)
    logged_in = await manager.is_logged_in(platform)
    return {"platform": platform, "logged_in": logged_in, "cookies_added": len(sanitized)}


@app.get("/api/status/{platform}")
async def status_platform(platform: str) -> dict:
    if platform not in PLATFORM_URLS:
        raise HTTPException(status_code=400, detail="Unsupported platform")
    logged_in = await manager.is_logged_in(platform)
    page = manager.pages.get(platform)
    return {
        "platform": platform,
        "headless": HEADLESS,
        "browser_open": page is not None and not page.is_closed(),
        "logged_in": logged_in,
        "current_url": page.url if page and not page.is_closed() else None,
    }


@app.post("/api/disconnect/{platform}")
async def disconnect_platform(platform: str) -> dict:
    await manager.close_platform(platform)
    return {"platform": platform, "disconnected": True}


def compute_linkedin_tpr(from_date: Optional[str]) -> str:
    if not from_date:
        return "r604800"
    try:
        dt = datetime.strptime(from_date, "%Y-%m-%d")
        days = max(1, (datetime.now() - dt).days)
        if days <= 1:
            return "r86400"
        if days <= 7:
            return "r604800"
        return "r2592000"
    except ValueError:
        return "r604800"


async def fetch_linkedin_jobs(page: Page, query: str, from_date: Optional[str]) -> List[dict]:
    tpr = compute_linkedin_tpr(from_date)
    search_url = f"https://www.linkedin.com/jobs/search/?keywords={quote_plus(query)}&f_TPR={tpr}"
    await page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(2500)

    jobs = await page.evaluate(
        """() => {
            const items = [];
            const cards = document.querySelectorAll('.job-card-container, .jobs-search-results__list-item, li.occludable-update');
            cards.forEach((card, idx) => {
                if (items.length >= 8) return;
                const titleEl = card.querySelector('a.job-card-list__title, a.job-card-container__link, strong');
                const companyEl = card.querySelector('.job-card-container__primary-description, .artdeco-entity-lockup__subtitle');
                const locEl = card.querySelector('.job-card-container__metadata-wrapper li, .artdeco-entity-lockup__caption');
                const linkEl = card.querySelector('a[href*="/jobs/view/"]');
                const title = titleEl ? titleEl.innerText.trim() : '';
                if (!title) return;
                items.push({
                    id: 'li-' + idx,
                    title: title,
                    company: companyEl ? companyEl.innerText.trim() : 'Company listed on LinkedIn',
                    location: locEl ? locEl.innerText.trim() : 'Location on listing',
                    postedDate: 'Recent',
                    url: linkEl ? linkEl.href.split('?')[0] : window.location.href,
                });
            });
            return items;
        }"""
    )
    return jobs


async def fetch_naukri_jobs(page: Page, query: str) -> List[dict]:
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-") or "ai"
    search_url = f"https://www.naukri.com/{slug}-jobs"
    await page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
    await page.wait_for_timeout(2500)

    jobs = await page.evaluate(
        """() => {
            const items = [];
            const cards = document.querySelectorAll('.srp-jobtuple-wrapper, article.jobTuple');
            cards.forEach((card, idx) => {
                if (items.length >= 8) return;
                const titleEl = card.querySelector('a.title');
                const companyEl = card.querySelector('a.comp-name, .companyInfo a');
                const locEl = card.querySelector('.locWdth, .location span');
                const dateEl = card.querySelector('.job-post-day, .fleft.postedDate');
                const title = titleEl ? titleEl.innerText.trim() : '';
                if (!title) return;
                items.push({
                    id: 'nk-' + idx,
                    title: title,
                    company: companyEl ? companyEl.innerText.trim() : 'Company listed on Naukri',
                    location: locEl ? locEl.innerText.trim() : 'India',
                    postedDate: dateEl ? dateEl.innerText.trim() : 'Recent',
                    url: titleEl && titleEl.href ? titleEl.href : window.location.href,
                });
            });
            return items;
        }"""
    )
    return jobs


async def fetch_ai_updates(page: Page, platform: str) -> List[str]:
    if platform == "linkedin":
        await page.goto(
            "https://www.linkedin.com/search/results/content/?keywords=artificial%20intelligence&sortBy=%22date_posted%22",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await page.wait_for_timeout(2500)
        snippets = await page.evaluate(
            """() => {
                const out = [];
                document.querySelectorAll('.feed-shared-update-v2__description, .update-components-text').forEach((el) => {
                    if (out.length >= 4) return;
                    const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (txt.length > 40) out.push(txt.slice(0, 180) + '...');
                });
                return out;
            }"""
        )
        return snippets
    else:
        await page.goto("https://www.naukri.com/generative-ai-jobs", wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(2000)
        snippets = await page.evaluate(
            """() => {
                const out = [];
                document.querySelectorAll('.srp-jobtuple-wrapper a.title').forEach((el) => {
                    if (out.length >= 4) return;
                    const txt = (el.innerText || '').trim();
                    if (txt) out.push('Active AI role: ' + txt);
                });
                return out;
            }"""
        )
        return snippets


@app.post("/api/chat")
async def handle_chat(req: ChatRequest) -> dict:
    if req.platform not in PLATFORM_URLS:
        raise HTTPException(status_code=400, detail="Unsupported platform")

    page = await manager.get_or_open_page(req.platform)
    lower = req.message.lower()

    if "fetch" in lower or "job" in lower:
        query = "AI Engineer"
        m = re.search(r"for\s+([a-zA-Z0-9\s\+\#]+?)(?:\s+from|\s+between|$)", req.message, re.I)
        if m:
            query = m.group(1).strip()

        if req.platform == "linkedin":
            jobs = await fetch_linkedin_jobs(page, query, req.from_date)
        else:
            jobs = await fetch_naukri_jobs(page, query)

        return {
            "reply": f"Fetched {len(jobs)} live {req.platform.title()} listing(s) for '{query}'."
            if jobs
            else f"No listings could be extracted on {req.platform.title()}—ensure your session is signed in (or import cookies in Cloud Mode).",
            "jobs": jobs,
        }

    if "ai" in lower or "happening" in lower or "trend" in lower:
        snippets = await fetch_ai_updates(page, req.platform)
        if snippets:
            bullets = "\n".join(f"• {s}" for s in snippets)
            return {"reply": f"Live AI updates from {req.platform.title()}:\n{bullets}", "jobs": []}
        return {
            "reply": f"Could not read live feed snippets on {req.platform.title()}. Make sure you are signed in.",
            "jobs": [],
        }

    return {
        "reply": f"Connected to {req.platform.title()}. Ask me to fetch live jobs (e.g., 'Fetch AI jobs') or check what is happening around AI.",
        "jobs": [],
    }


@app.post("/api/apply")
async def open_job_to_apply(req: ApplyRequest) -> dict:
    page = await manager.get_or_open_page(req.platform, req.job_url)
    return {
        "opened": True,
        "url": page.url,
        "message": "Opened the job listing in the browser session.",
    }
