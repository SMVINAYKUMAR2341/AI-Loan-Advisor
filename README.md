# AI Loan Advisor

Use this README for local startup, AWS, Google Cloud and Azure deployment, scaling and recovery. Keep operating instructions here when making future changes.

## Small Render instance with Neon PostgreSQL

Set `LOAN_SMALL_INSTANCE=1` and `WEB_CONCURRENCY=1` on the API service.
Set `DATABASE_URL` privately using the Neon pooled endpoint with TLS and
the application's asyncpg configuration. Keep signing and encryption keys
stable across restarts. Keep private uploads in persistent storage outside
the service filesystem. Compose defaults to its own PostgreSQL container.

This optional profile admits one active prediction and 99 waiting per process
with a 60-second queue timeout. Customer and officer agreement downloads
share two active requests and 98 waiting with a 150-second queue timeout.
The local 30-page renderer serializes PDF generation. Signing and
countersigning retain their original transaction and authorization checks.
Overflow and queue expiry return HTTP 503 with Retry-After. Requests waiting
in memory are lost on restart. These bounds do not guarantee throughput.

For a managed PostgreSQL deployment, configure a private direct connection for `python backend/scripts/migrate.py` and a separate pooled connection for API traffic. Set `DB_USE_PGBOUNCER=true` on pooled connections and `SCHEMA_MANAGED_EXTERNALLY=true` only after migrations succeed. Use TLS. Store JWT and field encryption keys in a secret manager. Preserve all previous field keys needed to read existing records.

Production staff login requires a Base32 authenticator secret named `ADMIN_TOTP_<STAFF_UUID_HEX_UPPERCASE>` for each staff member. Provision secrets privately. Keep role assignments separate for loan review, finance, support, audit and staff management. New KYC files use encrypted storage. For S3 use a private versioned bucket, configure `LOAN_STORAGE_BACKEND=s3`, `LOAN_S3_BUCKET` and `LOAN_S3_KMS_KEY_ID`. Set `LOAN_CLAMDSCAN` to a supported scanner executable to enable upload scanning.

Before accepting live borrower data, verify staff access to individual cases, residency, retention, backup recovery and regulatory obligations with the lender. Measure actual latency and memory on the intended host. Older builds may be unable to read Argon2id credentials and encrypted documents. Roll back using a compatible release and reconcile financial writes before restoring service.

Customers apply, submit documents, invite participants, sign agreements and track payments. Officers review applications, record custody, countersign and manage loan closure. A FastAPI service and PostgreSQL connect both portals.

### Verification and offer changes

A saved prediction is an assessment. The customer submits the completed application before officer review. Pausing a revision removes it from the active review queue. Save and resubmit changes to resume review. An officer working from an older revision must reload before recording a decision.

A manager with `system.configure` and fresh authentication can publish product rules from the admin profile. Automatic approval requires submission, the eligibility decision, verified bank and KYC evidence, applicable participant and asset checks, and the published product limits. With no active rule, cases stay in manual review. A positive probability threshold requires a validated probability. The packaged model's displayed score does not qualify.

The borrower previews the repayment schedule and accepts the offer before required participants sign. A revised offer requires new acceptance and signatures. Keep the database backup and encrypted file storage together. The agreement migration retains prior signed rows in `loan_agreement_versions` and serves active records through `loan_agreements`. Run schema initialization under a migration role on a staging restore before rollout. Check prior signed copies and application references after migration.

### Payment testing

Use an isolated database and synthetic accounts in development or test. Set `PAYMENT_MODE=sandbox` and inject a unique `SANDBOX_PAYMENT_WEBHOOK_SECRET` through the secret store. A pending payout is a reservation. Confirm the result with a signed sandbox callback before treating it as settled. Reconcile ambiguous attempts before retrying. The reminder worker runs scheduled sandbox collections only with `SANDBOX_AUTOPAY_ENABLED=1`.

For optional Razorpay test collections, set `RAZORPAY_TEST_ENABLED=1` and supply `RAZORPAY_TEST_KEY_ID`, `RAZORPAY_TEST_KEY_SECRET` and `RAZORPAY_TEST_WEBHOOK_SECRET` privately. Select `razorpay_test` as the provider on `POST /payments/orders` and use a distinct `Idempotency-Key` for each operation. Point the test webhook to `/payments/webhooks/razorpay_test`. Local simulation and test orders do not transfer real money. Production payout integration requires separate provider onboarding and validation.


