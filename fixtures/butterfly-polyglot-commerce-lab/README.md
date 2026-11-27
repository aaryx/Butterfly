# Butterfly Polyglot Commerce Lab

Three-service static fixture (no runtime execution required or performed) used to
verify cross-language consequence propagation across Python, TypeScript, SQL,
OpenAPI, EventBus, and configuration/environment variables:

- `services/billing`: Python API handlers (`POST /v1/charges`), SQL payments access,
  and `payment.settled` event publication.
- `services/orders`: Separate Python service also defining `POST /v1/charges` to
  prove service-scoped identity prevents cross-service endpoint collisions.
- `services/storefront`: TypeScript SDK + barrel re-exports + checkout runner +
  `payment.settled` event consumer + an intentionally dynamic `dispatchDynamicWebhook`
  call that keeps the fixture honestly `PARTIAL` under strict policy checks.

