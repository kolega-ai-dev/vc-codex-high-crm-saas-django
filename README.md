# Customer Operations CRM

A realistic Django/Postgres customer operations CRM for B2B SaaS account, support, renewal, document, and integration workflows.

## What Is Implemented

- Role-aware dashboards for `platform_admin`, `account_manager`, `support_agent`, and `customer_contact`.
- Organization CRUD, contact invite acceptance, deal/renewal management, escalation workflow, customer portal, and document upload/download.
- Document categories and visibility controls for contracts, security questionnaires, invoices, and onboarding files.
- API key creation, rotation, revocation, masked display, one-time secret reveal, and scoped JSON endpoint access.
- Webhook configuration with local mock test deliveries and delivery history.
- CSV imports for organizations and contacts, plus audited CSV exports for renewals, health, and escalations.
- Admin user management, role changes, account enable/disable, plan settings, notifications, audit log, and a local scheduled-style renewal reminder command.
- Focused tests for authorization, internal-note isolation, API key scoping/rotation, report permissions, and workflow transitions.

## Tech Stack

- Python 3.11+
- Django 5.2
- PostgreSQL via Django ORM and `psycopg`
- Server-rendered Django templates with a local responsive CSS design system
- Local filesystem uploads under `media/`

## Local Setup

Create and activate a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Create a local PostgreSQL database. With a local Postgres user matching your shell user:

```bash
createdb generated_crm_saas_django
```

Or start the included Postgres container and copy the example env:

```bash
docker compose up -d postgres
cp .env.example .env
```

Run migrations and seed demo data:

```bash
python manage.py migrate
python manage.py seed_demo --reset
```

Start the app:

```bash
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/`.

## Demo Credentials

All demo accounts use password `DemoPass123!`.

| Role | Email |
| --- | --- |
| Platform admin | `admin@customerops.test` |
| Account manager | `manager@customerops.test` |
| Support agent | `support@customerops.test` |
| Customer contact | `customer@acme.test` |

## Core Workflows To Try

1. Sign in as `manager@customerops.test`, import contacts from `/imports/`, create an organization, invite a contact, upload a contract, and mark it customer visible.
2. Sign in as `support@customerops.test`, open an escalation, add an internal note, add a customer-visible update, and transition the escalation to resolved.
3. Sign in as `customer@acme.test`, use `/portal/`, download a customer-visible document, open or reply to an escalation, and confirm internal notes are not visible.
4. Sign in as `admin@customerops.test`, rotate an organization's API key from the organization detail page, test a webhook, export renewal risk, and review `/admin-portal/audit-log/`.

## Imports And Exports

Contact CSV headers:

```csv
organization,email,name,phone,title,permission
Acme Analytics,new.contact@example.test,+1-555-0199,Customer Admin,technical
```

Organization CSV headers:

```csv
name,plan,status,owner_email,renewal_date,billing_contact_email,health_score,health_state,risk_notes
Example Co,Growth,active,manager@customerops.test,2026-08-31,billing@example.test,76,healthy,Mock internal note
```

Exports are available from `/reports/` and are audited.

## API And Webhook Demo

Create an API key from an organization detail page. The full secret is displayed only once. Use it with:

```bash
curl -H "Authorization: Bearer <copied-secret>" \
  http://127.0.0.1:8000/api/v1/organizations/<org-id>/summary/
```

Webhook tests are local mocks. No external network call is made; each test stores URL, event type, result, timestamp, and response summary.

## Background-Style Job

Run renewal reminders locally:

```bash
python manage.py send_renewal_reminders --days 45
```

The command creates notifications and audit entries for accounts renewing within the configured window.

## Reset And Reseed

For a clean demo state:

```bash
python manage.py seed_demo --reset
```

For a full database rebuild:

```bash
dropdb generated_crm_saas_django
createdb generated_crm_saas_django
python manage.py migrate
python manage.py seed_demo --reset
```

## Tests And Checks

```bash
python manage.py check
python manage.py test
```

The test suite covers customer document visibility, internal-note isolation, assigned-account restrictions, support report limits, API key scope/rotation audit, and escalation transitions.

## UI Summary

The app uses a local responsive CSS component system with an app shell, role-aware sidebar navigation, sticky topbar, summary cards, accessible focus states, semantic status badges, tables, workflow forms, empty states, and success/error alerts. Primary navigation is grouped into workspace, reports/imports, and admin sections based on role.

## Security Controls

- Django auth sessions, password reset through local console email, CSRF protection, HTTP-only cookies, and password validators.
- Server-side role and object authorization on protected views, exports, downloads, imports, integration actions, and JSON API access.
- Customer contacts are scoped to their own organization and only receive customer-visible documents/comments.
- Internal deal notes, escalation notes, risk notes, and audit logs are hidden from customer portal views.
- Uploaded files are extension-limited, size-limited, stored locally, and downloaded only after authorization checks.
- API and webhook secrets are hashed at rest; API keys reveal the full secret only at creation/rotation.
- Audit entries are written for role changes, API key actions, exports, imports, document downloads, deal changes, and workflow actions.

## Completion Notes

All requested core requirements are implemented. No known requirement is intentionally left incomplete.
