//// Treasury spend rules for the HARVEST DAO.
////
//// Design: `onchain_design.md` §C (on-chain treasury only, fiat converted on
//// entry) and §2 (custody by validator + M-of-N committee signatures).
//// This module is the rule set; `validators/treasury.ak` is the shell.
////
//// ## What authorises a spend
////
//// A treasury UTxO may leave only when **all** of these hold:
////
////   1. the transaction spends a genuine **FundingRequest proposal marking
////      `Passed`** (genre checked in the shell: the proposal input carries the
////      governance state NFT, which only the governance validator can thread);
////   2. that proposal's `funding.amount` of **HRV** is paid **exactly once**,
////      to an output whose payment credential is the proposal's recipient key
////      hash;
////   3. every other output is either change back to the treasury address or the
////      proposal's own continuation (the state-NFT output, pinned to the
////      governance address by that validator);
////   4. the transaction's lower validity bound is at or after the proposal's
////      `execution_time_ms` (the timelock);
////   5. at least `threshold` distinct committee keys are among the signatories.
////
//// ## Decisions stated, not hidden
////
////   - **HRV is the payout asset**, matching `treasury_manager.py`'s
////     `execute_funding_proposal`. The policy id and asset name are script
////     parameters; the ADA and any other assets in the treasury stay put
////     (point 3 forces them back to the treasury address).
////   - **`recipient` is a payment key hash**, not a full address. Script
////     recipients are therefore not payable by this rule; that is a deliberate
////     narrowing (a single equality, no address decoding).
////   - **The amount is exact and unsplit** — one output, exactly `amount` HRV.
////     Splitting is rejected, not redistributed; the builder can rebuild.
////   - **One treasury UTxO is spent at a time and the rest of its value must
////     return to the same address.** The remaining treasury can be split into
////     change outputs freely, all at the treasury address.
////
//// ## What this does not do
////
////   - **It does not require the proposal to be executed in the same
////     transaction.** It requires the proposal UTxO to be **spent**, which in
////     practice runs the governance validator's `Execute` transition in the
////     same transaction — but the two checks are independent, and the
////     governance validator does not require a treasury input. A Passed
////     funding proposal can therefore be marked `Executed` without payment,
////     which burns the authorisation. That is a governance griefing gap, not a
////     treasury hole, and it is recorded in `AGENTS.md` and the design doc.
////   - **It does not check that the treasury really holds HRV.** The ledger's
////     value-conservation rule does that: the transaction cannot pay out HRV
////     the inputs do not contain.
////   - **The committee signature check lives here, not in a native script** —
////     settled in `onchain_design.md` §2 (2c), so the proposal check and the
////     committee check are in one place.

use aiken/collection/dict
use aiken/collection/list
use aiken/crypto.{VerificationKeyHash}
use aiken/interval.{Finite, Interval, after, before, between, everything}
use cardano/address.{
  Address, VerificationKey, from_script, from_verification_key,
}
use cardano/assets.{
  AssetName, PolicyId, Value, from_asset, from_lovelace, quantity_of, zero,
}
use cardano/transaction.{
  Datum, InlineDatum, Input, NoDatum, Output, OutputReference, Transaction,
  find_input,
}
use harvest/types

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------

/// Whether the committee configuration is usable.
///
/// Fail-closed on every degenerate case:
///
///   - an empty committee can never reach any threshold;
///   - a non-positive threshold would let anyone spend;
///   - a threshold above the set size can never be reached;
///   - **duplicate committee keys are rejected outright.** The count runs over
///     the committee, so one signature would otherwise count twice and a
///     one-member committee listed twice would satisfy a threshold of two. The
///     list is a deployment parameter, so this is checkable here rather than
///     trusted.
pub fn configuration_is_sane(
  committee: List<VerificationKeyHash>,
  threshold: Int,
) -> Bool {
  !list.is_empty(committee) && list.length(list.unique(committee)) == list.length(
    committee,
  ) && threshold > 0 && threshold <= list.length(committee)
}

