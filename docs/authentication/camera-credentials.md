# Camera credentials for HTTP clients

For an external HTTP client, create a PrintOps API key with **Read Status** and
select the printers the client needs. Send the key in the `X-API-Key` header
over HTTPS. `Authorization: Bearer <key>` is also supported.

- `GET /api/v1/printers/{printer_id}/camera/snapshot` returns the current image.
- `GET /api/v1/printers/{printer_id}/camera/stream` returns an MJPEG stream.

An open stream rechecks the key and its printer grants. Disabling, replacing or
expiring the key ends that stream at the next access check. The built-in
browser views and camera sharing links continue to use their existing tokens.
