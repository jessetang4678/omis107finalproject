# Marketplace

A local buy-and-sell marketplace. Sellers post listings, buyers search for items
and message sellers about them, and administrators handle reports from both sides
with warnings, bans, and content removal.

**Live site:** https://marketplace-fcbdp5lcba-uc.a.run.app

## The problem

General classifieds sites leave buyers and sellers to sort out trust on their own:
anyone can post anything, there's no record tying a conversation to an item, and
bad actors face few consequences. This app keeps every conversation attached to a
listing, lets users report listings, reviews and people, and gives administrators
the tools to act on those reports.

## Roles

| Role | How you get it | What they can do |
|---|---|---|
| **Buyer** | Chosen at sign up | Browse and search listings, message sellers about a listing, review sellers they've contacted, report users, listings, and reviews |
| **Seller** | Chosen at sign up | Everything a buyer can browse, plus create, edit, mark sold, and delete their own listings, and reply to buyers who message them |
| **Admin** | Created from the command line only | Review reports, warn or ban users, remove listings and reviews, keep private notes on users, read any conversation |

A user picks Buyer or Seller once, right after signing up, and can't change it.
Admin can't be chosen through the website.

### How the system starts

There are no accounts when the app is first deployed. The first administrator is
created from the command line (see [Creating an admin](#creating-an-admin)).
Buyers and sellers then sign up through the website. Admins can't be created by
anyone through the site, so a regular user can never promote themselves.

## Features

| Page | URL | Who can use it |
|---|---|---|
| Sign up, log in | `/signup`, `/login` | Anyone |
| Log out | `POST /logout` | Logged-in users |
| Role picker | `/choose-role` | New users who haven't chosen yet |
| Marketplace with search and filters | `/marketplace` | Everyone with a role |
| Listing detail | `/listings/<id>` | Everyone; removed listings only for their seller and admins |
| Seller profile and reviews | `/sellers/<id>` | Everyone |
| Checkout and offers | `/listings/<id>/checkout`, `/listings/<id>/offer` | Buyers only |
| Order detail | `/orders/<id>` | The order's buyer and seller, and admins |
| Buyer order history | `/orders` | Buyers only |
| Messages inbox and conversations | `/messages` | The buyer and seller in that conversation; admins can read |
| Report a user, listing, or review | `/report` | Buyers and sellers |
| Settings (display name, password) | `/settings/` | Everyone with a role |
| Seller portal: listings and Sales tab | `/seller/`, `/seller/sales` | Sellers only |
| Admin portal: reports inbox and user search | `/admin/` | Admins only |

**Marketplace search** filters by keyword (title and description), category,
price range, location, and "no shipping fee", and sorts by newest or price.
Results are paginated, and filters are kept when moving between pages. Listings with an open order show a Pending badge. Sold and
removed listings don't appear.

## Workflows

**Selling an item**
1. A seller creates a listing with a title, description, price, optional
   shipping fee, location, category, and up to 5 photos (the first is the cover).
2. Buyers find it in the marketplace and open a conversation from the listing page.
3. The seller replies in that conversation. Sellers can't start conversations.
4. The buyer either clicks **Buy now** and places the order at the listed price
   plus shipping, or **Makes an offer** below the listed price.
5. Placing an order, or the seller accepting an offer, makes the listing
   **pending** so no one else can buy it, and declines any other open offers.
   Payment is simulated: the order gets a reference like `SIM-7F3A9C` and no card
   details are ever collected.
6. The seller marks the order **shipped**, and the buyer confirms it arrived,
   which completes the order and marks the listing **sold**. Before shipping,
   either side can cancel, which puts the listing back on the market.
7. After a completed order, the buyer can leave one review for that order
   (posting again updates it).

**Reporting and moderation**
1. A buyer or seller reports a user, optionally pointing at one of their listings
   or reviews, with a reason and details.
2. The report appears in the admin portal's inbox.
3. An admin opens it, sees the reported content and the user's moderation
   history, and closes it with one outcome: dismiss, remove the reported content
   only, warn, temporary ban (1 to 365 days), or permanent ban. A warning or ban
   can also remove the listing or review. The admin's reason is saved as a
   private note and, for warnings and bans, shown to the user.
4. A warned user sees a banner until they dismiss it. A banned user is logged out
   on their next request and can't log back in until the ban ends. An admin can
   lift a ban early.

## Rules the server enforces

Every rule below is checked on the server, not just hidden in the page.

- Every page except sign up, log in, and log out requires login and a chosen role.
- Seller pages return 403 to anyone who isn't a seller, and admin pages to anyone
  who isn't an admin.
- Sellers can only edit or delete their **own** listings, and only while the
  listing has no order. Another
  seller's listing returns 404.
- Only the buyer and seller in a conversation (and admins) can read it.
- Buyers start conversations, only about active listings. Sellers can only reply.
- Only buyers can check out or make offers. Offers must be below the listed price.
- Two buyers can't buy the same item: the listing is claimed with one conditional
  `UPDATE ... WHERE status = 'active'`, so only one request can win.
- Each order step is allowed only from the right status and by the right person:
  the seller accepts, declines, and ships; the buyer confirms delivery. The wrong
  person gets a 403. A step that's already been done, such as a double click on
  Mark as shipped, shows "This order has already been updated" and returns to the
  order page. Shipped orders can't be cancelled.
- Order prices are copied when the order is placed, so editing the listing later
  doesn't change them.
- Orders are visible only to their buyer and seller, plus admins.
- A buyer can review a seller only after a completed order, once per order.
  Sellers can't leave reviews.
- When an admin removes a listing, its open orders and offers are cancelled.
- Users can't report themselves or admins, and a duplicate open report is ignored.
- Admins can't moderate other admins.
- Listing photos must be real JPG, PNG, or WebP files of 2 MB or less, checked by
  the file's contents, not its name. A listing has 1 to 5 photos.
- The photo bucket is private. Photos are only served through the app, which
  applies the listing's visibility rules first, so a removed listing's photos
  stay hidden too.
- A message can carry one photo (for example, "the item arrived damaged"). Only
  the buyer and seller in that conversation, plus admins, can open it.
- Users can report a single message from the other person in a conversation
  they're part of. When an admin removes a message (from a report, or directly
  with "Remove message"), both people see "This message was removed by a
  moderator." instead of its text and photo. Admins still see the original.
- "Remove the reported content only" is offered only when a report points at a
  listing, review, or message, so a report can't be closed as if content were
  removed when there was none.
- A report can carry up to 3 evidence photos. Only admins can open them; not
  even the reporter can view them afterwards.
- Moderation notes are only ever shown to admins.
- Five wrong passwords for one username within 15 minutes lock that username
  for the rest of the window.
- Changing your password logs out every other session on your account.

## Architecture

```
Browser ──HTTPS──▶ Google Cloud Run ──▶ gunicorn ──▶ Flask app ──▶ Neon PostgreSQL
                   (container, scales                 (SQLAlchemy + psycopg)
                    to zero when idle)
```

- **Cloud Run** builds a container from this repository (`gcloud run deploy --source .`)
  and starts it with the command in `Procfile`. Its disk is temporary, so nothing is
  stored there.
- **Neon PostgreSQL** holds all data except photo files. Because the data
  lives outside the container, redeploying never erases accounts, listings, or
  messages.
- **Google Cloud Storage** holds listing photos in a private bucket
  (`omis107-marketplace-photos`, plus `-dev` for development). The database
  keeps only each photo's name in the bucket, which keeps it small. Cloud Run
  reaches the bucket with its service account, so there's no key to manage.
- **Flask-Migrate** (Alembic) changes the database schema. Each change is a
  versioned file in `migrations/versions/`. A new deploy can't drop or reset
  tables; schema changes only happen when someone runs `flask db upgrade`.

### Code layout

```
run.py                  entry point (gunicorn runs run:app)
config.py               settings, read from environment variables / .env
app/__init__.py         app factory: database, migrations, login, CSRF, blueprints, security headers
app/models.py           User model, roles, session tokens, failed logins
app/ai.py               Claude API call for AI search (structured JSON output)
app/storage.py          photo storage: Cloud Storage bucket, local folder, or in-memory for tests
app/decorators.py       @role_chosen_required: login + chosen role
app/auth/               sign up, log in (with lockout), log out, role picker
app/main/               index redirect
app/market/
  __init__.py           ban enforcement, warning banner, error pages, create-admin command
  models.py             listings, messages, reviews, reports, moderation tables
  permissions.py        @role_required("seller") / ("admin")
  forms.py              all form validation
  marketplace.py        search, listings, seller profiles, messages, reports
  orders.py             checkout, offers, order status changes, order history, sales, reviews
  order_models.py       orders table and statuses
  ai_search.py          AI search page, candidate listings, hourly limit
  ai_models.py          AI search log (also the hourly limit)
  seller.py             seller portal: create / edit / delete listings
  uploads.py            shared photo checks, uploads, and serving (listings, messages, reports)
  admin.py              admin portal: reports, user moderation, notes
  settings.py           display name and password
app/templates/          Jinja templates
migrations/             database schema history
tests/                  pytest suite
```

### What happens on a request

1. Cloud Run receives the request and passes it to gunicorn, which hands it to Flask.
2. Flask-Login loads the user from the signed session cookie.
3. A `before_request` hook checks for an active ban. If there is one, it logs the
   user out and redirects to the login page with the reason.
4. The route's decorators check login, chosen role, and required role (403 if not
   allowed).
