# Car Maintenance Manager

A mobile-friendly, single-user vehicle maintenance tracker built with FastAPI, SQLAlchemy, and PostgreSQL. Designed for Railway deployment.

## Features
- Multiple vehicle profiles and odometer updates
- Maintenance items with mileage and calendar intervals
- Due / due-soon / overdue calculations
- Service history, provider, notes, and costs
- JSON backup export and restore into an empty database
- HTTP Basic password gate for a private single-user app

## Local run
1. Create a Python 3.12 virtual environment.
2. `pip install -r requirements.txt`
3. Copy `.env.example` to `.env`, set `APP_PASSWORD`, and export the variables (or use a dotenv runner).
4. `uvicorn app.main:app --reload`
5. Open http://localhost:8000

## Railway deployment
1. Create a private GitHub repository named `CarMaintenanceManager` and push this project.
2. In Railway, create a new project and choose Deploy from GitHub Repo.
3. Select `CarMaintenanceManager`.
4. Add a PostgreSQL service to the same Railway project.
5. In the app service Variables, add:
   - `DATABASE_URL=${{Postgres.DATABASE_URL}}`
   - `APP_USERNAME=owner` (or your preferred username)
   - `APP_PASSWORD=<long unique secret>`
6. Deploy. Railway uses the included Dockerfile and railway.json health check.
7. In service Settings > Networking, generate a domain.
8. Visit the domain. Your browser will request the username and password.

**Privacy note:** HTTP Basic authentication protects the application routes, but a generated Railway domain is internet-reachable. Use a strong unique password, do not share the URL/credentials, and consider Railway private networking or an additional access layer if you need network-level restrictions. Do not put secrets in GitHub.

## Database
Railway PostgreSQL is persistent. The app normalizes Railway's `postgres://` URL to `postgresql://`. Tables are created automatically at startup. For production evolution, add Alembic migrations before making schema changes.

## Backups
Use Export backup regularly and keep the JSON file somewhere safe. Import is intentionally restricted to an empty database to avoid accidental overwrites.

## Important maintenance guidance
The app does not prescribe universal intervals. Confirm all service intervals, capacities, and fluid specifications against the exact vehicle's owner's manual and manufacturer maintenance system. Maintenance reminders are based on intervals you enter.