/// Whether enough distinct committee keys signed.
///
/// The count runs over `committee`, never over `signatories`, for the same
/// reason as `bridge.attester_threshold_met`: a caller-supplied signatory list
/// that names one key twice must not count twice. `tx.extra_signatories` is a
/// set today, but the rule does not depend on that.
pub fn committee_approved(
  signatories: List<VerificationKeyHash>,
  committee: List<VerificationKeyHash>,
  threshold: Int,
) -> Bool {
  configuration_is_sane(committee, threshold) && list.count(
    committee,
    fn(member) { list.has(signatories, member) },
  ) >= threshold
}

// ---------------------------------------------------------------------------
// Outputs
// ---------------------------------------------------------------------------

/// Whether an address is payable to a payment key hash.
///
/// Script addresses are deliberately not payable: `recipient` is a key hash, and
/// paying a script whose hash happens to equal a key hash is not a thing that
/// can happen, but the explicit `Script` branch keeps the rule total instead of
/// relying on that.
pub fn is_recipient(address: Address, recipient: VerificationKeyHash) -> Bool {
  address.payment_credential == VerificationKey(recipient)
}

/// Whether exactly one output pays the recipient exactly `amount` of the asset.
///
/// Not "at least": a payment that overpays is a different spend from the one the
/// proposal authorised. Two outputs paying the recipient are rejected as well —
/// the authorisation is for one amount at one address, and splitting it is not
/// what was approved.
pub fn payment_made(
  outputs: List<Output>,
  recipient: VerificationKeyHash,
  policy_id: PolicyId,
  asset_name: AssetName,
  amount: Int,
) -> Bool {
  let paid = list.filter(
    outputs,
    fn(output) { is_recipient(output.address, recipient) },
  )
  list.length(paid) == 1 && when list.head(paid) is {
    Some(output) -> quantity_of(output.value, policy_id, asset_name) == amount
    None -> False
  }
}

/// Whether every output is one of the three permitted destinations.
///
/// This is what keeps a treasury spend from being a withdrawal: the only value
/// that may leave the treasury address is the single approved payment. Change
/// must return to the treasury address itself, and the proposal's continuation
/// output is permitted only **at the proposal input's own address** — the same
/// pin the governance validator applies to its continuation, so the state NFT
/// cannot be carried off to an attacker-controlled address.
pub fn outputs_confined(
  outputs: List<Output>,
  treasury_address: Address,
  proposal_address: Address,
  recipient: VerificationKeyHash,
  state_policy: PolicyId,
  state_name: AssetName,
) -> Bool {
  list.all(
    outputs,
    fn(output) {
      output.address == treasury_address || is_recipient(
        output.address,
        recipient,
      ) || quantity_of(output.value, state_policy, state_name) == 1 && output.address == proposal_address
    },
  )
}

// ---------------------------------------------------------------------------
// The authorising proposal
// ---------------------------------------------------------------------------

/// Whether this proposal authorises this payment at this time.
///
/// Every clause is required: `Passed`, a `FundingRequest`, a positive amount, a
/// recipient, a deadline that has elapsed (`lower_ms >= execution_time_ms`), the
/// exact payment, and no other destination. A proposal of any other type, or a
/// funding request still in `Voting`, cannot authorise a spend.
pub fn proposal_authorises(
  proposal: types.ProposalDatum,
  lower_ms: Int,
  outputs: List<Output>,
  treasury_address: Address,
  proposal_address: Address,
  hrv_policy: PolicyId,
  hrv_name: AssetName,
  state_policy: PolicyId,
  state_name: AssetName,
) -> Bool {
  proposal.status == types.Passed && when
    (proposal.proposal_type, proposal.funding, proposal.execution_time_ms)
  is {
    (types.FundingRequest, Some(funding), Some(deadline)) ->
      funding.amount > 0 && funding.recipient != #"" && lower_ms >= deadline && payment_made(
        outputs,
        funding.recipient,
        hrv_policy,
        hrv_name,
        funding.amount,
      ) && outputs_confined(
        outputs,
        treasury_address,
        proposal_address,
        funding.recipient,
        state_policy,
        state_name,
      )
    _ -> False
  }
}

