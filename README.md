# CareerConnect AI — Cloud & Local Browser Agent

This project runs **CareerConnect AI** with a **FastAPI + Playwright** backend, ready to run either **locally on your computer** or **hosted in the cloud** (Render, Railway, Fly.io, or any Docker VPS) so you can open it from your phone.

## Option 1: Deploy to Cloud (Render / Railway / Docker)

1. Push this folder to a GitHub repo.
2. On **Render** (uses `render.yaml` automatically) or **Railway**: create a new **Web Service** from the repo using the **Dockerfile**.
3. Open your deployed HTTPS URL on your phone or desktop.
4. Because cloud servers run headless (`HEADLESS=true`), click **Import Cookies** in the workspace to paste your exported LinkedIn/Naukri session cookies JSON.

Or run via Docker anywhere:

```bash
docker build -t careerconnect-ai .
docker run -p 8000:8000 -e HEADLESS=true careerconnect-ai
```

## Option 2: Run Locally on Your Computer

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
uvicorn server:app --reload --port 8000
```

Open **http://localhost:8000**. Clicking LinkedIn or Naukri opens a real Chromium window (`HEADLESS=false` by default) for you to sign in directly.
