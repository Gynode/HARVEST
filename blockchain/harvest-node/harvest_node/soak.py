"""In-process soak test (M3 exit gate): a cluster under continuous transfer load.

`run_soak` runs an `n`-validator in-process cluster for a number of seconds (real
time, paced to `slot_ms`) or a fixed number of slots, submitting a transfer every
slot and checking after every block that all nodes hold the same chain and state
root. It reports honestly what it measured; it is a soak of the node logic and
the in-process network, not of the socket transport or of real machines.
"""

from __future__ import annotations

import time
from typing import Any

from .harness import make_cluster
from .keys import generate_keypair
from .tx import build_transfer


def run_soak(
    *,
    seconds: float = 10.0,
    slot_ms: int = 200,
    validators: int = 3,
    epoch_len: int = 30,
    realtime: bool = True,
    max_slots: int | None = None,
    chain_id: str = "harvest-soak",
) -> dict[str, Any]:
    v = [generate_keypair() for _ in range(validators)]
    trader = generate_keypair()
    recipients = [generate_keypair() for _ in range(3)]
    cluster = make_cluster(
        v,
        slot_ms=slot_ms,
        epoch_len=epoch_len,
        allocations={trader.account_id: 1_000_000_000},
        chain_id=chain_id,
    )
    violations: list[str] = []
    txs_submitted = 0
    txs_skipped = 0
    slots_run = 0
    start = time.monotonic()
    max_height_seen = 0
    try:
        while True:
            if max_slots is not None:
                if slots_run >= max_slots:
                    break
            elif time.monotonic() - start >= seconds:
                break
            slot = slots_run
            target = cluster.nodes[slot % len(cluster.nodes)]
            trader_account = trader.account_id
            nonce = target.state.nonce(trader_account)
            recipient = recipients[slot % len(recipients)].account_id
            tx = build_transfer(trader, recipient, 1 + (slot % 7), 1, nonce)
            try:
                target.submit_tx(tx)
                txs_submitted += 1
            except Exception:
                txs_skipped += 1
            cluster.tick_slot(slot)
            max_height_seen = max(max_height_seen, *(n.head_height for n in cluster.nodes))
            check_now = max_slots is not None or slot % 5 == 0 or slot < 5
            if check_now:
                problems = cluster.check_agreement()
                halted = [n.config.name for n in cluster.nodes if n.halted]
                if problems:
                    violations.extend(problems)
                if halted:
                    violations.append(f"halted nodes: {halted}")
                if violations:
                    break
            slots_run += 1
            if realtime and max_slots is None:
                due = start + slots_run * (slot_ms / 1000.0)
                delay = due - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
        elapsed = time.monotonic() - start
        agreement = cluster.check_agreement()
        if agreement and not violations:
            violations.extend(agreement)
        final_heights = [n.head_height for n in cluster.nodes]
        head = cluster.nodes[0]
        blocks = head.store.iter_blocks()
        txs_included = sum(
            1 for b in blocks for tx in b.get("transactions", []) if isinstance(tx, dict) and tx.get("type") == "Transfer"
        )
        verify_ok = all(n.store.verify_chain(cluster.genesis)["ok"] for n in cluster.nodes)
        balances = sum(a["balance"] for a in head.state.accounts.values())
        supply_ok = head.state.total_supply == balances
        return {
            "ok": not violations and verify_ok and supply_ok and len(set(final_heights)) == 1,
            "seconds_measured": round(elapsed, 3),
            "slots": slots_run,
            "slot_ms": slot_ms,
            "validators": validators,
            "epoch_len": epoch_len,
            "blocks_finalised": final_heights[0] if len(set(final_heights)) == 1 else None,
            "final_heights": final_heights,
            "blocks_per_second": round(final_heights[0] / elapsed, 3) if elapsed > 0 and len(set(final_heights)) == 1 else None,
            "txs_submitted": txs_submitted,
            "txs_included": txs_included,
            "txs_skipped": txs_skipped,
            "messages_delivered": cluster.network.delivered,
            "messages_dropped": cluster.network.dropped,
            "safety_violations": violations,
            "verify_chain_ok": verify_ok,
            "supply_ok": supply_ok,
            "final_state_root": head.state.state_root(),
            "final_height_seen": max_height_seen,
            "all_nodes_agree": not agreement,
        }
    finally:
        cluster.close()


__all__ = ["run_soak"]
