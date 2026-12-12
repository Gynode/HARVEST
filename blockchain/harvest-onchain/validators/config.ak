//// The parameter/config validator — the only path by which the governance
//// config datum changes.
////
//// Design: `onchain_design.md` §D and the phase-4 step in
//// `dao_deployment_steps.md`. Rules and their tests: `lib/harvest/config.ak`.
//// This file is only the shell.
////
//// ## The redeemer names the authorising proposal
////
//// A spend carries the `OutputReference` of the proposal UTxO it claims to
//// execute. The shell resolves that reference against **this transaction's
//// inputs**, so the proposal must actually be spent here — which is what makes
//// the governance validator run its `Execute` transition in the same
//// transaction. A missing or non-input reference fails closed.
////
//// ## Why the state NFT, and not just the datum
////
//// Anyone can send a UTxO to the governance script address carrying a
//// hand-written `ProposalDatum` claiming `Passed` and committing any supply.
//// The proposal must therefore carry the **governance state NFT**, which only
//// the governance validator can thread — and that validator pins the NFT's
//// continuation to its own script address. Same reasoning as the treasury
//// validator.
////
//// ## Exactly one continuation, at the same address
////
//// Unlike the governance validator, this shell does not merely *find* an output
//// carrying the config NFT — it requires the transaction to have **exactly
//// one** such output, at the address being spent from. The governance validator
//// reads `voting_supply` from whichever reference input carries the config NFT
//// and does not inspect that input's address, so a second config UTxO would let
//// an executor present the denominator that suits them. This check closes that
//// at the point of update; the config NFT's one-shot mint policy (unwritten,
//// like the state NFT's) is what keeps it closed between updates.
////
//// ## What this validator does not do
////
////   - **It does not mint the config NFT.** Deployment creates the first config
////     UTxO; its mint policy is not written. Until it is, the uniqueness
////     guarantee rests on that policy being one-shot.
////   - **It does not consult the old datum.** An update replaces the config
////     wholesale, and the new value is checked against the *proposal*, not
////     against what it replaces. A no-op update is therefore allowed — it
////     changes nothing — though spending a proposal to make no change is
////     recorded here as permitted rather than designed for.
////   - **It cannot bind `Execute` on the proposal itself.** As with the
////     treasury, the governance validator allows a Passed proposal to be
////     marked Executed without an accompanying spend of this script. The
////     reverse direction is covered: this script cannot change the config
////     without a Passed proposal being consumed.

use aiken/collection/list
use aiken/crypto.{VerificationKeyHash}
use aiken/interval.{Finite}
use cardano/assets.{AssetName, PolicyId, quantity_of}
use cardano/transaction.{
  InlineDatum, OutputReference, Transaction, resolve_input,
}
use harvest/config as cfg
use harvest/types

/// The transaction's lower validity bound, as a millisecond timestamp.
///
/// An unbounded lower bound returns `None`, and the timelock then fails closed:
/// a transaction that does not state when it may become valid cannot update the
/// config.
fn finite_lower_bound(tx: Transaction) -> Option<Int> {
  when tx.validity_range.lower_bound.bound_type is {
    Finite(t) -> Some(t)
    _ -> None
  }
}

validator config(
  committee: List<VerificationKeyHash>,
  threshold: Int,
  config_policy: PolicyId,
  config_name: AssetName,
  proposal_state_policy: PolicyId,
  proposal_state_name: AssetName,
) {
  spend(
    old_datum: Option<Data>,
    proposal_ref: OutputReference,
    own_ref: OutputReference,
    tx: Transaction,
  ) {
    if proposal_ref == own_ref {
      False
    } else {
      // A config UTxO always carries a datum; without one there is nothing to
      // replace, so the spend fails closed.
      expect Some(_) = old_datum

      let spent = resolve_input(tx.inputs, own_ref)
      let proposal_output = resolve_input(tx.inputs, proposal_ref)

      if quantity_of(
        proposal_output.value,
        proposal_state_policy,
        proposal_state_name,
      ) == 1 {
        expect InlineDatum(proposal_raw) = proposal_output.datum
        expect proposal: types.ProposalDatum = proposal_raw

        let continuations = list.filter(
          tx.outputs,
          fn(output) {
            quantity_of(output.value, config_policy, config_name) == 1
          },
        )

        // Exactly one continuation, at the spent address. The pattern match is
        // the uniqueness check: zero or several both abort.
        expect [continuing] = continuations
        if continuing.address == spent.address {
          expect InlineDatum(new_raw) = continuing.datum
          expect new_config: types.ConfigDatum = new_raw

          when finite_lower_bound(tx) is {
            Some(lower_ms) ->
              cfg.update_is_valid(
                committee,
                threshold,
                tx.extra_signatories,
                new_config,
                proposal,
                lower_ms,
              )
            None -> False
          }
        } else {
          False
        }
      } else {
        False
      }
    }
  }

  else(_) {
    fail
  }
}
