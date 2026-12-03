# Relocate.Jobs

Search live roles for people in India moving to the US, UK, Germany, Netherlands, Ireland, or Canada, and see whether a company appears able to sponsor a work visa.

Sponsorship status is guidance. Always confirm with the employer and the official government site before you rely on it.

## Run locally

Requirements: Python 3.11.

```powershell
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8010
```

On macOS or Linux, activate with `source .venv/bin/activate` and copy the env file with `cp .env.example .env`.

Open `frontend/index.html` in a browser, or serve it:

```powershell
cd frontend
python -m http.server 5500
```

Then visit `http://127.0.0.1:5500`. The page calls `http://127.0.0.1:8010`. Port 8000 is often already taken on this machine, so local defaults use 8010. Change the `API_BASE` constant at the top of the script in `frontend/index.html` if the API lives somewhere else.

Health check: `http://127.0.0.1:8010/api/health`

Interactive docs: `http://127.0.0.1:8010/docs`

Tests (no network and no API keys):

```powershell
cd backend
.venv\Scripts\python -m pytest
```

## API keys you need

| Key | Required? | Where |
| --- | --- | --- |
| `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` | Only for Adzuna listings in the UK, US, Germany, Netherlands, and Canada | Free registration at https://developer.adzuna.com/ |
| UK, US, and Netherlands sponsor data | No key | Public registers. Downloads can be slow, blocked, or large. |
| Arbeitnow, Remotive, Remote OK, Hacker News, RSS | No key | Public endpoints. They can rate-limit or change without notice. |

Put secrets in `backend/.env`. Do not commit that file. `.env.example` lists the variable names only.

`FRONTEND_ORIGIN` defaults to `*` so local `file://` and localhost pages can call the API. On Render, set it to your GitHub Pages origin, for example `https://yourname.github.io`. The API also allows `http://localhost` and `http://127.0.0.1` on any port.

## Data sources

Job listings:

- [Adzuna](https://developer.adzuna.com/) for `gb`, `us`, `de`, `nl`, and `ca`. Ireland is not on Adzuna. Missing keys are logged and that source returns nothing.
- [Arbeitnow](https://www.arbeitnow.com/api/job-board-api) for Germany and wider Europe, including visa and relocation flags when the feed provides them.
- [Remotive](https://remotive.com/api/remote-jobs) and the [Remote OK](https://remoteok.com/api) JSON feed, keeping roles open to India, worldwide, or the destination.
- Hacker News “Who is hiring” via the Algolia HN API. Only comments that mention a visa or relocation are kept.
- Public RSS from We Work Remotely. An HTML listing page is fetched only when its `robots.txt` allows `RelocateJobs/1.0`, at about one request per second.

This app does not scrape LinkedIn, Indeed, Glassdoor, or Naukri.

Sponsorship:

- **UK:** Home Office [Register of licensed sponsors: workers](https://www.gov.uk/government/publications/register-of-licensed-sponsors-workers). The loader finds the current CSV on that page and keeps Skilled Worker routes.
- **US:** [USCIS H-1B Employer Data Hub](https://www.uscis.gov/tools/reports-and-studies/h-1b-employer-data-hub) and the [DOL LCA disclosure data](https://www.dol.gov/agencies/eta/foreign-labor/performance). Those full files are too large to download on a free host. Put a small summary CSV at `backend/app/data/h1b_employers.csv`, or set `US_H1B_CSV_URL` to a direct URL of a file under 80 MB. Expected columns: an employer name plus `approvals` or `h1b_count`. A `fiscal_year` or `year` column is summed across the last three calendar years. Downloads over 80 MB are aborted. Data files are gitignored.
- **Netherlands:** [IND public register of recognised sponsors](https://ind.nl/en/public-register-recognised-sponsors). HTML tables are parsed only when `robots.txt` allows it. The live page is often a search app with no static table; in that case the loader logs the URL and continues.
- **Germany, Ireland, Canada:** no simple public sponsor list. Status comes from Arbeitnow flags and the description scanner, otherwise `unknown`.

Company names are lowercased, punctuation is removed, and these suffixes are stripped: Ltd, Limited, Inc, Incorporated, LLC, GmbH, B.V., BV, PLC, Corp, Corporation. Exact normalized matches win. Otherwise rapidfuzz `token_set_ratio` must be at least 90.

Each job gets `sponsorship_status`:

- `verified` — company is on the official list for that country.
- `likely` — the posting indicates visa or relocation support, or the employer has at least 10 H-1B approvals in the loaded three-year window, and the company is not on the official list for the destination. Wording says this is an indication, not a guarantee.
- `unlikely` — the description says there is no sponsorship, existing right to work is required, citizens only, security clearance, or an existing green card is required. Mentioning green card sponsorship is not treated as a negative.
- `unknown` — no signal.

The sponsor refresh runs in the background at startup and then weekly. A failed download does not stop the API or wipe a previous good copy when the new parse is empty.

Job searches are cached in SQLite for six hours per query and country.

## Deploy

`render.yaml` defines a free Render web service. Root directory is `backend`. Start command is `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Set `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, and `FRONTEND_ORIGIN` in the Render dashboard. The free instance sleeps and the first request after idle time can take about 30 seconds. SQLite on Render’s ephemeral disk is wiped on redeploy, so the sponsor tables reload on the next boot.

GitHub Pages: publish the `frontend` folder (or copy `frontend/index.html` to the Pages site). Edit `API_BASE` in that file to the Render URL, and set `FRONTEND_ORIGIN` on the API to the Pages origin.

## Limitations

- Listings are incomplete. Boards change, rate-limit, and omit roles.
- Adzuna returns nothing until you add a free key. Ireland is not an Adzuna country.
- There is no official sponsor register in this app for Germany, Ireland, or Canada.
- US H-1B coverage depends on the summary file you supply. The multi-GB DOL disclosure is not downloaded.
- The Dutch IND register may not be present as a static HTML table.
- A fuzzy company match can confuse similarly named employers. `verified` still only means “name matched a loaded register,” not that this specific role will be sponsored.
- Render’s free tier sleeps. The first hit after sleep is slow, and sponsor data stored only on the instance disk does not survive a redeploy.
- Cached searches can be up to six hours old.
