# TeachCL deployment

TeachCL is a Streamlit lesson-plan co-design assistant. PostgreSQL stores study
metadata, chat messages and analysis. Completed sessions also offer a browser
download containing XLSX, JSON and TXT exports. The percentage chart and its
category counts and percentages are included in the exported data.

## Before deployment

Ask the LMU database administrator for the host, port, database name, runtime
username and password, TLS mode and CA certificate requirements. Confirm the
server can reach the database and that its address is allowed by the firewall.
Use a dedicated runtime role. Keep credentials and participant rosters outside
the repository.

As the database owner, back up an existing database and apply the schema once
using an owner connection string.

```bash
psql "$OWNER_DATABASE_URL" -v ON_ERROR_STOP=1 -f schema.sql
```

Grant the runtime role access to the existing tables. Replace the role name
with the one provisioned by the administrator.

```sql
GRANT USAGE ON SCHEMA public TO teachcl_runtime;
GRANT SELECT, INSERT, UPDATE, DELETE ON teachcl_sessions, teachcl_messages TO teachcl_runtime;
```

The application does not create tables at runtime. The schema also adds the
attempt fields to the tables created by v1.0.0. Review existing data and any
migration errors with the database administrator before starting the new app.

## Run with Docker

```bash
git clone https://github.com/Joe-Zhou-0713/TeachCL-v2.git
cd TeachCL-v2
cp .env.example .env
```

Set `DATABASE_URL`, `POSTGRES_SSLMODE`, `OPENAI_API_KEY` and
`TEACHCL_SOSCI_HMAC_SECRET` in the protected environment file. Use a random
signing secret of at least 32 bytes. Keep `TEACHCL_REQUIRE_SOSCI=true` in
production. TLS defaults to `require`. Use the administrator's recommended
verification mode and certificate settings where available. URL-encode
special characters in the database username and password.

```bash
chmod 600 .env
docker compose up -d --build
docker compose ps
```

The application binds to localhost on port 8501 by default. The host's HTTPS
reverse proxy must support Streamlit WebSockets. The application stores study
data in PostgreSQL and does not need a data volume.

An environment file outside the checkout can be used as well.

```bash
TEACHCL_ENV_FILE=/etc/teachcl/teachcl.env docker compose --env-file /etc/teachcl/teachcl.env up -d --build
```

For PostgreSQL on an existing Docker network, set `TEACHCL_DB_NETWORK` to
that network's name and use the optional override. Keep the default network
for outbound OpenAI access.

```bash
docker compose -f docker-compose.yml -f docker-compose.network.yml up -d --build
```

## SoSci links and attempts

SoSci supplies `participant_code`, `arm_code`, `study_phase`,
`session_run_id` and `scenario_id`. The app checks their consistency and
verifies a `signature` using HMAC-SHA256. The signed payload is the five
exact decoded values in that order, joined by a single newline, encoded in
UTF-8 without a trailing newline. The signature is lowercase hexadecimal.

The included offline tool can sign a private roster of these values. The
input CSV needs the five column names above. Set the same
`TEACHCL_SOSCI_HMAC_SECRET` securely in the tool's environment and run

```bash
python tools/sign_sosci_links.py --input private-roster.csv --output private-signed.csv --base-url https://teachcl.example.edu/
```

The survey administrator must securely map each generated URL to the correct
participant, group, phase and scenario in SoSci before launch. Confirm how
these values are assigned in the live survey. If they cannot be precomputed,
arrange a trusted server-side signing integration with the SoSci administrator.
Never expose the secret in browser code or offer a public signing endpoint.
Signed links are bearer links and should be treated as sensitive. Configure
proxy access logs to omit query strings.

Each new browser session gets the next attempt number for its participant,
arm and phase, such as `P_12345_C2_S1_RUN1` then `P_12345_C2_S1_RUN2`.
The original SoSci run ID remains in the database for linkage. Saved messages
and completed attempts cannot be overwritten by a later attempt. A refresh
or new browser session creates a new attempt.

The reverse proxy must allow framing by the actual SoSci origin
`https://survey.ifkw.lmu.de` through its Content Security Policy
`frame-ancestors` directive. Confirm the final survey origin with the team.

## Streamlit Community Cloud

Select `visualization_feedback_scripts_py/app.py` as the entry point. Configure
the same environment values in Streamlit Secrets, including
`OPENAI_API_KEY`, `TEACHCL_SOSCI_HMAC_SECRET` and `DATABASE_URL`.
Set `POSTGRES_SSLMODE` as required. Existing unsigned SoSci links will need
to be replaced with signed links before enabling this version in production.
For private standalone development only, set `TEACHCL_REQUIRE_SOSCI=false`.
Standalone sessions do not write to PostgreSQL.

## Verification

```bash
python -m unittest discover -s tests -v
```

For the PostgreSQL integration test, set `TEST_DATABASE_URL` to an isolated
test database with the schema already applied. The test creates synthetic
sessions. Do not use a production database. After deployment, test a signed
SoSci link, a second attempt, the reflection and chart export, and confirm
that logs contain no keys or conversation text. Test the real OpenAI key and
LMU database connection in the deployment environment.
