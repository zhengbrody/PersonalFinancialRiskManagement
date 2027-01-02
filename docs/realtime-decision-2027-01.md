# Live updates: an event stream now, no WebSocket (2027-01-01)

**Decision.** A background risk check reports its steps over one server-sent event stream.
We do not add WebSocket, and nothing in the product becomes "real-time prices": the stream
says how far a calculation has got, while prices keep their own times and delays.

## Why this is enough

The page needs four or five short messages in one direction, for at most ten minutes, about
something the user has just started. An event stream is an ordinary GET. It uses the same
sign-in, ownership checks, rate limits, logs and proxy rules as every other request, and any
failure falls back to asking again. A WebSocket would need its own way to sign in (a browser
cannot send our header when it opens one), its own ownership checks, limits and metrics, and
its own reconnect protocol, and would carry the same five messages.

## What was measured

One Mac, one server process, a made-up 20-second check, and a stand-in for the database that
counts reads, so it says nothing about database latency. Pages opened at random moments
within 2.5 s. Memory is a single reading. Delay is from stored as finished to shown with its result.

| | 1 page, 5 checks | | 20 pages, 2 checks | |
|---|---|---|---|---|
| | asking every 2.5 s | stream | asking every 2.5 s | stream |
| Requests per page | 9.0 | 2.0 | 8.7 | 2.0 |
| Database reads per check | 17.8 | 12.0 | 182.5 | 69.0 |
| Delay, median | 1.01 s | 0.003 s | 1.51 s | 0.04 s |
| Delay, longest | 1.76 s | 0.015 s | 2.50 s | 0.09 s |
| Server memory while open | +0.1 MB | +0.4 MB | +0.3 MB | +0.9 MB |
| Streams left afterwards | | 0 | | 0 |

About 9 of the reads are the worker's own. Through `caddy:2.11-alpine` with our `encode gzip`
and `reverse_proxy` lines the first event arrived after 0.025 s (0.014 s without the proxy),
heartbeats passed every 12 s and nothing was compressed or held back. That was one run over
plain HTTP/1.1. **Cloudflare was not tested.** It drops a response that is silent for about
100 s, so the 12 s heartbeat should suit it, but check it before the switch is turned on.

## What would change the decision

Any one of these, with a measurement and not a wish:

1. **Two-way traffic.** The page sends more than about one message a second on an open
   connection, for example live editing of one plan by two people.
2. **Many subjects per page.** One page needs more than a handful of streams at once, so that
   sharing one connection saves something real.
3. **Licensed live prices.** See below. Without the licence there is nothing to send.
4. **Volume.** More than about 20 small updates a second per page.

## What it would cost

* **Market data.** We have no agreement that lets us pass prices on as a live feed. Real-time US prices need an agreement with the vendor and usually the exchanges, which
  counts viewers and asks each whether they are professional. This is the first step, and no
  transport replaces it.
* **Connections.** One small server holds at most 60 streams today, 4 per user. Hundreds of
  lasting connections need a limit on open files, memory and idle time measured first, and a
  second server needs a shared bus. Today another server's check is noticed by a re-read
  every 12 s instead.
* **Deploys.** Every release closes every connection, so clients must come back spread out.
  The stream's client already does this, and a WebSocket client would have to.

## How we would add it

Beside the stream, not in its place. Messages keep the same small shape (`v`, ids, state,
step, revision, time), so both carry the same thing and a page that cannot open a WebSocket
uses the stream, and a page that cannot stream asks. Signing in would use a ticket that is
valid once and for seconds, never a token in the address.
