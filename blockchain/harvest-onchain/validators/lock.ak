//// The bridge lock script — holds HRV (and, separately, NFTs) on Cardano
//// while the sidechain carries a representation of it.
////
//// Design: `blockchain/bridge_design.md`. Rules and their tests: `lib/harvest/bridge.ak`.
//// This file is only the on-chain shell around them.
////
//// **This script is custodial.** It releases when the configured `threshold` of
//// the configured `attesters` sign. The attester set and threshold are **not
//// script parameters** (changed 2026-12-25, M0 of `NETWORK-PLAN.md`): they live
//// in a `BridgeConfigDatum` at the bridge-config script
//// (`validators/bridge_config.ak`), identified by a config NFT and read here as
//// a **reference input**. Rotation is a transaction signed by the current
//// threshold, not a new lock script.
////
//// **There is no refund path.** A lock can only leave through an attested
//// release. If the attester keys are lost below the threshold, the locked
//// assets are unrecoverable — that is the accepted cost of the design, and it
//// belongs in whatever documentation offers bridging to users.
////
//// Two properties the rules enforce, worth stating here because they are what
//// make the custody survivable:
////
////   - The attesters choose *when* a release happens, not *to whom*. The
////     transaction must pay the lock's recorded owner everything of `policy_id`
////     the lock held, so a release cannot redirect the assets.
////   - A lock holding none of `policy_id` cannot be released.
////
//// The whole body — decoding the lock datum and the config datum, resolving the
//// spent UTxO, reading the locked tokens — is in `bridge.lock_spend_is_valid`,
//// so it is executed by `aiken check`, not merely type-checked here.

use aiken/crypto.{ScriptHash}
use cardano/assets.{AssetName, PolicyId}
use cardano/transaction.{OutputReference, Transaction}
use harvest/bridge as br

validator lock(
  bridge_config_hash: ScriptHash,
  config_policy: PolicyId,
  config_name: AssetName,
  policy_id: PolicyId,
) {
  spend(
    datum: Option<Data>,
    _redeemer: Data,
    own_ref: OutputReference,
    tx: Transaction,
  ) {
    let config_input = br.find_bridge_config(
      tx.reference_inputs,
      bridge_config_hash,
      config_policy,
      config_name,
    )

    br.lock_spend_is_valid(
      datum,
      config_input,
      tx.inputs,
      tx.outputs,
      tx.extra_signatories,
      own_ref,
      policy_id,
    )
  }

  else(_) {
    fail
  }
}
