//// The treasury spend validator — custody of the DAO's on-chain assets.
////
//// Design: `onchain_design.md` §C (on-chain treasury only; fiat converted on
//// entry) and §2 (validator + M-of-N committee signatures). Rules and their
//// tests: `lib/harvest/treasury.ak`. This file is only the shell.
////
//// ## The redeemer names the proposal
////
//// A spend carries the `OutputReference` of the proposal UTxO it claims to
//// execute. The shell resolves that reference against **this transaction's
//// inputs** — so the proposal must actually be spent here, not merely read as
//// a reference input, which is what makes the governance validator run its
//// `Execute` transition in the same transaction. A missing or non-input
//// reference fails closed.
////
//// ## Why the state NFT, and not just the datum
////
//// Anyone can send a UTxO to the governance script address carrying a
//// hand-written `ProposalDatum` claiming `Passed`. Identifying a genuine
//// proposal by its address alone would therefore be trivially forgeable.
//// The proposal must carry the **governance state NFT**, which is unique and
//// which only the governance validator can thread — and that validator pins
//// the NFT's continuation to its own script address, so the NFT cannot be
//// carried to an attacker-controlled UTxO.
////
//// ## The treasury address is read, not known
////
//// The shell passes the *spent output's* address to the rules as the treasury
//// address. That is what lets change be required back "to the treasury"
//// without the script knowing its own hash. It also means the spend is
//// confined to the address the UTxO actually lives at.
////
//// ## Not enforced here
////
//// The governance validator's `Execute` transition does not require a treasury
//// spend, so a `Passed` funding proposal can be marked `Executed` without
//// payment, burning the authorisation. That is a governance gap recorded in
//// `AGENTS.md` and `onchain_design.md`, not something this script can repair.

use aiken/crypto.{VerificationKeyHash}
use aiken/interval.{Finite}
use cardano/assets.{AssetName, PolicyId, quantity_of}
use cardano/transaction.{
  InlineDatum, OutputReference, Transaction, resolve_input,
}
use harvest/treasury as tr
use harvest/types

/// The transaction's lower validity bound, as a millisecond timestamp.
///
/// An unbounded lower bound returns `None`, and the timelock then fails closed:
/// a transaction that does not state when it may become valid cannot spend the
/// treasury.
fn finite_lower_bound(tx: Transaction) -> Option<Int> {
  when tx.validity_range.lower_bound.bound_type is {
    Finite(t) -> Some(t)
    _ -> None
  }
}

validator treasury(
  committee: List<VerificationKeyHash>,
  threshold: Int,
  hrv_policy: PolicyId,
  hrv_name: AssetName,
  proposal_state_policy: PolicyId,
  proposal_state_name: AssetName,
) {
  spend(
    _datum: Option<Data>,
    proposal_ref: OutputReference,
    own_ref: OutputReference,
    tx: Transaction,
  ) {
    if proposal_ref == own_ref {
      False
    } else {
      let spent = resolve_input(tx.inputs, own_ref)
      let proposal_output = resolve_input(tx.inputs, proposal_ref)

      if quantity_of(
        proposal_output.value,
        proposal_state_policy,
        proposal_state_name,
      ) == 1 {
        expect InlineDatum(datum_data) = proposal_output.datum
        expect proposal: types.ProposalDatum = datum_data

        when finite_lower_bound(tx) is {
          Some(lower_ms) ->
            tr.spend_is_valid(
              committee,
              threshold,
              tx.extra_signatories,
              spent.address,
              proposal_output.address,
              proposal,
              lower_ms,
              tx.outputs,
              hrv_policy,
              hrv_name,
              proposal_state_policy,
              proposal_state_name,
            )
          None -> False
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