[Local setup](#start-locally) | [Application workflow](#application-workflow) | [Architecture](#runtime-architecture) | [Cloud deployment](#cloud-deployment) | [Scaling](#scaling-and-rollback) | [Database](#database-operations) | [Testing](#verification)

## Start locally

Install Python 3 and Docker Engine with Compose v2 or later. On Windows, run from a Docker-enabled terminal or the WSL distribution that runs Docker. From the directory containing this README run

~~~sh
python scripts/local.py
~~~

The launcher creates a private root `.env` once, builds three images, starts PostgreSQL, runs schema initialization and starts the portals. Use `python3` where needed. Open [customer](http://localhost:8080) or [admin](http://localhost:8081). Read the generated officer ID, password and PIN from the root `.env`. Preserve this file with the local volumes. The API is routed through each portal under `/api`. The local database and API have no direct host ports.

~~~sh
docker compose ps
docker compose logs --tail=60 api migrate
curl -f http://localhost:8080/api/readyz
curl -f http://localhost:8081/api/livez
docker compose down
~~~

Stopping Compose preserves the database and uploads. Local development uses sample catalog data. Keep real customer data out of development. The secret file in the project root is separate from `backend/.env` used for native development. For native startup use [setup](scripts/setup.ps1) and [start-dev](scripts/start-dev.ps1) with PostgreSQL, Tesseract, Python and Node installed. Use a separate development database. For a temporary tunnel set DEV_TUNNEL_HOST to its exact hostname and restart the customer Vite server.

## Application workflow

~~~mermaid
flowchart TD
  A[Customer signs in] --> B[Select product, amount and term]
  B --> C[Purpose details and supporting evidence]
  C --> D{Additional participant?}
  D -->|Yes| E[Invitation, identity, income and consent]
  D -->|No| F[Check supporting documents]
  E --> F
  F --> G{Collateral required or offered?}
  G -->|Yes| H[Owner consent and collateral documents]
  G -->|No| I[Add KYC documents, account details and bank proof]
  H --> I
  I --> Q[Customer submits for review]
  Q --> R[Officer verifies KYC, bank proof and applicable collateral]
  R -->|Correction needed| C
  R -->|Verified| J[Final officer approval]
  J --> K[Participants independently sign and approve sharing]
  K --> L[Borrower reviews and signs the 30-page agreement]
  L --> M[Lender countersigns and issues applicable instruments]
  M --> N[Independent instrument review and security registration]
  N --> O[Disbursement and repayment]
  O --> P[Closure, discharge, original return and acknowledgement]
~~~

The workflow skips inapplicable steps. Marriage alone does not add a spouse. Choose the relationship separately from the financial role. The borrower can prefill details or invite the participant to enter their own. Registered participants use their own account and production email confirmation requires SMTP. Guests open a private link and verify their phone by SMS. Declining agreement sharing pauses issuance until resolved.

Set `PARTICIPANT_PUBLIC_URL` to the customer portal HTTPS origin and configure `PARTICIPANT_SMS_URL` and `PARTICIPANT_SMS_TOKEN` on the API server. The HTTPS gateway must accept bearer-authenticated JSON POST requests with `to` (including +91) and `message`. Keep the token in the deployment secret store. Guest links last seven days. Codes last five minutes and sessions last fifteen minutes.

An officer compares the saved bank details with the submitted statement or cancelled cheque. A cheque does not replace a separately required KYC statement. The guarantor's participation signature and the separate guarantee instrument are distinct records.

New v4.3 agreements preserve 21 sections within 30 pages. The signed snapshot includes verified collateral data, shared participant details, masked ID suffixes, signature images and verified originals. The **Attachments** menu in both portals provides the purpose evidence, asset evidence, valuations, available assay or inspection records, signed branch receipts and authorized participant files. A long schedule or large annexure set includes the full text inside the PDF. Uploaded originals keep their contents, including any visible identifiers. Review and redact documents as appropriate **before** sharing. Historical signed copies stay frozen. My Loans tracks later custody and release changes. The assessment is a separate product-specific report.

## Runtime architecture

~~~mermaid
flowchart LR
  C[Customer] --> T[TLS ingress]
  O[Officer] --> T
  T --> W[Customer Nginx and React]
  T --> A[Admin Nginx and React]
  W -->|/api| S[API service]
  A -->|/api| S
  S --> F[FastAPI replicas]
  F --> PG[(PostgreSQL writer)]
  F --> V[(Shared uploads)]
  F --> M[Local or private prediction, OCR and PDF workers]
  F --> E[SMTP and configured integrations]
  J[Release migration job] --> PG
  H[Horizontal pod autoscaling] --> F
  H --> W
  H --> A
~~~

- [Backend](backend/app) owns authentication, authorization, review state, signatures and financial calculations. [Shared frontend](frontend/shared) contains the PDF viewer and underwriting controls.
- [Database design and recovery](#database-operations) describes the actual schema, pool budgets, recovery drills and partitioning constraints. The current architecture uses one writable PostgreSQL endpoint. Uploaded KYC files also require durable shared storage.
- The source repository includes separate offline training and evaluation tools in `machine-learning/`. The deployment ZIP omits those tools. The API image uses local model artifacts. An optional Ollama service needs its own reachable endpoint. Verify any external payment, identity, mail and chatbot integration in staging before going live.


## Cloud deployment

Use one provider directory per target. Never point two clusters at the same writable database without explicit fencing. Each deployment uses one Kubernetes namespace and Helm release `loan`. Test first with synthetic data. Real infrastructure, registry pushes, storage, backups and network egress incur charges.

~~~mermaid
flowchart LR
  P[Provider profile] --> I[Identity and target checks]
  I --> T[Terraform plan and safe apply]
  T --> K[EKS, GKE or AKS]
  T --> D[Private HA PostgreSQL]
  T --> R[Image registry]
  R --> B[Publish three versioned images]
  B --> S[Namespace, runtime secret and RWX claim]
  K --> S
  S --> J[Migration Job]
  D --> J
  J --> H[Helm atomic rollout]
  H --> V[Private portal and autoscaler checks]
  H --> W[Prediction, OCR, PDF and mail workers]
~~~

### Operator setup

Use a private runner with access to the target network, Docker capable of building Linux AMD64 images, Python 3.13 with PyYAML, Terraform 1.11 or newer in the 1.x line, Helm 3, kubectl and the selected cloud CLI. Authenticate with a dedicated identity. Configure an encrypted, locked Terraform backend or an equivalent protected runner state directory before applying. Separate state by provider and environment. The included Terraform roots otherwise use local state. Preserve the state and provider lock files across releases.

Run from the repository root. With Tkinter installed, `python scripts/cloud.py` opens the local launcher. Choose the provider and **Configure** once. After setup, **Deploy** runs the rollout and **Scale API** applies the two replica bounds. Each billable operation asks for confirmation. CLI equivalents below use AWS. Replace `aws` with `gcp` or `azure` for another target.

~~~sh
python -m pip install PyYAML
python scripts/cloud.py aws configure
python scripts/cloud.py aws check
~~~

Configure creates four private files under `infrastructure/cloud/<provider>/` without overwriting existing ones. Check validates the packaged examples, Helm templates and Terraform configuration without applying resources. Terraform initialization may fetch providers.

| File | Operator inputs |
| --- | --- |
| `launch.json` | Actual account, project or subscription ID, dedicated namespace, minimum and maximum API pods, storage size and optional existing registry prefix and RWX class. Empty registry and storage class use Terraform outputs. |
| `terraform.tfvars` | Region, cluster and node bounds, cloud-specific network and identity settings. Review optional services and costs. Example IDs and addresses must be replaced. |
| `runtime.env` | Plain KEY=value with no shell quotes. Set the application database URL, unique JWT secret, Fernet field keys, explicit CORS origins, SMTP and optional worker secrets. Keep it private and inject values from your secret manager. |
| `release.yaml` | Portal and worker counts, CPU targets, resources and optional TLS ingress. Image references are filled by Deploy. Keep ingress off until DNS, TLS certificates and an ingress controller are ready. |

Generate independent high-entropy secrets. A Fernet key can be generated with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` on a private terminal. Preserve prior decryption keys when rotating. Set DEFAULT_ADMIN_ID, DEFAULT_ADMIN_EMAIL, DEFAULT_ADMIN_PASSWORD and DEFAULT_ADMIN_PIN together only for initial officer creation. Remove bootstrap credentials after first use. Restrict Kubernetes Secret access and enable encryption at rest.

### Provider requirements

| Cloud | Identity and network | Registry and shared mounted files | Database |
| --- | --- | --- | --- |
| AWS | AWS CLI v2, operator role and security group in the target VPC, private subnets in at least two zones, DNS, NAT or required service endpoints, private EKS access | ECR and EFS CSI with dynamic access points via `loan-efs` | Multi-AZ RDS PostgreSQL, database `loan` |
| GCP | Google Cloud CLI, Application Default Credentials, GKE auth plugin, project APIs, authorized operator egress CIDR, non-overlapping regional networks | Artifact Registry and Filestore CSI, minimum 1 TiB standard claim | Regional private Cloud SQL PostgreSQL, database `loan_advisor` |
| Azure | Azure CLI, kubelogin, subscription access, private AKS connectivity, AKS Cluster User and appropriate Kubernetes RBAC rights | ACR with kubelet pull grant and Azure Files `azurefile-csi` | Zone-redundant Flexible Server PostgreSQL, database `loan` |

- **AWS** — Use the same operator role for Terraform and the CLI. Enable `enable_registry`, `enable_storage` and optionally `enable_database`. Allow the control plane and node roles, Pod Identity, EFS mount targets, ECR access and the cluster autoscaler. The operator needs permission to install the metrics add-on and Helm resources. Retrieve the RDS admin secret through the approved Secrets Manager role using the `database_admin_secret_arn` output. Never put the master account in the application.
- **GCP** — Enable Compute, Kubernetes Engine, IAM, Cloud NAT dependencies, Service Networking, Cloud SQL Admin, Artifact Registry and Filestore APIs. Review the example's enabled services before applying. Supply the actual project ID and operator address. The launcher validates and applies the VPC-specific StorageClass before creating the claim. An optional object bucket does not replace the RWX filesystem.
- **Azure** — Set a globally unique `registry_name`, enable storage, and provide the database object when needed. For password bootstrap, set `database.admin_login` and inject `TF_VAR_database_admin_password` securely. Increment `password_version` on rotation. Entra group administration can be configured separately. The application requires a compatible database login. Reserve a non-overlapping delegated subnet, permit private DNS links and VNet peering, and grant the publisher AcrPush. Verify zone and SKU availability.

### First release and upgrades

For an existing application database use a URL with URL-encoded credentials, for example `postgresql+asyncpg://APP_USER:ENCODED_PASSWORD@PRIVATE_HOST:5432/DB_NAME?ssl=require`. Set verified TLS and trust roots as supported by your provider. When using Terraform's database host, put `database.internal.invalid` in place of PRIVATE_HOST. Deploy substitutes the private output. Configure backups and test database connectivity from the application network.

New managed databases require an initial database administrator step. Use **Provision** once to create infrastructure, then create a dedicated login with the required schema ownership and migration privileges in the application database. Grant registry publishing and Kubernetes permissions to the operator. Complete runtime settings before Deploy. Skip separate provisioning when all prerequisites already exist. Plan requires completed local configuration. A deployment produces a fresh plan and rejects destructive changes. Review changes again if anything changed since preview.

~~~sh
python scripts/cloud.py aws plan
python scripts/cloud.py aws provision
# Complete first-time database and access setup before the next command.
python scripts/cloud.py aws deploy
python scripts/cloud.py aws verify
~~~

Deploy checks identity, provisions infrastructure, builds and pushes three uniquely tagged images, loads an isolated kubeconfig, applies the namespace, private runtime settings and storage claim, runs the migration hook and waits for Helm. Verification uses private port forwards to test both portals, readiness and anonymous denial. The deployment runner needs pod port-forward permissions. Deploy operates on one cloud per invocation. Private access, domain purchase, DNS, certificates, mail onboarding and organization-specific permissions remain operator tasks.

## Scaling and rollback

~~~sh
python scripts/cloud.py aws scale --min-api 4 --max-api 20
python scripts/cloud.py aws verify
python scripts/size.py --peak-rps 1000 --rps-per-api 100 --node-cpu 4 --node-gib 12
# Example only. Choose an earlier successful revision from helm history loan -n loan-advisor.
python scripts/cloud.py aws rollback --revision 2
~~~

Scale changes only the existing API HPA with a resource-version guard and waits for capacity. Save the desired bounds in launch.json for subsequent deployments. Set `min_nodes` and `max_nodes` in terraform.tfvars, review the plan and run provision to change the machine pool. GKE uses total regional counts. EKS uses Cluster Autoscaler and AKS uses managed autoscaling. HPA depends on working CPU metrics. Budget for migrations, rolling updates, system pods, zone loss and maximum database connections. Test actual requests per second per pod before choosing limits.

In release.yaml, configure worker minima and maxima as follows. A maximum of zero leaves a fixed worker count. Nonzero maxima must exceed or equal the configured minima. Enable independent, random printable ASCII tokens of at least 32 characters for COMPUTE_SERVICE_TOKEN and PDF_WORKER_TOKEN. Configure SMTP for reminder workers. A singleton disruption budget can block voluntary drain.

~~~yaml
minWeb: 2
maxWeb: 4
targetCPU: 65
privateWorkers: {prediction: 2, ocr: 2, pdf: 2}
privateWorkerMax: {prediction: 6, ocr: 4, pdf: 4}
reminderWorkers: 1
~~~

Helm atomic upgrade protects chart-managed resources on failure. Explicit rollback verifies the namespace, deployed revision, rollout and capacity. Neither mechanism restores Terraform, the database, previously applied Secrets, files or registry images. Back up and verify all state before incompatible changes. Retained storage and managed services can continue billing after an application uninstall.

### Capacity planning

For 10 billion registered accounts, 5% active daily and 20 requests per active account yield about 115,741 requests/s on average. A 10x peak and 40% reserve imply about 1.62 million requests/s. These are planning assumptions. Each cell would own its database, storage, workers and failure boundary. Start with one measured regional cell, then rehearse relocation, failure, replication lag and restore before adding cells. A thousand cells of ten million accounts each is an illustrative partitioning scheme. Real traffic, payload sizes, quotas, costs and legal placement constraints determine production sizing.

## Verification

Run these provider checks from the repository root before provisioning. Private configuration is excluded from the release ZIP.

~~~sh
python scripts/cloud.py aws check
python scripts/cloud.py gcp check
python scripts/cloud.py azure check
~~~

## Release checklist

Use `python scripts/package_release.py` to create a deployment ZIP outside the repository. Supply a different output path to keep earlier releases.

Only the allowlisted source, fonts, trained model files, migrations and runtime dependencies belong in the images. Never publish the repository history without a privacy review. Older revisions contain paths for identity documents. Exclude `.git`, uploads, local databases, generated PDF files, exports and developer credentials from release bundles.

Before upgrading, check the runtime keys on a restored database, validate the Terraform plan and image digests, and verify that both portals return the same signed document for a synthetic loan. Use the signed artifact checksum to compare downloads. The signed receipt and branch records must be reviewed before issuance. Keep the original signing keys and uploaded files available across rollbacks.

## Operations

- `/livez` checks the process. `/readyz` returns 503 when PostgreSQL is unavailable. A readiness failure takes an API replica out of normal service. Inspect logs, pool pressure, disk space, mount access and dependent services before retrying.
- Unexpected faults produce a safe message and an HTTP error status. Check transaction status before resubmitting a financial action. Avoid automatic retries of ambiguous writes.
- Monitor request errors, latency, OCR and prediction waits, database locks, replication lag, failed mail, storage growth, memory pressure and pending pods. Configure alerts and test rollback in staging.
- Keep customer PDFs, environment files, state and database exports outside source control.

## Assessment report

Open My Loans, select an application and choose Preview report or Download Report. Officers can use the same controls on the loan detail page. The shorter budget estimate and the agreement remain separate.

### Run locally
The backend pins a checksum-verified [Pillow security fix](https://github.com/python-pillow/Pillow/commit/f1d7ae17507a9131ee5f7599dd045a6ef4d40e08) from upstream source. The Dockerfile installs the build dependencies. For native installation, install a C compiler, Python development headers and JPEG and zlib development libraries first. On Windows use Visual Studio C++ Build Tools and follow [Pillow's build instructions](https://pillow.readthedocs.io/en/stable/installation/building-from-source.html).

Use the existing configured development database, secrets and ML artifacts. From the inner project directory, in separate PowerShell terminals run

    python -m pip install -r backend/requirements.txt
    python -m uvicorn app.main:app --app-dir backend --port 8000

    Set-Location frontend/customer
    npm.cmd ci
    npm.cmd run dev

    Set-Location frontend/admin
    npm.cmd ci
    npm.cmd run dev

### Data and access

The projection uses the payout engine's fixed-rate EMI and monthly rounding with a final balance adjustment. It is a schedule projection, not a payment ledger. Higher radar values mean stronger health. Income level is a proxy for stability, credit is the stored estimated band midpoint, and overall uses model approval probability. Missing values remain unavailable. No new legal terms are inferred from a sample.

Authenticated GET /loan-application/{id}/report and /admin/applications/{id}/download-report accept ?preview=true for inline responses. Each request authorizes before lookup. The private in-process cache holds at most 16 entries for up to 180 seconds and keys on actor, audience and report inputs. The existing QR share route uses a separate redacted projection. Treat the expiring share link as confidential.

## Worker deployment and data flow

Start with one writer and local processing. Add capacity to the slowest measured operation. Each cell owns one writer, private document storage, its workers and its assigned customers. The placement directory and ingress must agree before enabling multiple cells.

```mermaid
flowchart LR
  Customer --> Ingress
  Officer --> Ingress
  Ingress --> API
  Directory[Read-only placement snapshot] --> API
  API --> Writer[(Cell writer)]
  API --> Replica[(Public catalog reader)]
  API --> Objects[Private versioned documents]
  API --> Prediction
  API --> OCR
  API --> PDF
  Writer --> Reminders --> SMTP
  Writer --> Analytics[(Reporting database)]
```

### Database rollout

1. Back up the writer. Run the migration job on each cell with the release image. It initializes the application schema, branch mail outbox and repayment receipts. Use the same Idempotency-Key when retrying one repayment. A changed installment or conflicting reference must be rejected. Payments remain a local settlement simulation.
2. Configure writer failover and reader pools. Only the public catalog opts into the lag-tolerant reader. Use an external database controller for promotion and fencing. Failover reconnects clients after promotion.
3. Follow customer placement. Mount the directory privately and read-only. Test signup reservations, activation, login, wrong-cell rejection and officer access in each cell. Snapshot publication and ingress routing are operator responsibilities. Never enable partial placement configuration.
4. Use reporting and recovery operations from an operations host with PostgreSQL client tools and psycopg2. Schedule analytics refresh and restore drills away from peak hours. Keep archives encrypted outside the primary failure domain.
5. For cross-shard transfer events, apply database/migrations/financial_audit_events.sql once per shard with a separate owner. Grant the app only the documented rights. Run database/scripts/reconcile_financial_events.py --help to compare exports. This ledger requires an explicit producer for both sides of each transfer. Ordinary EMI settlement writes a local receipt and application audit event.

### Optional services

Use different randomly generated secrets of at least 32 ASCII characters for COMPUTE_SERVICE_TOKEN and PDF_WORKER_TOKEN. Store credentials outside the release. Start workers before pointing live traffic at them. Only the API should reach these services. Enforce private networking and authenticated TLS across hosts.

| Local service | API setting | Compose value |
| --- | --- | --- |
| Prediction | PREDICTION_SERVICE_URL | http://prediction:8091 |
| OCR | OCR_SERVICE_URL | http://ocr:8091 |
| PDF | PDF_WORKER_URL | http://pdf-worker:8092 |

From the repository root with the runtime settings supplied, run

```sh
docker compose --profile compute --profile pdf up -d --build --wait
docker compose --profile compute --profile pdf up -d --scale prediction=2 --scale ocr=2 --scale pdf-worker=2
```

For Kubernetes configure privateWorkers.prediction, privateWorkers.ocr and privateWorkers.pdf in the release values. Start at one each in staging. Measure busy responses, p95 latency, CPU and memory before adding replicas. These worker calls are synchronous HTTP with bounded concurrency. Follow the compute and PDF guides for limits and failure behavior. To revert, remove the API URLs before draining the services.

For branch reminders, configure PARTICIPANT_SMTP_HOST, PARTICIPANT_SMTP_FROM, PARTICIPANT_SMTP_USER and PARTICIPANT_SMTP_PASSWORD. Start the mail profile or set reminderWorkers in Helm. Schedule the following daily from the API image, once per cell.

```sh
python -m app.services.custody_reminders --apply --send-email
```

This records a reminder and queues email in one transaction. Workers use row locks and skip jobs claimed by other workers. Check branch_mail_outbox grouped by state and alert on failed rows or increasing pending age. Delivery is at least once. SMTP acceptance followed by a database interruption may result in a duplicate. Signing codes remain synchronous.

### Private storage

Local storage remains the default. For S3 supply LOAN_STORAGE_BACKEND=s3, LOAN_S3_BUCKET, a region and workload identity credentials. Use LOAN_S3_ENDPOINT_URL only for a compatible HTTPS endpoint. Enable versioning, deny public access and grant least privilege. Inventory and migrate existing files before switching traffic. From backend use the following commands with actual logical paths and version identifiers.

```sh
python -m app.utils.storage migrate uploads/path/to/document.pdf
python -m app.utils.storage restore uploads/path/to/document.pdf VERSION_ID
```

Verify recovered content and authorization in both portals. Preserve the previous storage until reconciliation is complete. Keep the shared volume for any local artifacts.

### Acceptance checks

Use an isolated database and synthetic records to check both portals, loan decisions, restricted document access, agreement signatures and payment reconciliation before rollout.
Before regional expansion, exercise writer loss, replication lag, queue retries, object restore, agreement signing, duplicate settlement and recovery against the actual managed services. Record latency percentiles, throughput, error rates, recovery time and data loss. Do not derive production capacity from local checks.

### Container checks after a rollout

Both web images run frontend/nginx-start.sh as the unprivileged web user. Docker's embedded DNS refreshes the API upstream every five seconds. Kubernetes resolves the stable api Service at process startup. Keep /tmp writable. Wait for the API readiness endpoint after a replacement. A single API replica can still cause a brief outage during restart.

After startup, verify the portal health URLs and confirm private workers require authorization. The PDF container needs the rendering token and packaged fonts. It does not require database settings. The payout service and report generator both import the same Decimal arithmetic from backend/app/services/emi_schedule.py.

## Database operations

Keep the existing DATABASE_URL or Cloud SQL socket configuration for single-host use.
For automatic writer selection, use SQLAlchemy repeated host parameters with an explicit port per host and an empty authority host. Synthetic examples follow.

    DATABASE_URL=postgresql+asyncpg://writer@/loans?host=a.invalid:5432&host=b.invalid:5432&ssl=require
    READ_DATABASE_URL=postgresql+asyncpg://reader@/loans?host=b.invalid:5432&host=a.invalid:5432&ssl=require

Use trusted endpoints and inject credentials securely. PostgreSQL promotion and fencing are external.
New multi-host writer connections require read-write status. Each multi-host writer checkout
adds a query to reject demoted connections and trigger pool reconnection. In-flight work
can fail during promotion. No transaction is replayed. Reconcile uncertain payment outcomes
before retrying.

Keep get_db and AsyncSessionLocal for writes and consistent reads. Use get_read_db
or AsyncReadSessionLocal for lag-tolerant reads. An empty READ_DATABASE_URL reuses
the writer pool and its permissions. A configured reader requires a physical standby
on connect and defaults transactions to read-only. Use a SELECT-only role because
session defaults can be changed and pooled connections can survive promotion.
If no standby is available, new reader connections fail without writer fallback.
Confirm proxy support for startup parameters and role checks before using a proxy.

Each pool uses DB_POOL_SIZE + DB_MAX_OVERFLOW connections at peak per worker
(default 5 + 2). Two pools double that budget. DB_POOL_TIMEOUT bounds waiting for
a pool slot, DB_CONNECT_TIMEOUT covers driver connection attempts, DB_COMMAND_TIMEOUT
bounds commands and DB_POOL_RECYCLE limits connection age at checkout. DB_USE_PGBOUNCER
disables both statement caches. Dispose read_engine separately at shutdown if distinct.

## Customer placement

Single database deployments require no changes. Leave all CUSTOMER_CELL_*, CUSTOMER_SHARD_* and CUSTOMER_ROUTING_* variables absent. Login, signup and bearer authentication then use the existing database and credentials flow. Admin authentication is unchanged.

### Enable one shard per cell

Set exactly CUSTOMER_CELL_ID, CUSTOMER_SHARD_ID and CUSTOMER_ROUTING_DB in those namespaces. IDs are case-sensitive ASCII letters, digits, hyphens or underscores (1-64 characters). DATABASE_URL must explicitly point to that cell's writer. Verify the mapping during deployment and restrict database grants to that shard. The application checks the configured IDs and session binding and cannot independently verify the physical database identity. No additional pools or shard URLs are used.

Mount an operator-controlled local SQLite snapshot at the absolute CUSTOMER_ROUTING_DB path. Only the trusted placement service should publish it. Protect the personal data in this file.

```sql
CREATE TABLE customer_routes (
  customer_id TEXT PRIMARY KEY NOT NULL,
  mobile_number TEXT UNIQUE NOT NULL,
  email TEXT UNIQUE,
  home_cell TEXT NOT NULL,
  shard_id TEXT NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('reserved','active','disabled'))
);
```

Use the canonical lowercase users.id UUID for customer_id, never the display code. Match mobile numbers exactly as stored. Before signup, globally reserve a fresh UUID, mobile number and validated email (NULL if omitted). Signup requires a local reserved row with matching email and inserts that UUID. After verifying the committed registration, the external placement service must publish active state before login. Reconcile failed reservations before reuse. Without provisioning, routed signup is unavailable.

Login resolves an active mobile and constrains the user query to its UUID. Bearer authentication resolves the signed UUID. Missing, duplicate, disabled or remote placements, unavailable directories and partial settings (including empty values or old shard URL keys) return 503 before customer SQL. A missing local login row returns 401. Never use client routing claims.

### Rollout and rollback

Stage ingress, reservations and login against isolated cells before enabling traffic. Keep related rows together and scope jobs, replicas and independent sessions to the same cell.

Fence writes, drain requests and reconcile data before moving customers. Publish complete closed snapshots atomically without WAL sidecars across all replicas, verify placement and then reopen traffic. Snapshots cannot detect stale replicas. Enforce required settings in routed deployment templates because removing every routing key enables single database mode. Only remove them after restoring and verifying a unified database.

## Reporting and recovery

Run from the repository root with Python, psycopg2 and compatible PostgreSQL client tools on PATH. Use private libpq service definitions (PGSERVICEFILE) and a protected password file. Each service should specify host, port, user and dbname. Use verified TLS for remote connections. No application configuration is loaded.

### Reporting

    python scripts/loan_pg_ops.py refresh loan_reader loan_reports

Use SELECT access to public.loan_applications on the source and a separate, differently named analytics database with schema creation and table write rights. Give dashboard roles only USAGE on reporting and SELECT on reporting.daily_applications. Keep the writer dedicated to this job.

Each invocation replaces the snapshot transactionally, including removal of stale groups. A competing refresh fails immediately. Readers retain the previous snapshot on failure. This scans the source table once and transfers only aggregates. Schedule according to load, preferably against a replica. Replica lag affects freshness.

    SELECT application_day, lifecycle_status, applications, priced_applications,
           requested_amount, refreshed_at
    FROM reporting.daily_applications
    ORDER BY application_day DESC, lifecycle_status;

Dates are UTC submission cohorts grouped by current stage. Stage changes revise past cohorts. Amounts use source units and exclude nulls. All-null groups have null totals. Missing dates or stages fail publication. An empty source clears the report. Track exit status externally for empty snapshots. Restrict small cohorts to authorized readers.

### Logical backup and restore verification

    python scripts/loan_pg_ops.py backup loan_backup secure/loan-001
    python scripts/loan_pg_ops.py verify isolated_dr secure/loan-001

Use a full database dump role and a fresh folder under an existing encrypted, access-controlled parent. Archive contents are sensitive. Retain only successful runs with both database.dump and SHA256. Keep immutable off-site copies and protect the checksum separately against tampering. Use trusted archives only because restores execute SQL.

Point isolated_dr at a maintenance database on an isolated disposable server with CREATEDB and required extensions and roles. Verification checks SHA-256, restores into a random dr_check_ database in one transaction, reads application fields and validates required metadata, then drops that database even on SQL failure. Investigate any nonzero exit. After interruption inspect the drill cluster for leftover databases before retrying. The smoke test accepts empty tables and does not prove business completeness.

For actual recovery provision a clean server, restore separately managed globals and extensions, verify the archive, then restore into a new empty database using pg_restore --single-transaction --dbname=NEW_DB with the appropriate recovery credentials. Unlike the drill, retain ownership and ACLs. Reconcile counts and balances with independent records, check permissions and application reads, then authorize cutover separately. Rebuild reporting via refresh. Logical dumps exclude cluster configuration and WAL. Recovery is limited to the snapshot time. Record elapsed drill time and snapshot age against recovery objectives.

## Compute service

From backend run `python -m uvicorn compute_worker:app --port 8091` with process environment variables supplied by the host. Set COMPUTE_SERVICE_TOKEN to the same high-entropy ASCII secret on the API and workers. The worker requires it at startup. Keep the service private, use TLS across hosts and exclude headers and bodies from logs. It receives financial features or document bytes. No database, storage or user credentials are needed.

Set COMPUTE_ROLE to prediction or ocr for independently replicated pools, or both (default). Set PREDICTION_SERVICE_URL and OCR_SERVICE_URL on the API to the corresponding base URLs without /v1. Either unset URL keeps that path local. Both can use http://127.0.0.1:8091 for loopback testing. These switches read the process environment directly. The existing prediction_main app uses a different protocol.

GET /health reports process liveness and role without authentication. POST requests require Content-Length and Authorization: Bearer <COMPUTE_SERVICE_TOKEN>. Use JSON.

- /v1/predict accepts features and manual_review (defaults true). The API sends the production review policy. Returns the advisor response plus model_version and ml_probability. Requires the packaged model artifacts.
- /v1/ocr accepts base64 content, mime_type and document_type. Returns the existing masked OCR result. MAX_UPLOAD_BYTES defaults to 5 MiB decoded. Supply TESSERACT_CMD if needed, OCR_LANG, OCR_MAX_PDF_PAGES and OCR_TIMEOUT_SECONDS as for local OCR.

Per process, each pool supports PREDICTION_ or OCR_ followed by MAX_CONCURRENCY (2), MAX_WAITING (4), QUEUE_TIMEOUT_SECONDS (2) and EXECUTION_TIMEOUT_SECONDS (15 prediction, 110 OCR). Size API timeouts for queue and execution time. The API retains its prediction gate and uses OCR_SERVICE_TIMEOUT_SECONDS (120) for OCR network operations. Overload returns 503. Remote failures yield prediction unavailability or an UNAVAILABLE OCR record for later reprocessing. No automatic local retry.

## PDF service

Run from the inner repository root with the backend runtime and fonts available.

    python -m uvicorn app.pdf_worker:app --app-dir backend --host 0.0.0.0 --port 8092 --workers 2 --no-access-log

Inject the same high-entropy ASCII PDF_WORKER_TOKEN (at least 32 characters) into the API and renderer through the deployment secret manager. Set PDF_WORKER_URL only on the API to the internal origin, for example http://pdf-worker:8092 on an isolated private network. Use TLS across hosts. Never publish this port or log request bodies or authorization headers. The renderer needs no database credentials. Leaving the URL unset retains local rendering.

GET /health checks token configuration. POST /v1/report, /v1/estimate and /v1/agreement accept bearer-authenticated JSON from backend/app/services/pdf_client.py and return application/pdf. Keep API and worker versions matched. The API owns authorization, share redaction, report caching, evidence verification, signing transactions, hashing and storage. The worker receives sensitive projected fields and base64 attachments in memory.

Each process accepts one render at a time. Scale processes or replicas behind an internal load balancer. A busy process returns 503 even if another process is idle. Requests including base64 overhead and client PDF responses are limited to 64 MiB each. Client connect and read inactivity timeouts are 3 and 60 seconds. Configured workers fail closed without local retries. Stored artifacts bypass rendering. Legacy v4.0/v4.1 countersigning calls the synchronous agreement_pdf helper from instruments.py. The API runs this legacy call in a thread pool.

## Previous portal screens and workflow diagrams

The visual references from the earlier project version are retained below. They document the customer portal, admin portal, KYC review, agreements, repayments and support workflows. The images are reference material only. The live UI is served by the React applications in `frontend/customer` and `frontend/admin`.

### Customer portal

![Customer dashboard](docs/screenshots/dashboard.png)

![Loan application](docs/screenshots/apply-loan.png)

![Loan form](docs/screenshots/loan-form.png)

![My loans](docs/screenshots/my-loans.png)

![Loan analysis](docs/screenshots/loan-analysis.png)

![Profile settings](docs/screenshots/profile-settings.png)

### Admin portal

![Admin login](docs/screenshots/admin-login.jpg)

![Admin dashboard](docs/screenshots/admin-dashboard.jpg)

![Admin applications](docs/screenshots/admin-loan-applications.jpg)

![Admin loan details](docs/screenshots/admin-loan-details.png)

![Admin disbursement](docs/screenshots/admin-loan-disbursement.jpg)

### Workflow diagrams

![Complete system workflow](docs/workflow-diagrams/complete_system_workflow.png)

![Customer and admin workflow](docs/workflow-diagrams/combined_customer_admin_workflow.png)

![Customer loan workflow](docs/workflow-diagrams/customer_loan_workflow.png)

![KYC verification workflow](docs/workflow-diagrams/kyc_verification.png)

![KYC, bank and agreement workflow](docs/workflow-diagrams/kyc_bank_agreement_workflow.png)

![Admin disbursement workflow](docs/workflow-diagrams/admin_loan_disbursement_workflow.png)

![Repayment workflow](docs/workflow-diagrams/repayment.png)

![Monitoring workflow](docs/workflow-diagrams/monitoring.png)

![Ticket workflow](docs/workflow-diagrams/ticket_system.png)

The earlier operational material is consolidated into this README. It covers local startup, customer and admin workflows, document and collateral handling, agreement signing, report generation, database operations, private compute workers, cloud deployment, scaling, rollback and production limitations.
