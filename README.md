# wings-http 0.0.1

A plain HTTP/1.1 client written in Wings. The VM supplies asynchronous TCP, cancellation and accounting. The package constructs request bytes and parses responses. Use a Wings 0.0.6 toolchain built with `io.tcp` and package version metadata support.

## Run locally

```sh
wings run examples/client -- --host-io io.tcp,clock.now_ms
```

With a trusted local HTTP server listening on port 9000, submit one JSON line at a time. Poll `status` until it returns a nonzero code. Use `text` only for a UTF-8 response.

```jsonl
{"message":"start","args":["GET","http://127.0.0.1:9000/","",2000]}
{"message":"status","args":[]}
{"message":"text","args":[]}
```

## Use from an application

From the app directory run `wings add http ../wings-http`. Import `Client` from `@http`, spawn one client per concurrent request lane, and reuse it for later requests. See [the example](examples/client/main.wings). Grant outbound TCP only to trusted code: the grant permits arbitrary TCP destinations. Do not pass user-controlled service URLs to privileged applications.

- `submit(method, url, body, budget)` accepts a `str` method and URL, `bytes` body and a timeout in milliseconds (1 to 86400000). It returns `false` for an invalid request or busy client. Only the most recent result is retained.
- `status` returns `0` while pending, an HTTP status on success, `-1` before the first request or on failure, `-2` for timeout and `-3` for cancellation. `body` returns raw bytes after success. `cancel` targets the current request; it cannot retract a write.
- Import `request`, `decoder`, `receive`, `read_more` and `close` from `@http/protocol` for actors that manage their own request IDs. Use one lane (0 to 15) per exchange. An empty request packet is invalid. Call `receive(decoder(), fragment, head)` for the first fragment. For status zero, pass `response.next` into the next call. This keeps incomplete framing and decoded chunks separate. An empty fragment signals EOF. Reuse only after a complete response with `reusable` set. Carry the remaining deadline across reads.

Supported methods are GET, HEAD, POST, PUT, PATCH and DELETE. Use an ASCII `http://` URL, percent-encoding the path and query as needed. Requests use a fixed `application/json` content type. Response bodies may contain binary data. Framing supports Content-Length, chunked transfer and EOF. Limits: 2048 URL bytes, 8 KiB response headers, 48 KiB bodies, 64 KiB total wire response and 256 nonempty chunks. No TLS, interim responses, streaming API, custom request headers, redirects or automatic retries. Idle lanes expire after 30 seconds.

## Verification

Run `python3 -B verify.py` or set `WINGS` to the compiler path. The script builds a standalone executable and starts a loopback server. It checks grants, connection reuse, framing, binary data, timeout, cancellation and recovery. The concurrency probe warms 16 clients and runs five batches with a 100 ms upstream delay. The reported rate includes polling and measures this delayed workload, not maximum throughput.