5. The route checks ownership of the record it touches, for example that the
   listing belongs to this seller (404 if not), validates the form (CSRF token
   included), and reads or writes the database through SQLAlchemy.
6. A Jinja template renders the response.

### Back-end logic example: a report becomes a ban

1. `POST /report` validates the reason and details, refuses self-reports and
   reports against admins, skips a duplicate open report, and saves a `Report`.
2. The admin's `POST /admin/reports/<id>` records a `ModerationAction` (warning,
   temporary ban with an expiry time, or permanent ban), marks the report
   resolved, and, if chosen, sets the listing or review status to removed.
3. Whether a user is banned is worked out from history, not a flag: the
   **newest** ban or unban action decides, and a temporary ban whose expiry has
   passed counts as no ban. So lifting a ban is just a new "unban" action, and
   the full history stays visible to admins.
4. On the banned user's next request, the `before_request` hook from step 3 above
   ends their session.

### Data model

| Table | Holds | Owner |
|---|---|---|
| `users` | Username (unique, case-insensitive), display name, password hash, role | The user |
| `listings` | Item details, status (active / pending / sold / removed). Older listings may still hold their photo here until moved | The seller |
| `listing_photos` | Each photo's name in the bucket, type, and order (first = cover) | The seller |
| `report_photos` | Evidence photos attached to a report (name in the bucket, type, order) | The reporter; seen only by admins |
| `messages` | One message, with an optional photo (its name in the bucket) and when/by whom it was removed; a conversation is a listing plus a buyer | Buyer and seller of that conversation |
| `reviews` | Rating and text, one per completed order, status (active / removed) | The buyer who wrote it |
| `reports` | Reporter, reported user, optional listing, review, or message, reason, status | The reporter; handled by admins |
| `moderation_actions` | Warnings, bans, unbans, with expiry and admin | Admins |
| `moderation_notes` | Private admin notes on a user | Admins |
| `orders` | Buyer, seller, listing, copied prices, status, simulated payment reference | Buyer and seller of that order |
| `ai_searches` | Who ran an AI search, what they typed, and how it went; also the hourly limit | The user who searched |
| `failed_logins` | Typed username and time of each wrong password; drives the login lockout | System |