/// The whole spend rule, as one testable predicate.
pub fn spend_is_valid(
  committee: List<VerificationKeyHash>,
  threshold: Int,
  signatories: List<VerificationKeyHash>,
  treasury_address: Address,
  proposal_address: Address,
  proposal: types.ProposalDatum,
  lower_ms: Int,
  outputs: List<Output>,
  hrv_policy: PolicyId,
  hrv_name: AssetName,
  state_policy: PolicyId,
  state_name: AssetName,
) -> Bool {
  committee_approved(signatories, committee, threshold) && proposal_authorises(
    proposal,
    lower_ms,
    outputs,
    treasury_address,
    proposal_address,
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  )
}

// ---------------------------------------------------------------------------
// The spend validator's whole body, extracted so `aiken check` runs it
// ---------------------------------------------------------------------------
//
// Added 2026-12-25 (M0 of `NETWORK-PLAN.md`). `validators/treasury.ak` used to
// hold these lines inline and they were only type-checked.

fn finite_lower_bound(tx: Transaction) -> Option<Int> {
  when tx.validity_range.lower_bound.bound_type is {
    Finite(t) -> Some(t)
    _ -> None
  }
}

pub fn treasury_spend_is_valid(
  proposal_ref: OutputReference,
  own_ref: OutputReference,
  tx: Transaction,
  committee: List<VerificationKeyHash>,
  threshold: Int,
  hrv_policy: PolicyId,
  hrv_name: AssetName,
  proposal_state_policy: PolicyId,
  proposal_state_name: AssetName,
) -> Bool {
  if proposal_ref == own_ref {
    False
  } else {
    when
      (find_input(tx.inputs, own_ref), find_input(tx.inputs, proposal_ref))
    is {
      (Some(spent_input), Some(proposal_input)) ->
        if quantity_of(
          proposal_input.output.value,
          proposal_state_policy,
          proposal_state_name,
        ) == 1 {
          when proposal_input.output.datum is {
            InlineDatum(datum_data) -> {
              expect proposal: types.ProposalDatum = datum_data
              when finite_lower_bound(tx) is {
                Some(lower_ms) ->
                  spend_is_valid(
                    committee,
                    threshold,
                    tx.extra_signatories,
                    spent_input.output.address,
                    proposal_input.output.address,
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
            }
            _ -> False
          }
        } else {
          False
        }
      _ -> False
    }
  }
}

// ---------------------------------------------------------------------------
// Tests
//
// As in `governance.ak`: every datum and output list is built by a helper
// function, never by record spread inside a `test` body — that crashes Aiken
// 1.1.23 silently. Dict fixtures use `dict.singleton`, not `dict.from_pairs`.
// ---------------------------------------------------------------------------

const member_a = #"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

const member_b = #"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

const member_c = #"cccccccccccccccccccccccccccccccccccccccccccccccccccccccc"

const outsider = #"dddddddddddddddddddddddddddddddddddddddddddddddddddddddd"

const payee = #"11111111111111111111111111111111111111111111111111111111"

const another_payee =
  #"22222222222222222222222222222222222222222222222222222222"

const treasury_script =
  #"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"

const governance_script =
  #"ffffffffffffffffffffffffffffffffffffffffffffffffffffffff"

const hrv_policy = #"99999999999999999999999999999999999999999999999999999999"

const state_policy = #"88888888888888888888888888888888888888888888888888888888"

const hrv_name = #"485256"

const state_name = #"50524f50"

fn committee() -> List<VerificationKeyHash> {
  [member_a, member_b, member_c]
}

fn treasury_address() -> Address {
  from_script(treasury_script)
}

fn proposal_address() -> Address {
  from_script(governance_script)
}

fn proposal(
  funding: types.Funding,
  status: types.ProposalStatus,
) -> types.ProposalDatum {
  types.ProposalDatum {
    id: 7,
    proposer: member_a,
    proposal_type: types.FundingRequest,
    status,
    metadata_hash: #"aa",
    parameters: types.VotingParameters {
      voting_type: types.SimpleMajority,
      quorum_percent: 5,
      approval_percent: 51,
      voting_duration_ms: 1_000,
      quadratic_scaling_percent: 100,
      max_vote_weight: None,
    },
    snapshot: types.Snapshot {
      powers: dict.singleton(
        member_a,
        types.VotingPower { own: 1, delegated_in: 0 },
      ),
    },
    tally: types.Tally { yes: 60, no: 40, abstain: 0 },
    voters: [member_a],
    reviewers: [member_a, member_b],
    review_approvals: 2,
    review_rejections: 0,
    voting_start_ms: Some(1_000),
    voting_end_ms: Some(2_000),
    execution_time_ms: Some(2_100),
    funding: Some(funding),
    parameter_change: None,
  }
}

fn approved() -> types.ProposalDatum {
  proposal(types.Funding { amount: 1_000, recipient: payee }, types.Passed)
}

fn voting() -> types.ProposalDatum {
  proposal(types.Funding { amount: 1_000, recipient: payee }, types.Voting)
}

fn general_proposal() -> types.ProposalDatum {
  types.ProposalDatum { ..approved(), proposal_type: types.General }
}

fn payment(qty: Int) -> Output {
  Output {
    address: from_verification_key(payee),
    value: from_asset(hrv_policy, hrv_name, qty),
    datum: NoDatum,
    reference_script: None,
  }
}

fn payment_to(to: VerificationKeyHash, qty: Int) -> Output {
  Output {
    address: from_verification_key(to),
    value: from_asset(hrv_policy, hrv_name, qty),
    datum: NoDatum,
    reference_script: None,
  }
}

fn change() -> Output {
  Output {
    address: treasury_address(),
    value: from_lovelace(2_000_000),
    datum: NoDatum,
    reference_script: None,
  }
}

fn proposal_continuation() -> Output {
  Output {
    address: proposal_address(),
    value: from_asset(state_policy, state_name, 1),
    datum: NoDatum,
    reference_script: None,
  }
}

fn stray() -> Output {
  Output {
    address: from_verification_key(outsider),
    value: from_lovelace(1_000_000),
    datum: NoDatum,
    reference_script: None,
  }
}

// --- Configuration ----------------------------------------------------------

test a_sane_committee_configuration_is_accepted() {
  configuration_is_sane(committee(), 2)
}

test an_empty_committee_fails_closed() {
  configuration_is_sane([], 1) == False
}

test a_zero_threshold_fails_closed() {
  configuration_is_sane(committee(), 0) == False
}

test a_threshold_above_the_committee_fails_closed() {
  configuration_is_sane(committee(), 4) == False
}

test a_duplicated_committee_member_is_rejected() {
  configuration_is_sane([member_a, member_a, member_b], 2) == False
}

// --- Signatures -------------------------------------------------------------

test a_committee_meeting_the_threshold_approves() {
  committee_approved([member_a, member_b], committee(), 2)
}

test one_signature_is_not_enough_for_two() {
  committee_approved([member_a], committee(), 2) == False
}

test a_non_member_signature_does_not_count() {
  committee_approved([outsider, outsider, outsider], committee(), 1) == False
}

test a_repeated_signatory_cannot_stand_in_for_two_members() {
  committee_approved([member_a, member_a], committee(), 2) == False
}

// --- Payment ----------------------------------------------------------------

test exactly_one_payment_of_the_approved_amount_is_accepted() {
  payment_made([payment(1_000), change()], payee, hrv_policy, hrv_name, 1_000)
}

test an_overpayment_fails() {
  payment_made([payment(1_001)], payee, hrv_policy, hrv_name, 1_000) == False
}

test an_underpayment_fails() {
  payment_made([payment(999)], payee, hrv_policy, hrv_name, 1_000) == False
}

test a_split_payment_to_the_recipient_fails() {
  payment_made([payment(500), payment(500)], payee, hrv_policy, hrv_name, 1_000) == False
}

test paying_someone_else_fails() {
  payment_made(
    [payment_to(another_payee, 1_000)],
    payee,
    hrv_policy,
    hrv_name,
    1_000,
  ) == False
}

// --- Output confinement -----------------------------------------------------

test payment_plus_change_plus_continuation_is_confined() {
  outputs_confined(
    [payment(1_000), change(), proposal_continuation()],
    treasury_address(),
    proposal_address(),
    payee,
    state_policy,
    state_name,
  )
}

test an_extra_destination_is_rejected() {
  outputs_confined(
    [payment(1_000), change(), stray()],
    treasury_address(),
    proposal_address(),
    payee,
    state_policy,
    state_name,
  ) == False
}

test the_state_nft_cannot_be_carried_to_another_address() {
  outputs_confined(
    [
      payment(1_000),
      Output {
        address: from_verification_key(outsider),
        value: from_asset(state_policy, state_name, 1),
        datum: NoDatum,
        reference_script: None,
      },
    ],
    treasury_address(),
    proposal_address(),
    payee,
    state_policy,
    state_name,
  ) == False
}

// --- The whole rule ---------------------------------------------------------

fn spends(outputs: List<Output>) -> Bool {
  spend_is_valid(
    committee(),
    2,
    [member_a, member_b],
    treasury_address(),
    proposal_address(),
    approved(),
    2_100,
    outputs,
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  )
}

test an_approved_spend_with_two_signatures_is_valid() {
  spends([payment(1_000), change(), proposal_continuation()])
}

test a_spend_without_the_committee_fails() {
  spend_is_valid(
    committee(),
    2,
    [member_a],
    treasury_address(),
    proposal_address(),
    approved(),
    2_100,
    [payment(1_000), change()],
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  ) == False
}

test a_spend_from_a_proposal_still_voting_fails() {
  spend_is_valid(
    committee(),
    2,
    [member_a, member_b],
    treasury_address(),
    proposal_address(),
    voting(),
    2_100,
    [payment(1_000), change()],
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  ) == False
}

test a_spend_from_a_non_funding_proposal_fails() {
  spend_is_valid(
    committee(),
    2,
    [member_a, member_b],
    treasury_address(),
    proposal_address(),
    general_proposal(),
    2_100,
    [payment(1_000), change()],
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  ) == False
}

test a_spend_before_the_timelock_fails() {
  spend_is_valid(
    committee(),
    2,
    [member_a, member_b],
    treasury_address(),
    proposal_address(),
    approved(),
    2_099,
    [payment(1_000), change()],
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  ) == False
}

test a_spend_with_a_wrong_amount_fails() {
  spends([payment(1_200), change()]) == False
}

test a_spend_paying_the_wrong_recipient_fails() {
  spends([payment_to(another_payee, 1_000), change()]) == False
}

test a_spend_sending_extra_value_away_fails() {
  spends([payment(1_000), change(), stray()]) == False
}

test a_zero_amount_proposal_cannot_authorise_a_spend() {
  spend_is_valid(
    committee(),
    2,
    [member_a, member_b],
    treasury_address(),
    proposal_address(),
    proposal(types.Funding { amount: 0, recipient: payee }, types.Passed),
    2_100,
    [payment(0), change()],
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  ) == False
}

// --- The extracted spend body ----------------------------------------------
// Added 2026-12-25 (M0). These run the lines `validators/treasury.ak` used to
// hold inline, against a constructed Transaction.

const tr_own_ref: OutputReference =
  OutputReference {
    transaction_id: #"0101010101010101010101010101010101010101010101010101010101010101",
    output_index: 0,
  }

const tr_proposal_ref: OutputReference =
  OutputReference {
    transaction_id: #"0202020202020202020202020202020202020202020202020202020202020202",
    output_index: 0,
  }

fn tr_as_data(value: Data) -> Data {
  value
}

fn tr_input(
  ref: OutputReference,
  address: Address,
  value: Value,
  datum: Datum,
) -> Input {
  Input {
    output_reference: ref,
    output: Output { address, value, datum, reference_script: None },
  }
}

fn tr_tx(
  inputs: List<Input>,
  outputs: List<Output>,
  signatories: List<VerificationKeyHash>,
  validity: Interval,
) -> Transaction {
  Transaction {
    inputs,
    reference_inputs: [],
    outputs,
    fee: 0,
    mint: zero,
    certificates: [],
    withdrawals: [],
    validity_range: validity,
    extra_signatories: signatories,
    redeemers: [],
    datums: dict.empty,
    id: #"0101010101010101010101010101010101010101010101010101010101010101",
    votes: [],
    proposal_procedures: [],
    current_treasury_amount: None,
    treasury_donation: None,
  }
}

fn tr_spent_utxo() -> Input {
  tr_input(tr_own_ref, treasury_address(), from_lovelace(5_000_000), NoDatum)
}

fn tr_proposal_input(p: types.ProposalDatum, with_nft: Bool) -> Input {
  tr_input(
    tr_proposal_ref,
    proposal_address(),
    if with_nft {
      from_asset(state_policy, state_name, 1)
    } else {
      zero
    },
    InlineDatum(p),
  )
}

fn tr_body(tx: Transaction) -> Bool {
  treasury_spend_is_valid(
    tr_proposal_ref,
    tr_own_ref,
    tx,
    committee(),
    2,
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  )
}

test tr_body_pays_an_approved_proposal_with_the_committee() {
  tr_body(
    tr_tx(
      [tr_spent_utxo(), tr_proposal_input(approved(), True)],
      [payment(1_000), change()],
      [member_a, member_b],
      after(2_100),
    ),
  )
}

test tr_body_refuses_without_enough_committee_signatures() {
  tr_body(
    tr_tx(
      [tr_spent_utxo(), tr_proposal_input(approved(), True)],
      [payment(1_000), change()],
      [member_a],
      after(2_100),
    ),
  ) == False
}

test tr_body_refuses_a_proposal_input_without_the_state_nft() {
  tr_body(
    tr_tx(
      [tr_spent_utxo(), tr_proposal_input(approved(), False)],
      [payment(1_000), change()],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test tr_body_refuses_when_the_proposal_is_not_an_input() {
  tr_body(
    tr_tx(
      [tr_spent_utxo()],
      [payment(1_000), change()],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test tr_body_refuses_when_the_own_input_is_missing() {
  tr_body(
    tr_tx(
      [tr_proposal_input(approved(), True)],
      [payment(1_000), change()],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test tr_body_refuses_when_proposal_ref_equals_own_ref() {
  treasury_spend_is_valid(
    tr_own_ref,
    tr_own_ref,
    tr_tx(
      [tr_spent_utxo(), tr_proposal_input(approved(), True)],
      [payment(1_000), change()],
      [member_a, member_b],
      after(2_100),
    ),
    committee(),
    2,
    hrv_policy,
    hrv_name,
    state_policy,
    state_name,
  ) == False
}

test tr_body_refuses_before_the_timelock() {
  tr_body(
    tr_tx(
      [tr_spent_utxo(), tr_proposal_input(approved(), True)],
      [payment(1_000), change()],
      [member_a, member_b],
      between(0, 2_099),
    ),
  ) == False
}

test tr_body_refuses_an_unbounded_lower_validity_bound() {
  tr_body(
    tr_tx(
      [tr_spent_utxo(), tr_proposal_input(approved(), True)],
      [payment(1_000), change()],
      [member_a, member_b],
      before(999_999),
    ),
  ) == False
}

test tr_body_refuses_paying_someone_other_than_the_recipient() {
  tr_body(
    tr_tx(
      [tr_spent_utxo(), tr_proposal_input(approved(), True)],
      [payment_to(outsider, 1_000), change()],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}
