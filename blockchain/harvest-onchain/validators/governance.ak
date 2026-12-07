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

use aiken/collection/list
use aiken/crypto.{VerificationKeyHash}
use aiken/interval.{Finite}
use cardano/assets.{AssetName, PolicyId, quantity_of}
use cardano/transaction.{
  InlineDatum, OutputReference, Transaction, resolve_input,
}
use harvest/governance as gov
use harvest/types

/// Read the lower validity bound as a millisecond timestamp.
///
/// An unbounded lower bound returns `None` and every time-dependent transition
/// then fails. That is fail-closed: a transaction built without `invalid_before`
/// cannot start, vote, finalize, cancel or execute, so the builder cannot leave
/// the window ambiguous.
fn finite_lower_bound(tx: Transaction) -> Option<Int> {
  when tx.validity_range.lower_bound.bound_type is {
    Finite(t) -> Some(t)
    _ -> None
  }
}

fn finite_upper_bound(tx: Transaction) -> Option<Int> {
  when tx.validity_range.upper_bound.bound_type is {
    Finite(t) -> Some(t)
    _ -> None
  }
}

/// `voting_supply` from the governance config reference input.
///
/// The config UTxO is identified by its own NFT so it can be updated without
/// redeploying this validator. A missing or malformed config asserts, which is
/// the fail-closed direction: without a denominator there is no quorum.
fn config_voting_supply(
  tx: Transaction,
  config_policy: PolicyId,
  config_name: AssetName,
) -> Int {
  expect Some(config_input) = list.find(
    tx.reference_inputs,
    fn(input) {
      quantity_of(input.output.value, config_policy, config_name) == 1
    },
  )
  expect InlineDatum(datum_data) = config_input.output.datum
  expect config: types.ConfigDatum = datum_data
  config.voting_supply
}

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
    expect Some(raw_datum) = datum
    expect old: types.ProposalDatum = raw_datum

    // The continuation must be at the address being spent from, not merely
    // carrying the state NFT. Without the address pin, an executor could send
    // the NFT to an address they control and from then on present a hand-crafted
    // `ProposalDatum` as a genuine proposal; the treasury validator (which
    // identifies genuine proposals by this NFT) would believe it. Comparing to
    // the spent output's own address pins the continuation without the script
    // needing to know its own hash.
    let spent = resolve_input(tx.inputs, own_ref)

    // Identify the continuation by the state NFT **and** the script address,
    // and decode its datum.
    expect Some(continuing) = list.find(
      tx.outputs,
      fn(output) {
        quantity_of(output.value, state_nft_policy, state_nft_name) == 1 && output.address == spent.address
      },
    )
    expect InlineDatum(new_datum) = continuing.datum
    expect new: types.ProposalDatum = new_datum

    gov.configuration_is_sane(
      node_handlers,
      review_threshold,
      execution_delay_ms,
    ) && when redeemer is {
      types.Review { reviewer, approve } ->
        list.has(tx.extra_signatories, reviewer) && gov.review_is_valid(
          old,
          new,
          reviewer,
          approve,
          node_handlers,
          review_threshold,
        )
      types.StartVoting ->
        when finite_lower_bound(tx) is {
          Some(now_ms) ->
            gov.start_voting_is_valid(
              old,
              new,
              node_handlers,
              review_threshold,
              now_ms,
            )
          None -> False
        }
      types.Vote { voter, choice } ->
        list.has(tx.extra_signatories, voter) && when
          (finite_lower_bound(tx), finite_upper_bound(tx))
        is {
          (Some(lower_ms), Some(upper_ms)) ->
            gov.vote_is_valid(old, new, voter, choice, lower_ms, upper_ms)
          _ -> False
        }
      types.Finalize ->
        when finite_lower_bound(tx) is {
          Some(lower_ms) ->
            gov.finalize_is_valid(
              old,
              new,
              config_voting_supply(tx, config_policy, config_name),
              lower_ms,
              execution_delay_ms,
            )
          None -> False
        }
      types.Cancel ->
        when finite_lower_bound(tx) is {
          Some(lower_ms) ->
            gov.cancel_is_valid(old, new, tx.extra_signatories, lower_ms)
          None -> False
        }
      types.Execute ->
        when finite_lower_bound(tx) is {
          Some(lower_ms) -> gov.execute_is_valid(old, new, lower_ms)
          None -> False
        }
    }
  }

  else(_) {
    fail
  }
}