## Setup (local development)

Requires Python 3 and access to the team's Neon project.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then fill in the values
flask db upgrade                   # create or update the tables
python run.py
```

Open http://127.0.0.1:5000.

### Configuration

Set these in `.env` locally. `.env` is ignored by Git and never committed;
`.env.example` lists the names with placeholder values.

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Signs session cookies and CSRF tokens. A long random string, e.g. `python3 -c "import secrets; print(secrets.token_hex(32))"` |
| `DEV_DATABASE_URL` | Neon **development** database. Used locally; takes priority over `DATABASE_URL` when set |
| `DATABASE_URL` | Neon **production** database. The only database URL Cloud Run is given |
| `ANTHROPIC_API_KEY` | Claude API key for AI search. Without it, AI search shows a friendly "unavailable" message |
| `GCS_BUCKET` | Photo bucket: `omis107-marketplace-photos-dev` locally, `omis107-marketplace-photos` on Cloud Run. Not a secret. Leave it unset locally to keep photos in `instance/photos`. Using the bucket locally needs `gcloud auth application-default login` once |

Neon's `postgresql://` URLs can be pasted as-is; `config.py` switches them to the
`psycopg` driver. With no database URL set, the app falls back to a local SQLite
file (run `flask db upgrade` once to create its tables).

