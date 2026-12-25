//// The governance spend validator — the proposal lifecycle on Cardano.
////
//// Design: `blockchain/harvest_dao_package/onchain_design.md` §B, §3 and §D.
//// Rules and their tests: `lib/harvest/governance.ak`. This file is only the
//// on-chain shell around them, plus the two things a pure rule cannot see:
//// transaction signatures and the validity interval.
////
//// ## How the proposal UTxO is threaded
////
//// The spent UTxO carries the proposal datum and a **state NFT**. The
//// continuing output is the one output holding that NFT **at the same address
//// the spent UTxO came from**, and its inline datum must decode to a
//// `ProposalDatum`; the requested transition must then be valid against the old
//// one. The address is read from the spend's own input, not from a script-hash
//// parameter — so the continuation is pinned to the app's address without the
//// circular "parameterise the script by its own hash" deployment. That pin is
//// load-bearing: without it the NFT could be carried to an address the executor
//// controls, and from there a hand-written datum would pass as a proposal to
//// the treasury validator, which identifies genuine proposals by the NFT.
////
//// ## What this validator does not do yet
////
////   - **It does not accept creation transactions.** `creation_is_valid` is
////     written and tested, but the transition that brings a proposal into
////     existence is a mint of the state NFT, and that policy is not written.
////     `dao_deployment_steps.md` calls the state-NFT policy phase 3.
////   - **It trusts the snapshot map in the datum**, as discussed in
////     `governance.ak`'s header: shape is checked, truth is not. Until an
////     epoch snapshot oracle or a Node Handler attestation exists, a proposer
////     can inflate their own weight.
////   - **One vote per block, per proposal.** Votes spend and recreate the same
////     UTxO, so two votes in one block conflict.
////
//// The `else(_) { fail }` branch is deliberate: mint, withdraw, publish and
//// certificate purposes are all rejected. Only a spend can move a proposal.
////
//// Two compiler workarounds are load-bearing here, both against Aiken 1.1.23:
//// the import is aliased (`as gov`) because a validator named `governance`
//// importing a module of the same name exits 1 with no diagnostic; and the
//// datum is declared `Option<Data>` and decoded in the body because a typed
//// datum containing a `Dict` (the proposal snapshot) fails `aiken build` the
//// same silent way.

use aiken/crypto.{VerificationKeyHash}
use cardano/assets.{AssetName, PolicyId}
use cardano/transaction.{OutputReference, Transaction}
use harvest/governance as gov
use harvest/types

validator governance(
  node_handlers: List<VerificationKeyHash>,
  review_threshold: Int,
  execution_delay_ms: Int,
  state_nft_policy: PolicyId,
  state_nft_name: AssetName,
  config_policy: PolicyId,
  config_name: AssetName,
) {
  spend(
    datum: Option<Data>,
    redeemer: types.GovernanceAction,
    own_ref: OutputReference,
    tx: Transaction,
  ) {
    gov.governance_spend_is_valid(
      datum,
      redeemer,
      own_ref,
      tx,
      node_handlers,
      review_threshold,
      execution_delay_ms,
      state_nft_policy,
      state_nft_name,
      config_policy,
      config_name,
    )
  }

  else(_) {
    fail
  }
}
