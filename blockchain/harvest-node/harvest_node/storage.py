"""SQLite storage: append-only block log, receipts, and deterministic replay (M2)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .encoding import canonical_json
from .genesis import Genesis, genesis_hash, parse_genesis
from .ledger import BlockResult, LedgerError, State, genesis_state, validate_block
from .schedule import Schedule

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS blocks (
    height INTEGER PRIMARY KEY,
    hash TEXT NOT NULL UNIQUE,
    slot INTEGER NOT NULL,
    epoch INTEGER NOT NULL,
    parent_hash TEXT NOT NULL,
    producer TEXT NOT NULL,
    state_root TEXT NOT NULL,
    finalised INTEGER NOT NULL DEFAULT 1,
    block_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS receipts (
    receipt_id TEXT PRIMARY KEY,
    tx_id TEXT NOT NULL,
    account TEXT NOT NULL,
    amount INTEGER NOT NULL,
    block_hash TEXT NOT NULL,
    height INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    tx_index INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS receipts_account ON receipts(account);
CREATE TABLE IF NOT EXISTS endorsements (
    parent_hash TEXT PRIMARY KEY,
    block_hash TEXT NOT NULL,
    slot INTEGER NOT NULL,
    validator TEXT NOT NULL,
    signature TEXT NOT NULL
);
"""


class StoreError(RuntimeError):
    """The store is inconsistent with the chain it is asked to hold."""