### Creating an admin

```bash
flask create-admin --username admin
```

It prompts for a password, or reads `ADMIN_PASSWORD` from the environment. To
create one in production instead, prefix the command with `DEV_DATABASE_URL=`
(see below).

### Changing the database schema

1. Edit the models.
2. `flask db migrate -m "describe the change"` and read the generated file in
   `migrations/versions/`.
3. `flask db upgrade` to apply it to the dev database.
4. Commit the migration file with the code change.

After pulling someone else's changes, run `flask db upgrade`.

### Running the tests

```bash
pytest
```

Tests use an in-memory SQLite database and never touch Neon.

## Deployment (Google Cloud Run)

Google Cloud project: `omis107-marketplace`, region `us-central1`, service
`marketplace`.

1. **Update the production schema first.** The empty `DEV_DATABASE_URL=` makes
   this one command use the production `DATABASE_URL`:
   ```bash
   DEV_DATABASE_URL= flask db upgrade
   ```
2. **Deploy.** The secret key, production database URL, and Claude API key are
   stored in Google Secret Manager (`secret-key`, `database-url`,
   `anthropic-api-key`) and handed to Cloud Run by name, so they're never typed,
   committed, or visible in the service's settings:
   ```bash
   gcloud run deploy marketplace --project omis107-marketplace --source . --region us-central1 --allow-unauthenticated --set-secrets "SECRET_KEY=secret-key:latest,DATABASE_URL=database-url:latest,ANTHROPIC_API_KEY=anthropic-api-key:latest" --update-env-vars GCS_BUCKET=omis107-marketplace-photos
   ```
3. **Move old photos** (only needed once, after the deploy that introduced the
   bucket). Copies any photo still stored in the database into the bucket; safe
   to run again:
   ```bash
   DEV_DATABASE_URL= GCS_BUCKET=omis107-marketplace-photos flask move-photos-to-gcs
   ```

`.gcloudignore` keeps `.env`, `.git`, and the virtual environment out of the
uploaded source. On Cloud Run the app refuses to start without a real
`SECRET_KEY` or without `GCS_BUCKET` (photos saved to Cloud Run's temporary disk
would be lost on the next deploy).

**One-time bucket setup** (already done for this project): enable the Storage
API, create both buckets with uniform access and public access prevention, and
give the Cloud Run service account (`<project number>-compute@developer.gserviceaccount.com`)
the `roles/storage.objectUser` role on the production bucket.

## Testing

### Automated tests

All tests in `tests/` pass. They run complete workflows with separate
accounts:

