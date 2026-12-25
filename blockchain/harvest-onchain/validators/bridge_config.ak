//// The bridge-config validator — the only path by which the bridge's attester
//// set and threshold change.
////
//// Added 2026-12-25 (M0 of `NETWORK-PLAN.md`). `BridgeConfigDatum` lives at
//// this script's address and is identified by a config NFT. `validators/lock.ak`
//// reads it as a reference input, so a release always uses the current set.
////
//// A spend is valid when the spent UTxO holds the config NFT, exactly one
//// output holds that NFT at the spent address, its datum is a sane
//// `BridgeConfigDatum` (non-empty set, no duplicate keys, `0 < threshold <=
//// |set|`), and the **old** configuration's threshold signed. The rule is in
//// `harvest/bridge.config_spend_is_valid`, and `aiken check` executes it.
////
//// ## Not enforced here
////
////   - **It does not mint the config NFT.** The one-shot mint policy is
////     unwritten, like the DAO config NFT's. Uniqueness rests on that policy;
////     the lock's address check on the config reference input is what keeps a
////     look-alike token elsewhere from being read as the config.
////   - **Batch governance approval.** The design settled 2026-09-19 is that the
////     user signs (custodial, 1-of-1) on mainnet; the testnet beta runs the
////     three Node Handlers as attesters at threshold 2 (plan D3). This script
////     does not require any DAO proposal — it is the self-authorised rotation
////     `bridge_design.md` §4 records as the open bootstrapping point.

use cardano/assets.{AssetName, PolicyId}
use cardano/transaction.{OutputReference, Transaction, find_input}
use harvest/bridge as br

validator bridge_config(config_policy: PolicyId, config_name: AssetName) {
  spend(
    old_datum: Option<Data>,
    _redeemer: Data,
    own_ref: OutputReference,
    tx: Transaction,
  ) {
    br.config_spend_is_valid(
      old_datum,
      config_policy,
      config_name,
      find_input(tx.inputs, own_ref),
      tx.outputs,
      tx.extra_signatories,
    )
  }

  else(_) {
    fail
  }
}
