# Farmly

Sprint 01 is a local marketplace prototype. An invited farmer can save, review,
publish and close a produce listing. An invited buyer can browse active listings
and filter by crop, locality and pickup date.

## Run locally

Use Python 3.11+ and a running local PostgreSQL instance. From the repo root in
PowerShell, create the virtual environment and copy the example configuration.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Using `psql -U postgres -d postgres` or your PostgreSQL admin role, create a
login and an empty database. The `\password` command prompts without writing
the password in SQL history.

```sql
CREATE ROLE farmly LOGIN;
\password farmly
CREATE DATABASE farmly OWNER farmly;
CREATE DATABASE farmly_test OWNER farmly;
```

Set `FARMLY_DATABASE_URL` in `.env` to the local connection string with the
database role's password. Percent-encode reserved characters in the URL.
The two optional demo password variables can be left blank to prompt on seed.
Choose distinct passwords of 12–256 characters. Keep `.env` local.

```powershell
.\.venv\Scripts\python -m alembic upgrade head
.\.venv\Scripts\python -m app.seed
.\.venv\Scripts\python -m uvicorn app.main:create_app --factory --host 127.0.0.1
```

Open <http://127.0.0.1:8000>. The database-backed health check is at
<http://127.0.0.1:8000/health>. The seed can run again without duplicating
accounts or replacing their passwords. The default cookie settings support
loopback HTTP. Set `FARMLY_COOKIE_SECURE=true` when serving over HTTPS.

On macOS or Linux, use `.venv/bin/python` in the commands and
`cp .env.example .env` to copy the configuration.

## Try the farmer and buyer flow

1. Sign in as `farmer@farmly.test` with the password entered during seeding.
   Choose **New listing** and enter **Tomatoes**, **Demo Nagar**, **100 kg**
   and **₹25/kg**. Pick a future date with a 09:00–11:00 IST window and use
   fictional pickup instructions, such as **Gate code 9876**.
2. Select **Save and review**. Check the exact pickup window and price, then
   select **Publish listing**. You can also edit the draft from the review screen.
3. In a private browsing window, sign in as `buyer@farmly.test`. Filter for
   **Tomatoes**, **Demo Nagar** or the chosen date. Crop and locality match
   whole values without regard to case. The date matches windows that overlap
   that calendar day in Asia/Kolkata. Open the listing to see **100 kg**
   available at **₹25.00/kg** and the public pickup window.
4. In the farmer window, select **Close listing**. Refresh the buyer's results
   to see it disappear. The former detail URL returns HTTP 404.

## Run the Sprint 01 acceptance checks

Use the separate `farmly_test` database created during setup. The test role
must be able to create schemas in it. The suite migrates a fresh disposable
schema, seeds twice and removes that schema after the run.

```powershell
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
$env:FARMLY_TEST_DATABASE_URL = 'postgresql+psycopg://farmly:YOUR_ENCODED_PASSWORD@127.0.0.1:5432/farmly_test'
.\.venv\Scripts\python -m pytest -q
```

The checks cover database constraints, seed repeatability, session expiry and
logout, the tomato listing workflow, filter behavior, draft and expired listing
visibility, close and published edit restrictions, role and owner enforcement,
private pickup details, and missing and invalid CSRF tokens.

## Sprint boundary

Reservations and collection, Marathi speech, the selling assistant, live
integrations and pilot deployment are future sprint work.