| Area | What's checked |
|---|---|
| Sign up and login | Usernames unique regardless of case, no spaces; passwords must match; wrong password rejected; off-site `next` redirects ignored |
| Role gate | Can't skip choosing a role, even after logging out and back in; invalid role rejected; role can't be changed |
| Access control | Every page requires login; seller portal is seller-only; admin portal is admin-only; buyers can't create listings |
| Listings | Create and browse; invalid input rejected; search and filters; sold listings hidden; a seller can't edit another seller's listing |
| Photos | Up to 5 photos stored in order; over 5 or one fake image rejects the upload; a failed upload leaves nothing behind; edit adds and removes photos but can't remove the last; can't remove another listing's photo; deleting a listing deletes its photos; removed listings' photos hidden from buyers; old database photos still show and move once (Cloud Storage is faked in tests) |
| Message and report photos | A message photo is visible to the conversation's buyer and seller and admins, but not to other buyers or sellers; a photo URL must match its conversation; reports take up to 3 photos, viewable only by admins (not the reporter or the reported user); fake images and failed uploads leave no message or report behind |
| Message moderation | Report link only on the other person's messages; can't report a message you can't see or one not sent by the reported user; "content only" and "remove content" hide the message for both people while admins still see it; a removed message's photo is hidden too; direct removal is admin-only and leaves a moderation note; "content only" isn't offered when a report has nothing to remove |
| Messaging | Another user can't read a conversation; sellers can't start one; empty messages rejected |
| Orders | Checkout copies prices and gives a simulated payment reference; a second buyer can't buy a pending item; offers must be below the price; accepting one offer declines the rest; steps rejected out of order or by the wrong person; cancel relists the item; can't cancel after shipping; order pages and history are private; admin removal cancels open orders |
| Reviews | Only after a completed order, once per order; only that buyer can review; admins can remove reviews and removed reviews can't be rewritten |
| Reports and moderation | Report → temporary ban flow; expired ban lets the user back in; permanent ban then unban; can't report yourself or an admin; admins can't moderate admins; warning banner until dismissed; private notes; user search |
| Admin bootstrap | `create-admin` command |
| Settings | Change display name; password change requires the current password |
| AI search | Login and role required; results in Claude's order; made-up, duplicate, removed, or just-sold listings dropped; hourly limit per user; friendly error when Claude is unavailable (Claude is faked in tests) |
| Security fixes | Off-site `next` tricks like `/\evil.com` ignored; lockout after 5 wrong passwords, per username and case-insensitive, also for unknown names; password change logs out other sessions; cookie flags; security headers; app refuses the dev secret key on Cloud Run; confirm popups safe with quotes |

### Manual tests on the live site

We ran these on the deployed Cloud Run site, each team member logged in with a
different account in a separate browser.

| Workflow | Accounts | Result |
|---|---|---|
| Buy now: buyer checks out, seller marks shipped, buyer confirms delivery; the order shows the right status on both sides | Buyer + seller | Passed |
| Admin warns a user; the warning banner appears for that user | Admin + buyer/seller | Passed |
| Admin bans a user, who is logged out and can't log back in; admin lifts the ban and the user can log in again | Admin + buyer/seller | Passed |
| AI search returns relevant listings with a reason for each | Buyer | Passed |
| Listings created before a redeploy are still there afterwards (checked after each redeploy) | Any | Passed |
| After the security deploy, existing sessions are logged out once and logging back in works | All | Passed |
| Five wrong passwords on a test account, then the right one: "Too many failed attempts" | Test account | Passed |
| Delete listing asks "Are you sure?" before deleting | Seller | Passed |
| A buyer opening `/seller/` or `/admin/` gets "You don't have access" | Buyer | Passed |
| Admin changes their password in Settings | Admin | Passed |

## Security review

