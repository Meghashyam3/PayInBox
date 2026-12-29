# PayInBox

PayInBox is a self-hosted Java service that receives Razorpay webhooks, tracks payments, refunds and orders in PostgreSQL, and forwards signed state changes to your application.

If a capture arrives before its authorization, PayInBox keeps the payment captured. It records the late authorization as an ignored transition and sends no extra notification.

**Java 21 · Spring Boot · PostgreSQL 16 · JDBC · Flyway · Maven · Docker**

## Try a payment locally

Use JDK 21 or newer, Maven 3.9 and Docker with Compose v2. From the repository root run the following command. It uses synthetic data and generates temporary secrets. You can leave your existing `.env` untouched.

```sh
java examples/merchant-demo/Quickstart.java
```

The [simulator](examples/merchant-demo/Quickstart.java) submits the same signed `order.paid` webhook twice. Expect `accepted` followed by `duplicate`. PayInBox forwards two distinct changes, `payment.captured` and `order.paid`. The [Java merchant](examples/merchant-demo/src/main/java/io/payinbox/example/Merchant.java) verifies both signatures and records one change to the order.

Open [the order list](http://127.0.0.1:19080/orders) to see the result. Your order ID will vary.

```json
{"orders":[{"id":"order_…","status":"paid","updates":1}],"unique_events":2}
```

The demo binds PayInBox to loopback port 18080 and the merchant to 19080. Free those ports before starting. If startup fails, check that Docker is running, then use the cleanup command below and retry.

```sh
java examples/merchant-demo/Quickstart.java down
```

The demo uses its own Compose project with a temporary database. Restarting the quickstart resets that demo. The merchant keeps orders and deduplication IDs in memory. A real merchant should persist the ID and business change in one transaction.

## Known limitations

- Delivery is at least once. Check the signature on the exact body, reject timestamps outside a five-minute window, and deduplicate by the signed envelope ID before applying effects.
- The example accepts individual refund events without inferring that a whole order was refunded. A `payment.refunded` event with an order ID advances that order to refunded. The demo assumes one payment per order.
- Reconciliation cannot discover an entity if every webhook was lost. It excludes captured payments and orders.
- Admin pagination cursors are unsigned. Restrict admin and metrics access. Automatic retention and rate limiting are outside this version.

## How an event moves through PayInBox

1. The [webhook endpoint](src/main/java/io/payinbox/Api.java) verifies the HMAC-SHA256 signature over the raw bytes. It acknowledges the event after PostgreSQL commits it. A unique constraint prevents concurrent copies from creating duplicate inbox rows.
2. The [processor](src/main/java/io/payinbox/Processor.java) locks the entity and asks the [state machine](src/main/java/io/payinbox/Machine.java) whether to apply the change. It writes the decision, state update and any outgoing delivery in one transaction.
3. The [forwarder](src/main/java/io/payinbox/Forwarder.java) signs each delivery and retries transient failures with exponential backoff and jitter. A lease lets another worker recover abandoned deliveries.
4. The optional [reconciler](src/main/java/io/payinbox/Reconciler.java) checks stale payments and refunds against Razorpay. A repair goes through the same state machine as a webhook.

## Connect your own merchant

Install JDK 21, Maven 3.9 and Docker with Compose v2.

```sh
git clone https://github.com/Meghashyam3/PayInBox.git
cd PayInBox
cp .env.example .env
```

Edit `.env` before starting. Keep the database URL and username from the example when using the included Compose stack.

| Setting | What to supply |
| --- | --- |
| `POSTGRES_PASSWORD` | A unique password for the new database |
| `PAYINBOX_RAZORPAY_WEBHOOK_SECRETS` | Your Razorpay webhook signing secret, at least 16 characters. During rotation, separate current and previous secrets with a comma. |
| `PAYINBOX_ADMIN_API_KEY` | A random bearer token of at least 32 characters without whitespace |
| `PAYINBOX_FORWARD_URL` | A public HTTPS endpoint you control that accepts signed notifications |
| `PAYINBOX_FORWARD_SECRET` | A separate random secret of at least 32 characters shared with your receiver |
| `PAYINBOX_METRICS_TOKEN` | Optional bearer token for metrics. Set one before exposing this endpoint. |

Keep `.env` private. The example disables reconciliation so you can start without Razorpay API credentials.

```sh
mvn package
docker compose up --build -d --wait
curl http://127.0.0.1:8000/ready
```

A ready instance returns `{"status":"ready","database":"ok","migrations":"at_head"}`. Compose runs the migration before starting the API and workers. Run `docker compose down` to stop the stack and retain its database volume.

The default port is bound to loopback. To receive Razorpay traffic, route your public HTTPS webhook URL to `POST /webhooks/razorpay` and preserve the original request body, `X-Razorpay-Signature` and `X-Razorpay-Event-Id`. Restrict access to the admin and metrics routes.

## Receive signed deliveries

Verify `X-PayInbox-Signature` with your forwarding secret. Compute the hexadecimal HMAC-SHA256 over the ASCII value of `X-PayInbox-Timestamp`, a literal period and the exact request body bytes. Compare in constant time and check timestamp freshness.

Delivery is **at least once**. Deduplicate by `X-PayInbox-Event-Id` before applying business effects. The ID stays the same across retries. Return a 2xx response after accepting the event.

## Inspect and recover

Admin requests require `Authorization: Bearer <admin key>`. List endpoints support `limit` and `cursor` and return `items` and `next_cursor`.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` and `GET /ready` | Check liveness and database readiness |
| `GET /metrics` | Scrape Prometheus metrics |
| `GET /admin/events` | Inspect inbox status and replay counts |
| `GET /admin/payments` and `GET /admin/refunds` | Inspect current state. Append an internal UUID for transition history. |
| `GET /admin/deliveries` | Inspect deliveries. Append an internal UUID for the envelope and attempts. |
| `GET /admin/findings` | Review reconciliation repairs, conflicts and errors |
| `POST /admin/events/{id}/replay` | Reprocess a failed or processed event through the state machine |
| `POST /admin/deliveries/{id}/replay` | Requeue a dead delivery |
| `POST /admin/replay` | Preview a filtered replay with `{"dry_run":true}` |

To enable reconciliation, set `PAYINBOX_RECONCILE_ENABLED=true`, `PAYINBOX_RAZORPAY_KEY_ID` and `PAYINBOX_RAZORPAY_KEY_SECRET` in `.env`. Recreate the containers with `docker compose up -d --wait`. To trigger a manual check, run the following command.

```sh
docker compose exec api java -jar app.jar reconcile --once
```

Reconciliation checks known failed or authorized payments and pending refunds. It cannot discover entities whose webhooks were all lost. Captured payments and orders are outside its scope.

## Hosted test deployment

The [Render blueprint](render.yaml) builds the Java sources with [Dockerfile.render](Dockerfile.render). The build context includes only the Maven project file and runtime sources. Automatic deploys are off. Deploy a verified revision manually. The separate GHCR image `ghcr.io/meghashyam3/payinbox-java:phase-9` remains private. The default Docker build still supports the separate CLI commands above.

The hosted target migrates a private PostgreSQL 16 database on startup, then runs the API and worker together on port 8000. Render checks `/ready`. The blueprint generates separate admin and metrics tokens. Reconciliation stays off.

For a fresh synthetic deployment, select public PayInBox, branch `main` and `render.yaml` in Render. Confirm three free resources before applying. If credentials are requested, refresh the preview and check the selected commit.

- `payinbox-db` is the private PostgreSQL database.
- `payinbox-merchant` receives signed events at `/events`. Its public health endpoint is `/health`. To view `/orders`, send the generated `MERCHANT_ORDERS_TOKEN` as a bearer token. The ledger resets on restart.
- `payinbox-api` builds its HTTPS destination from the assigned merchant hostname. It imports the generated merchant forwarding key. Render generates the independent inbound webhook secret, admin key and metrics token. Retrieve the inbound secret from the API environment only when signing a synthetic test. Never expose keys in logs or Git.

Only use synthetic events. The free web services share workspace hours and can sleep. The free database expires. Check [Render free limits](https://render.com/docs/free) before applying. No external payment account is required.
