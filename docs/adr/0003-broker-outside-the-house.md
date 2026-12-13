# 0003 — Broker outside the house, granted time survives a lost connection

> Historical decision record; not current operating instructions. Current note: Home Assistant was superseded by ADR 0006; ADR 0004 corrects the offline overlap bound, and durable final usage may correct provisional charges. See ledger.md and wire.md.
> [Current design](../../DESIGN.md) · [Documentation index](../README.md)

- Status: accepted
- Date: 2026-12-06 (amended by ADR 0004)
- Supersedes: the 60-second lease proposal in DESIGN §5, and §5's statement
  that a network outage may itself produce a lock.

## Context

A child takes the laptop to a friend's house. The broker lives in the house.
Nothing about the protocol changes — an MQTT client always connects outward, so
the child's machine reaches the broker from anywhere, including through a
captive portal at the friend's house or a phone hotspot on a train — but the
*availability* of that path does, and with it what a lock means.

Two failures were being conflated:

- **The budget is spent.** "You are out of time." A consequence of the rules.
- **The broker cannot be reached.** "The accounting system is offline." A fault.

With 60-second leases the second produces the first within a minute. On a wired
LAN that is a rare theoretical case. On the open internet it is an ordinary
Tuesday, and a screen that goes black because the wifi dropped teaches the child
that the system is arbitrary.

The decision below rests on a distinction that was already true but not used:
**a lease is time that was already granted.** Revoking it because the network
vanished is not enforcement, it is an outage wearing enforcement's clothes.

## Decision

**The broker runs on the internet-facing host**, reachable from the internet through a fixed DNS
name and port forwarding. Home Assistant stays an ordinary client that connects
outward; it is not the broker and is not the server. Losing HA therefore does
not affect the account (DESIGN §2), and restarting HA does not restart the
accounting.

**Granted time is spent without a network.** A lease that is still valid is
used, no matter what the network is doing. New time requires the broker: no
renewal, no new lease, no offline credit. Offline, a session can only run down
what it already holds.

**A chunk is 15 minutes** (`TTL_SECONDS`), not 60 seconds. Renewal happens at a
third of the chunk and reserves the next chunk up front.

**The last chunk is short.** If 12 minutes of budget remain, the lease grants
12 minutes, not nothing. Refusing a tail because it does not fill a whole chunk
would strand time the child was given.

**Immediate revocation still exists, online.** Pressing the button in Home
Assistant revokes every open lease at once and charges it in full; the client
confirms. The offline worst case is unchanged and now explicit: a child who
pulls the plug can use out the remainder of the current chunk, at most 15
minutes, and cannot obtain a second one. The ledger charges the full chunk in
that case, so disappearing is never cheaper than staying.

**A lost connection is shown as a fault, not as a penalty.** "No connection to
the time account" and "your time is used up" are different messages and must
never look alike. This is 0.6 work, not enforcement work.

## Consequences

- The revocation latency in the honest worst case is one chunk, not one minute.
  Accepting that is the price of the child being able to work at a friend's
  house. Online revocation stays immediate.
- Traffic drops by a factor of fifteen: a heartbeat a few minutes apart instead
  of every 20 seconds. That matters on a phone hotspot.
- The chunk size is now a user-visible policy number. It is one constant, and
  the probe's measurements of how long a lock takes to arrive no longer feed
  it — they feed the warning lead time in 0.6 instead.
- Broker exposure is new and needs the usual care: TLS on 8883, a client
  certificate per device with the ACL bound to its identity, no retained
  control messages, bounded connections. A broker reachable from the internet
  is a target; that is manageable, an unauthenticated one is not.
- If the house connection drops while the child is away, the session ends at
  the end of the chunk, as designed. This is the accepted cost of running the
  broker at home rather than on a rented host.

## Alternatives rejected

**60-second leases with an honest "no network, no time" rule.** Consistent and
safest for revocation, but it makes the product unusable in the situation it is
most needed, and it turns every wifi hiccup into a lock.

**A local allowance that may be spent offline and reconciled later** ("up to 15
minutes a day without connection"). It sounds generous but creates a second,
invisible budget, and a child who can disable the network has found a way to
spend it. The remainder of an already granted chunk gives the same tolerance
without a second ledger.

**Local accounting with the server as a reconciler.** The only variant that
works fully offline, and the only one that gives up the single source of truth
that 0.2 was built around.

**Broker on a rented host.** Higher availability than a home connection, and
worth considering if the children start travelling with the machines for days.
Not worth a monthly bill while the broker only needs to be reachable in the
evenings.