We used Claude (Claude Code) to review the whole application: login and
sessions, permissions, orders, uploads, templates, AI search, and
configuration. We fixed every finding rated low or above in the
`security-review` pull request, added tests for each one, and redeployed.

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | High (latent) | If `SECRET_KEY` was ever missing, the app silently used a development key that is public in this repository. Anyone could then forge a session cookie and log in as any user, including an admin. | On Cloud Run the app now refuses to start without a real key. |
| 2 | Medium | Open redirect: `/login?next=/\evil.com` passed the "same site" check, but browsers read `/\` as `//`, which sends the user to another site after logging in. Useful for phishing. | `next` values containing `\`, control characters, or starting with `//` are ignored. |
| 3 | Medium | No limit on login attempts, so passwords could be guessed endlessly. | Five wrong passwords for a username within 15 minutes lock it for the rest of the window (`failed_logins` table). Unknown usernames lock the same way, so the lockout doesn't reveal which accounts exist. |
| 4 | Medium | Changing your password didn't log out other sessions, so a stolen session kept working. | The session cookie now carries a token derived from the password hash; a password change invalidates every other session. |
| 5 | Medium | The session cookie had no `Secure` or `SameSite` flag. | `Secure` on Cloud Run (HTTPS), `SameSite=Lax` and `HttpOnly` everywhere. |
| 6 | Low | No clickjacking protection: another site could frame our pages and trick an admin into clicking Ban. | `X-Frame-Options: DENY`, `frame-ancestors 'none'`, `nosniff`, and `Referrer-Policy` on every response. |
| 7 | Low | The confirm-popup macro pasted text straight into JavaScript. The apostrophe in "can't" broke it, so Delete listing ran without asking, and it would have allowed script injection if user text were ever passed in. | The text is encoded with `tojson`. |

Already in place before the review: CSRF tokens on every form; all database
access through SQLAlchemy with no SQL built from strings; Jinja auto-escaping
with no `|safe`; every role and ownership check on the server, with other
users' items returning 404; uploads checked by their bytes, capped at 2 MB, and
served with `nosniff`; secrets in Google Secret Manager and `.env` ignored by
Git; Claude's answers validated against the listings we sent; debug mode off in
production.

Operational follow-up: the production admin's password was changed to a strong
one after deploying.

## Known limitations

- Payment is simulated. There are no real payments, refunds after shipping, or
  shipment tracking.
- Reviews written before orders existed are kept, with no order attached.
- Location filtering matches text, so "San Jose" finds listings in San Jose, but
  there's no distance search.
- Messages don't update live; refresh the page to see new replies.
- Photos are served through the app rather than straight from the bucket, so
  permission checks still apply. Signed URLs would let browsers download
  directly from Cloud Storage, at the cost of extra IAM setup.
- The database copies of photos from before the move are kept as a fallback
  until `flask move-photos-to-gcs --clear-db-copies` is run.
- Photos can't be reordered; to change the cover, remove photos in front of it.
- The login lockout is per username, so someone who knows a username can lock
  that person out for 15 minutes by guessing wrong. We accepted this over
  allowing unlimited guesses. Locking by IP address isn't reliable behind Cloud
  Run's proxy.
- The AI search limit counts searches before running one, so several searches
  sent at the same instant can go slightly over 10 per hour.

## Contributions

We reviewed each other's pull requests on GitHub. On the orders and security
pull requests, line comments led to fix commits before merging.

**Jesse Tang**
- App foundation: sign up, login, choosing buyer or seller.
- Deployment: Cloud Run, Neon development and production databases,
  Flask-Migrate migrations, Secret Manager for the secret key, database URL,
  and Claude API key.
- AI search with Claude, including the hourly limit and its tests.
- Listing photos moved to a private Google Cloud Storage bucket, with galleries
  of up to 5 photos per listing, plus photos on messages and reports.
- README rewrite.
- AI-assisted security review: the seven fixes, their tests, and the redeploy.

**Shreya Cherukupalli**
- Marketplace browsing and filters, messaging, seller portal, admin portal
  (reports, warnings, bans, notes), and settings.
- Checkout, offers, order status flow, order history, and sales page, with
  their tests and documentation.
- Fix after review: friendly message instead of a 409 page for stale order
  actions.
- Review of the security PR, which led to cleaning up old failed-login rows.