class Store:
    """One SQLite file per node. Blocks are appended once, finalised; never updated."""

    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.executescript(_SCHEMA)
            version = self.get_meta("schema_version")
            if version is None:
                self.set_meta("schema_version", str(SCHEMA_VERSION))
            elif int(version) != SCHEMA_VERSION:
                raise StoreError(f"unsupported store schema version {version}")
        except Exception:
            self.conn.close()
            raise

    # -- meta ---------------------------------------------------------------

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def is_initialised(self) -> bool:
        return self.get_meta("genesis_hash") is not None

    def initialise(self, genesis: Genesis) -> None:
        gh = genesis_hash(genesis)
        existing = self.get_meta("genesis_hash")
        if existing is not None:
            if existing != gh:
                raise StoreError("store was initialised with a different genesis")
            return
        with self.conn:
            self.conn.execute("INSERT INTO meta(key, value) VALUES('genesis_hash', ?)", (gh,))
            self.conn.execute("INSERT INTO meta(key, value) VALUES('chain_id', ?)", (genesis.chain_id,))
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES('genesis_json', ?)",
                (canonical_json(genesis.to_dict()).decode("utf-8"),),
            )

    def genesis_from_store(self) -> Genesis:
        raw = self.get_meta("genesis_json")
        if raw is None:
            raise StoreError("store is not initialised")
        return parse_genesis(json.loads(raw))

    # -- blocks -------------------------------------------------------------

    def height(self) -> int:
        row = self.conn.execute("SELECT MAX(height) AS h FROM blocks").fetchone()
        return int(row["h"]) if row["h"] is not None else 0

    def last_block(self) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT block_json FROM blocks ORDER BY height DESC LIMIT 1"
        ).fetchone()
        return json.loads(row["block_json"]) if row else None

    def get_block(self, height: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT block_json FROM blocks WHERE height = ?", (height,)
        ).fetchone()
        return json.loads(row["block_json"]) if row else None

    def get_blocks_from(self, from_height: int, limit: int = 500) -> list[dict[str, Any]]:
        """Finalised blocks from `from_height` upward, in order (catch-up / GetBlocks reply)."""
        rows = self.conn.execute(
            "SELECT block_json FROM blocks WHERE height >= ? ORDER BY height ASC LIMIT ?",
            (from_height, limit),
        ).fetchall()
        return [json.loads(r["block_json"]) for r in rows]

    # -- endorsements (M3): the honest validator's at-most-one-endorsement-per-parent record --

    def record_endorsement(
        self, parent_hash: str, block_hash: str, slot: int, endorsement: dict[str, str]
    ) -> bool:
        """Persist this node's endorsement of `block_hash` (child of `parent_hash`).

        Returns True when newly recorded. A second endorsement for the same parent
        with a *different* block hash is refused: a validator never endorses two
        blocks at the same height.
        """
        with self.conn:
            row = self.conn.execute(
                "SELECT block_hash FROM endorsements WHERE parent_hash = ?", (parent_hash,)
            ).fetchone()
            if row is not None:
                if row["block_hash"] != block_hash:
                    raise StoreError(
                        "refusing to endorse a second block for the same parent (equivocation)"
                    )
                return False
            self.conn.execute(
                "INSERT INTO endorsements(parent_hash, block_hash, slot, validator, signature)"
                " VALUES(?, ?, ?, ?, ?)",
                (
                    parent_hash,
                    block_hash,
                    slot,
                    endorsement["validator"],
                    endorsement["signature"],
                ),
            )
        return True

    def get_endorsement(self, parent_hash: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT parent_hash, block_hash, slot, validator, signature FROM endorsements"
            " WHERE parent_hash = ?",
            (parent_hash,),
        ).fetchone()
        return dict(row) if row is not None else None

    def iter_blocks(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT block_json FROM blocks ORDER BY height ASC").fetchall()
        return [json.loads(r["block_json"]) for r in rows]

    def append_block(self, block: dict[str, Any], result: BlockResult) -> None:
        header = block["header"]
        height = header["height"]
        if height != self.height() + 1:
            raise StoreError(f"append_block: expected height {self.height() + 1}, got {height}")
        try:
            with self.conn:
                self.conn.execute(
                    "INSERT INTO blocks(height, hash, slot, epoch, parent_hash, producer, state_root, finalised, block_json)"
                    " VALUES(?, ?, ?, ?, ?, ?, ?, 1, ?)",
                    (
                        height,
                        result.block_hash,
                        header["slot"],
                        header["epoch"],
                        header["parent_hash"],
                        header["producer"],
                        header["state_root"],
                        canonical_json(block).decode("utf-8"),
                    ),
                )
                for r in result.receipts:
                    self.conn.execute(
                        "INSERT INTO receipts(receipt_id, tx_id, account, amount, block_hash, height, slot, tx_index)"
                        " VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            r["receipt_id"],
                            r["tx_id"],
                            r["account"],
                            r["amount"],
                            r["block_hash"],
                            r["height"],
                            r["slot"],
                            r["tx_index"],
                        ),
                    )
        except sqlite3.IntegrityError as exc:
            raise StoreError(f"append_block: {exc}") from exc

    def get_receipts(self, account: str | None = None) -> list[dict[str, Any]]:
        if account is None:
            rows = self.conn.execute("SELECT * FROM receipts ORDER BY height, tx_index").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM receipts WHERE account = ? ORDER BY height, tx_index", (account,)
            ).fetchall()
        return [dict(r) for r in rows]

    # -- replay -------------------------------------------------------------

    def load_chain(
        self, genesis: Genesis, bridge_view=None
    ) -> tuple[State, Schedule, str, int]:
        """Replay the stored blocks from genesis. Raises StoreError on any mismatch."""
        report = self.verify_chain(genesis, bridge_view=bridge_view, collect=False)
        if not report["ok"]:
            raise StoreError("stored chain failed verification: " + "; ".join(report["errors"][:3]))
        state = genesis_state(genesis)
        schedule = Schedule.from_genesis(genesis)
        parent_hash = genesis_hash(genesis)
        parent_height = 0
        parent_slot = -1
        for block in self.iter_blocks():
            res = validate_block(
                state,
                schedule,
                genesis,
                block,
                parent_hash=parent_hash,
                parent_height=parent_height,
                parent_slot=parent_slot,
                bridge_view=bridge_view,
            )
            state, schedule, parent_hash, parent_height = (
                res.state,
                res.schedule,
                res.block_hash,
                block["header"]["height"],
            )
            parent_slot = block["header"]["slot"]
        return state, schedule, parent_hash, parent_height

    def verify_chain(self, genesis: Genesis, bridge_view=None, *, collect: bool = True) -> dict[str, Any]:
        """Re-validate every stored block from genesis; compare stored roots and receipts."""
        errors: list[str] = []
        stored_genesis = self.get_meta("genesis_hash")
        if stored_genesis != genesis_hash(genesis):
            return {
                "ok": False,
                "height": 0,
                "state_root": None,
                "errors": ["store genesis_hash does not match the supplied genesis"],
            }
        state = genesis_state(genesis)
        schedule = Schedule.from_genesis(genesis)
        parent_hash = genesis_hash(genesis)
        parent_height = 0
        parent_slot = -1
        recomputed_receipts: list[dict[str, Any]] = []
        rows = self.conn.execute(
            "SELECT height, hash, slot, epoch, parent_hash, producer, state_root, finalised, block_json"
            " FROM blocks ORDER BY height ASC"
        ).fetchall()
        for row in rows:
            expected_height = parent_height + 1
            if row["height"] != expected_height:
                errors.append(f"height {row['height']}: expected {expected_height} (gap or disorder)")
                if not collect:
                    break
                continue
            try:
                block = json.loads(row["block_json"])
                res = validate_block(
                    state,
                    schedule,
                    genesis,
                    block,
                    parent_hash=parent_hash,
                    parent_height=parent_height,
                    parent_slot=parent_slot,
                    bridge_view=bridge_view,
                )
            except (LedgerError, json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
                errors.append(f"height {row['height']}: {exc}")
                if not collect:
                    break
                continue
            header = block["header"]
            if res.block_hash != row["hash"]:
                errors.append(f"height {row['height']}: stored hash does not match the block")
            if header["state_root"] != row["state_root"]:
                errors.append(f"height {row['height']}: stored state_root column mismatch")
            for column in ("slot", "epoch", "parent_hash", "producer"):
                if row[column] != header[column]:
                    errors.append(f"height {row['height']}: stored {column} column mismatch")
            if row["finalised"] != 1:
                errors.append(f"height {row['height']}: block is not marked finalised")
            state, schedule = res.state, res.schedule
            parent_hash, parent_height = res.block_hash, row["height"]
            parent_slot = header["slot"]
            recomputed_receipts.extend(res.receipts)

        if collect:
            stored = self.get_receipts()
            if stored != recomputed_receipts:
                errors.append("receipts table does not match the receipts recomputed from the chain")
        return {
            "ok": not errors,
            "height": parent_height,
            "state_root": state.state_root(),
            "next_slot": None,
            "errors": errors[:20],
        }

    def close(self) -> None:
        self.conn.close()
