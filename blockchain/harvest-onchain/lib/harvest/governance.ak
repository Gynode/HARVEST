//// Governance lifecycle rules for the HARVEST DAO.
////
//// Specification: `proposal_manager.py` for the lifecycle only (settled in
//// `onchain_design.md` §B). Vote parameters and weighting are in `voting.ak`,
//// which this module calls.
////
//// The state machine, as a proposal UTxO threaded by a state NFT:
////
////   Submitted --review--> UnderReview --start--> Voting --finalize--> Passed | Rejected
////                                                         \--cancel--> Cancelled
////   Passed --execute (after the timelock)--> Executed
////
//// Every transition here spends and recreates the proposal UTxO. That means
//// **one vote per block, per proposal** — two votes in one block conflict and
//// one fails. It is tolerable at this electorate size and is the reason the
//// Merkle-root tally in `onchain_design.md` §1 exists as the migration path.
////
//// ## Fail closed, never open
////
//// The Python specification has degenerate cases that quietly pass: a zero
//// quorum, a zero supply, an approval threshold reached with no support. A bug
//// run over `voting.ak` found six defects of exactly this shape. The rules here
//// are written the same way and tested the same way: **the safe behaviour is
//// asserted first**. A malformed configuration (an empty Node Handler set, a
//// threshold of zero, a negative power, an empty snapshot, a zero timelock)
//// must make the transition invalid, not vacuously true.
////
//// ## Two limits stated rather than hidden
////
//// 1. **Creation trusts the snapshot map it is given.** `creation_is_valid`
////    checks the snapshot's shape (non-empty, non-negative, positive total),
////    not its truth. `onchain_design.md` §3 says a small in-datum map needs no
////    proof, but that is only true if someone checks the map against ledger
////    history; the proposer is the one who supplies it, so without an
////    epoch-boundary snapshot oracle or a Node Handler attestation, a proposer
////    can inflate their own power. This is an open design issue, not a solved
////    one, and it is why `validators/governance.ak` does not yet accept
////    creation transactions.
//// 2. **Validator bodies are not exercised here.** As with `lock.ak`, these are
////    pure functions; the shell that feeds them a `ScriptContext` is
////    type-checked only until a context-level test exists.

use aiken/collection/dict
use aiken/collection/list
use aiken/crypto.{ScriptHash, VerificationKeyHash}
use aiken/interval.{Finite, Interval, after, before, between, everything}
use cardano/address.{Address, from_script, from_verification_key}
use cardano/assets.{AssetName, PolicyId, Value, from_asset, quantity_of, zero}
use cardano/transaction.{
  Datum, InlineDatum, Input, Output, OutputReference, Transaction, find_input,
}
use harvest/types
use harvest/voting

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------

/// Whether the validator's configuration is usable.
///
/// All three guards are load-bearing:
///
///   - an empty Node Handler set makes the Python's majority arithmetic
///     `len // 2 + 1` equal to 1, so a single reviewer would be a majority of
///     a set that does not exist;
///   - a threshold above the set size can never be reached, and a zero or
///     negative threshold is reached by nobody — both would freeze or open
///     review;
///   - a non-positive execution delay removes the timelock, which is the point
///     of `Passed` not being `Executed`.
pub fn configuration_is_sane(
  node_handlers: List<VerificationKeyHash>,
  review_threshold: Int,
  execution_delay_ms: Int,
) -> Bool {
  !list.is_empty(node_handlers) && review_threshold > 0 && review_threshold <= list.length(
    node_handlers,
  ) && execution_delay_ms > 0
}

// ---------------------------------------------------------------------------
// Preservation helpers
//
// Aiken compares enums structurally, but record fields are compared one by one
// here so each transition is explicit about what may change.
// ---------------------------------------------------------------------------

fn same_optional_int(a: Option<Int>, b: Option<Int>) -> Bool {
  when (a, b) is {
    (None, None) -> True
    (Some(x), Some(y)) -> x == y
    _ -> False
  }
}

fn same_parameters(a: types.VotingParameters, b: types.VotingParameters) -> Bool {
  a.voting_type == b.voting_type && a.quorum_percent == b.quorum_percent && a.approval_percent == b.approval_percent && a.voting_duration_ms == b.voting_duration_ms && a.quadratic_scaling_percent == b.quadratic_scaling_percent && same_optional_int(
    a.max_vote_weight,
    b.max_vote_weight,
  )
}

fn same_funding(a: Option<types.Funding>, b: Option<types.Funding>) -> Bool {
  when (a, b) is {
    (None, None) -> True
    (Some(x), Some(y)) -> x.amount == y.amount && x.recipient == y.recipient
    _ -> False
  }
}

/// Whether the committed parameter change is unchanged.
///
/// A lifecycle transition must not be able to swap the values a
/// `ParameterChange` proposal was voted on — that would turn the vote into an
/// approval of whatever the executor later substituted.
fn same_config(
  a: Option<types.ConfigDatum>,
  b: Option<types.ConfigDatum>,
) -> Bool {
  when (a, b) is {
    (None, None) -> True
    (Some(x), Some(y)) -> x.voting_supply == y.voting_supply
    _ -> False
  }
}

/// Whether every snapshot entry is byte-for-byte unchanged.
///
/// A vote must not be able to move the goalposts it is measured against.
fn snapshot_preserved(a: types.Snapshot, b: types.Snapshot) -> Bool {
  dict.size(a.powers) == dict.size(b.powers) && dict.foldl(
    a.powers,
    True,
    fn(key, power, acc) {
      acc && when dict.get(b.powers, key) is {
        Some(other) ->
          other.own == power.own && other.delegated_in == power.delegated_in
        None -> False
      }
    },
  )
}

pub fn same_tally(a: types.Tally, b: types.Tally) -> Bool {
  a.yes == b.yes && a.no == b.no && a.abstain == b.abstain
}

fn same_times(a: types.ProposalDatum, b: types.ProposalDatum) -> Bool {
  same_optional_int(a.voting_start_ms, b.voting_start_ms) && same_optional_int(
    a.voting_end_ms,
    b.voting_end_ms,
  ) && same_optional_int(a.execution_time_ms, b.execution_time_ms)
}

fn same_reviews(a: types.ProposalDatum, b: types.ProposalDatum) -> Bool {
  a.review_approvals == b.review_approvals && a.review_rejections == b.review_rejections && a.reviewers == b.reviewers
}

fn same_voters(a: types.ProposalDatum, b: types.ProposalDatum) -> Bool {
  a.voters == b.voters
}

/// The fields no lifecycle transition may ever change.
pub fn preserves_core(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
) -> Bool {
  new.id == old.id && new.proposer == old.proposer && new.proposal_type == old.proposal_type && new.metadata_hash == old.metadata_hash && same_parameters(
    old.parameters,
    new.parameters,
  ) && snapshot_preserved(old.snapshot, new.snapshot) && same_funding(
    old.funding,
    new.funding,
  ) && same_config(old.parameter_change, new.parameter_change)
}

// ---------------------------------------------------------------------------
// Creation
// ---------------------------------------------------------------------------

/// Whether a datum is a well-formed proposal at birth.
///
/// **This checks shape, not snapshot truth** — see the module header. It is the
/// rule the (unwritten) state-NFT minting policy will enforce on the creation
/// transaction; the spend validator does not accept creation transactions yet.
pub fn creation_is_valid(proposal: types.ProposalDatum) -> Bool {
  proposal.id > 0 && proposal.status == types.Submitted && proposal.metadata_hash != #"" && proposal.tally.yes == 0 && proposal.tally.no == 0 && proposal.tally.abstain == 0 && list.is_empty(
    proposal.voters,
  ) && list.is_empty(proposal.reviewers) && proposal.review_approvals == 0 && proposal.review_rejections == 0 && same_optional_int(
    proposal.voting_start_ms,
    None,
  ) && same_optional_int(proposal.voting_end_ms, None) && same_optional_int(
    proposal.execution_time_ms,
    None,
  ) && proposal.parameters.voting_duration_ms > 0 && proposal.parameters.quorum_percent > 0 && proposal.parameters.quorum_percent <= 100 && proposal.parameters.approval_percent > 0 && proposal.parameters.approval_percent <= 100 && snapshot_is_sane(
    proposal.snapshot,
  ) && when proposal.proposal_type is {
    types.FundingRequest ->
      when proposal.funding is {
        Some(funding) -> funding.amount > 0 && funding.recipient != #""
        None -> False
      }
    _ ->
      when proposal.funding is {
        None -> True
        Some(_) -> False
      }
  } && parameter_change_is_well_formed(proposal)
}

/// A `parameter_change` proposal must commit the exact config it asks for, and
/// no other proposal type may carry one.
///
/// The parameter validator compares the replacement datum to this commitment,
/// so a missing or degenerate value here is not a formality: a zero
/// `voting_supply` would make every later quorum check fail and freeze voting,
/// and a `Some` value on any other proposal type would give that proposal a
/// parameter-change power it was never described as having. Both fail closed.
fn parameter_change_is_well_formed(proposal: types.ProposalDatum) -> Bool {
  when (proposal.proposal_type, proposal.parameter_change) is {
    (types.ParameterChange, Some(config)) -> config.voting_supply > 0
    (types.ParameterChange, None) -> False
    (_, None) -> True
    (_, Some(_)) -> False
  }
}

/// A snapshot is usable when it has at least one entry, no negative power and a
/// positive total.
///
/// An empty snapshot would make the proposal unpassable (quorum cannot be
/// reached) and a negative entry would let a "vote" decrement a tally. Both fail
/// closed rather than quietly produce a proposal nobody can act on.
pub fn snapshot_is_sane(snapshot: types.Snapshot) -> Bool {
  !dict.is_empty(snapshot.powers) && dict.foldl(
    snapshot.powers,
    0,
    fn(_key, power, sum) { sum + power.own + power.delegated_in },
  ) > 0 && dict.foldl(
    snapshot.powers,
    True,
    fn(_key, power, ok) { ok && power.own >= 0 && power.delegated_in >= 0 },
  )
}

// ---------------------------------------------------------------------------
// Node Handler review
// ---------------------------------------------------------------------------

/// A review moves Submitted/UnderReview forward, one handler at a time.
///
/// A majority of rejections rejects the proposal outright; a majority of
/// approvals does not start voting by itself — that is a separate transition,
/// so the snapshot and voting window are set deliberately rather than as a side
/// effect of the last review.
pub fn review_is_valid(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
  reviewer: VerificationKeyHash,
  approve: Bool,
  node_handlers: List<VerificationKeyHash>,
  review_threshold: Int,
) -> Bool {
  configuration_is_sane(node_handlers, review_threshold, 1) && (
    old.status == types.Submitted || old.status == types.UnderReview
  ) && list.has(node_handlers, reviewer) && !list.has(old.reviewers, reviewer) && preserves_core(
    old,
    new,
  ) && same_tally(old.tally, new.tally) && same_times(old, new) && same_voters(
    old,
    new,
  ) && // `list.push` prepends in this stdlib; reviewers are recorded in the order
  // they reviewed, so the new credential goes at the end.
  new.reviewers == list.concat(old.reviewers, [reviewer]) && new.review_approvals == old.review_approvals + if approve {
    1
  } else {
    0
  } && new.review_rejections == old.review_rejections + if approve {
    0
  } else {
    1
  } && new.status == if new.review_rejections >= review_threshold {
    types.Rejected
  } else {
    types.UnderReview
  }
}

// ---------------------------------------------------------------------------
// Start voting
// ---------------------------------------------------------------------------

/// Move a reviewed proposal into its voting window.
///
/// `now_ms` is the transaction's lower validity bound. Starting at the lower
/// bound rather than at a time in the redeemer means the window cannot be moved
/// by the transaction's builder after the fact.
pub fn start_voting_is_valid(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
  node_handlers: List<VerificationKeyHash>,
  review_threshold: Int,
  now_ms: Int,
) -> Bool {
  configuration_is_sane(node_handlers, review_threshold, 1) && (
    old.status == types.Submitted || old.status == types.UnderReview
  ) && old.review_approvals >= review_threshold && old.review_rejections < review_threshold && old.parameters.voting_duration_ms > 0 && now_ms >= 0 && preserves_core(
    old,
    new,
  ) && same_tally(old.tally, new.tally) && same_reviews(old, new) && same_voters(
    old,
    new,
  ) && new.status == types.Voting && new.voting_start_ms == Some(now_ms) && new.voting_end_ms == Some(
    now_ms + old.parameters.voting_duration_ms,
  ) && new.execution_time_ms == None
}

// ---------------------------------------------------------------------------
// Voting
// ---------------------------------------------------------------------------

/// The weight this voter casts, or `None` when they cannot vote.
///
/// Power comes from the frozen snapshot, never from a balance: the whole point
/// of `onchain_design.md` §3 is that a transfer after creation cannot change a
/// vote. An entry with no positive power, and a weighting rule that produces
/// zero, both return `None` — a zero-weight spend would only burn fees and
/// bloat `voters`.
pub fn vote_weight(
  old: types.ProposalDatum,
  voter: VerificationKeyHash,
) -> Option<Int> {
  when dict.get(old.snapshot.powers, voter) is {
    Some(power) -> {
      let raw = power.own + power.delegated_in
      if raw <= 0 {
        None
      } else {
        let weight = voting.effective_voting_power(raw, old.parameters)
        if weight <= 0 {
          None
        } else {
          Some(weight)
        }
      }
    }
    None -> None
  }
}

/// A vote must be inside the window, from a snapshot voter, cast once, with the
/// tally and voter list updated by exactly this vote and nothing else.
///
/// The validity interval is passed as finite bounds by the validator; a whole
/// interval inside `[voting_start, voting_end]` is required, so a transaction
/// built to become valid after the window cannot vote by waiting.
pub fn vote_is_valid(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
  voter: VerificationKeyHash,
  choice: types.VoteChoice,
  lower_ms: Int,
  upper_ms: Int,
) -> Bool {
  old.status == types.Voting && when
    (old.voting_start_ms, old.voting_end_ms)
  is {
    (Some(start), Some(end)) ->
      lower_ms <= upper_ms && start <= lower_ms && upper_ms <= end
    _ -> False
  } && !list.has(old.voters, voter) && preserves_core(old, new) && new.status == types.Voting && same_times(
    old,
    new,
  ) && same_reviews(old, new) && new.voters == list.concat(old.voters, [voter]) && when
    vote_weight(old, voter)
  is {
    Some(weight) ->
      same_tally(new.tally, voting.add_vote(old.tally, choice, weight))
    None -> False
  }
}

// ---------------------------------------------------------------------------
// Finalize
// ---------------------------------------------------------------------------

/// Close the vote and record the result.
///
/// `voting_supply` comes from the governance config, not from the proposal:
/// the proposer controls the datum and must never control the denominator their
/// own proposal is measured against. The caller passes it from the config
/// reference input; a zero or negative value fails closed.
///
/// Finalizing is only valid strictly after `voting_end_ms` (the Python's
/// `current_time <= voting_end` refusal), so a result cannot be recorded early.
pub fn finalize_is_valid(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
  voting_supply: Int,
  lower_ms: Int,
  execution_delay_ms: Int,
) -> Bool {
  old.status == types.Voting && voting_supply > 0 && execution_delay_ms > 0 && when
    old.voting_end_ms
  is {
    Some(end) -> lower_ms > end
    None -> False
  } && preserves_core(old, new) && same_tally(old.tally, new.tally) && same_reviews(
    old,
    new,
  ) && same_voters(old, new) && when
    voting.is_passed(old.tally, old.parameters, voting_supply)
  is {
    True ->
      new.status == types.Passed && when old.voting_end_ms is {
        Some(end) -> new.execution_time_ms == Some(end + execution_delay_ms)
        None -> False
      }
    False -> new.status == types.Rejected && new.execution_time_ms == None
  }
}

// ---------------------------------------------------------------------------
// Cancel and execute
// ---------------------------------------------------------------------------

/// The proposer may withdraw their proposal until the voting window closes.
///
/// After that the result is what it is; cancellation would be a way to avoid a
/// recorded rejection. The proposer must sign: the datum names them, but a
/// datum is data until a signatory check makes it an authorisation.
pub fn cancel_is_valid(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
  signatories: List<VerificationKeyHash>,
  lower_ms: Int,
) -> Bool {
  (
    old.status == types.Submitted || old.status == types.UnderReview || old.status == types.Voting
  ) && list.has(signatories, old.proposer) && if old.status == types.Voting {
    when old.voting_end_ms is {
      Some(end) -> lower_ms <= end
      None -> False
    }
  } else {
    True
  } && preserves_core(old, new) && same_tally(old.tally, new.tally) && same_reviews(
    old,
    new,
  ) && same_voters(old, new) && same_times(old, new) && new.status == types.Cancelled
}

/// Mark a passed proposal executed after its timelock.
///
/// The treasury validator will run in the same transaction and check the spend
/// itself. This transition only moves the proposal's state; it must not be
/// possible before `execution_time_ms`, which is what makes the timelock real.
pub fn execute_is_valid(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
  lower_ms: Int,
) -> Bool {
  old.status == types.Passed && when old.execution_time_ms is {
    Some(at) -> lower_ms >= at
    None -> False
  } && preserves_core(old, new) && same_tally(old.tally, new.tally) && same_reviews(
    old,
    new,
  ) && same_voters(old, new) && same_times(old, new) && new.status == types.Executed
}

// ---------------------------------------------------------------------------
// The spend validator's whole body, extracted so `aiken check` runs it
// ---------------------------------------------------------------------------
//
// Added 2026-12-25 (M0 of `NETWORK-PLAN.md`). `validators/governance.ak` used
// to hold these lines inline and they were only type-checked. They live here
// now, and the tests below execute them against a constructed `Transaction` —
// datum decode, the state-NFT continuation lookup, the address pin, the
// signatory checks, the validity bounds and the config reference-input read.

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

/// `voting_supply` from the governance config reference input, or `None` when
/// it is missing or does not decode. The validator used to abort on both; the
/// result is the same failed transaction, and `None` is testable.
fn config_voting_supply(
  tx: Transaction,
  config_policy: PolicyId,
  config_name: AssetName,
) -> Option<Int> {
  when
    list.find(
      tx.reference_inputs,
      fn(input) {
        quantity_of(input.output.value, config_policy, config_name) == 1
      },
    )
  is {
    Some(config_input) ->
      when config_input.output.datum is {
        InlineDatum(datum_data) -> {
          expect config: types.ConfigDatum = datum_data
          Some(config.voting_supply)
        }
        _ -> None
      }
    None -> None
  }
}

pub fn governance_spend_is_valid(
  datum: Option<Data>,
  redeemer: types.GovernanceAction,
  own_ref: OutputReference,
  tx: Transaction,
  node_handlers: List<VerificationKeyHash>,
  review_threshold: Int,
  execution_delay_ms: Int,
  state_nft_policy: PolicyId,
  state_nft_name: AssetName,
  config_policy: PolicyId,
  config_name: AssetName,
) -> Bool {
  when (datum, find_input(tx.inputs, own_ref)) is {
    (Some(raw_datum), Some(spent_input)) -> {
      expect old: types.ProposalDatum = raw_datum
      when
        list.find(
          tx.outputs,
          fn(output) {
            quantity_of(output.value, state_nft_policy, state_nft_name) == 1 && output.address == spent_input.output.address
          },
        )
      is {
        Some(continuing) ->
          when continuing.datum is {
            InlineDatum(new_datum) -> {
              expect new: types.ProposalDatum = new_datum
              configuration_is_sane(
                node_handlers,
                review_threshold,
                execution_delay_ms,
              ) && when redeemer is {
                types.Review { reviewer, approve } ->
                  list.has(tx.extra_signatories, reviewer) && review_is_valid(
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
                      start_voting_is_valid(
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
                      vote_is_valid(old, new, voter, choice, lower_ms, upper_ms)
                    _ -> False
                  }
                types.Finalize ->
                  when
                    (
                      finite_lower_bound(tx),
                      config_voting_supply(tx, config_policy, config_name),
                    )
                  is {
                    (Some(lower_ms), Some(supply)) ->
                      finalize_is_valid(
                        old,
                        new,
                        supply,
                        lower_ms,
                        execution_delay_ms,
                      )
                    _ -> False
                  }
                types.Cancel ->
                  when finite_lower_bound(tx) is {
                    Some(lower_ms) ->
                      cancel_is_valid(old, new, tx.extra_signatories, lower_ms)
                    None -> False
                  }
                types.Execute ->
                  when finite_lower_bound(tx) is {
                    Some(lower_ms) -> execute_is_valid(old, new, lower_ms)
                    None -> False
                  }
              }
            }
            _ -> False
          }
        None -> False
      }
    }
    _ -> False
  }
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------
//
// **Every datum here is built by a helper function, never by record spread
// inside a `test` body.** With Aiken 1.1.23, a spread such as
// `types.ProposalDatum { ..base(), status: ... }` written directly in a test
// makes `aiken check` exit 1 with no diagnostic at all; the same spread inside
// a normal function is fine. That compiler trap is why `base()`, `reviewing()`
// and friends are functions and why the variants below are too.

const proposer = #"11111111111111111111111111111111111111111111111111111111"

const handler_a = #"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

const handler_b = #"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

const handler_c = #"cccccccccccccccccccccccccccccccccccccccccccccccccccccccc"

const voter_a = #"d1111111111111111111111111111111111111111111111111111111"

const voter_b = #"d2222222222222222222222222222222222222222222222222222222"

const stranger = #"ffffffffffffffffffffffffffffffffffffffffffffffffffffffff"

fn handlers() -> List<VerificationKeyHash> {
  [handler_a, handler_b, handler_c]
}

fn parameters() -> types.VotingParameters {
  types.VotingParameters {
    voting_type: types.SimpleMajority,
    quorum_percent: 5,
    approval_percent: 51,
    voting_duration_ms: 1_000,
    quadratic_scaling_percent: 100,
    max_vote_weight: None,
  }
}

fn snapshot() -> types.Snapshot {
  types.Snapshot {
    powers: dict.insert(
      dict.singleton(voter_a, types.VotingPower { own: 1_000, delegated_in: 0 }),
      voter_b,
      types.VotingPower { own: 500, delegated_in: 100 },
    ),
  }
}

fn zero_snapshot() -> types.Snapshot {
  types.Snapshot {
    powers: dict.singleton(
      stranger,
      types.VotingPower { own: 0, delegated_in: 0 },
    ),
  }
}

fn base() -> types.ProposalDatum {
  types.ProposalDatum {
    id: 1,
    proposer,
    proposal_type: types.General,
    status: types.Submitted,
    metadata_hash: #"aa",
    parameters: parameters(),
    snapshot: snapshot(),
    tally: types.Tally { yes: 0, no: 0, abstain: 0 },
    voters: [],
    reviewers: [],
    review_approvals: 0,
    review_rejections: 0,
    voting_start_ms: None,
    voting_end_ms: None,
    execution_time_ms: None,
    funding: None,
    parameter_change: None,
  }
}

fn reviewing() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    status: types.UnderReview,
    reviewers: [handler_a],
    review_approvals: 1,
  }
}

fn reviewed() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    status: types.UnderReview,
    reviewers: [handler_a, handler_b],
    review_approvals: 2,
  }
}

fn voting() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    status: types.Voting,
    reviewers: [handler_a, handler_b],
    review_approvals: 2,
    voting_start_ms: Some(1_000),
    voting_end_ms: Some(2_000),
  }
}

fn closed() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 60, no: 40, abstain: 0 },
  }
}

fn passed() -> types.ProposalDatum {
  types.ProposalDatum {
    ..closed(),
    status: types.Passed,
    execution_time_ms: Some(2_000 + 100),
  }
}

// --- Creation variants ------------------------------------------------------

fn created_with(params: types.VotingParameters) -> types.ProposalDatum {
  types.ProposalDatum { ..base(), parameters: params }
}

fn created_as_voting() -> types.ProposalDatum {
  types.ProposalDatum { ..base(), status: types.Voting }
}

fn created_with_snapshot(powers: types.Snapshot) -> types.ProposalDatum {
  types.ProposalDatum { ..base(), snapshot: powers }
}

fn empty_power_snapshot() -> types.Snapshot {
  types.Snapshot {
    powers: dict.singleton(
      voter_a,
      types.VotingPower { own: 0, delegated_in: 0 },
    ),
  }
}

fn negative_power_snapshot() -> types.Snapshot {
  types.Snapshot {
    powers: dict.singleton(
      stranger,
      types.VotingPower { own: -1, delegated_in: 5 },
    ),
  }
}

fn bare_funding_request() -> types.ProposalDatum {
  types.ProposalDatum { ..base(), proposal_type: types.FundingRequest }
}

fn general_with_funding() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    funding: Some(types.Funding { amount: 10, recipient: #"11" }),
  }
}

fn funded_request() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    proposal_type: types.FundingRequest,
    funding: Some(types.Funding { amount: 10, recipient: #"11" }),
  }
}

fn parameter_change_request() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    proposal_type: types.ParameterChange,
    parameter_change: Some(types.ConfigDatum { voting_supply: 110_000_000 }),
  }
}

fn parameter_change_request_without_a_value() -> types.ProposalDatum {
  types.ProposalDatum { ..base(), proposal_type: types.ParameterChange }
}

fn general_with_a_parameter_change() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    parameter_change: Some(types.ConfigDatum { voting_supply: 110_000_000 }),
  }
}

fn zero_supply_change() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    proposal_type: types.ParameterChange,
    parameter_change: Some(types.ConfigDatum { voting_supply: 0 }),
  }
}

fn zero_duration() -> types.VotingParameters {
  types.VotingParameters { ..parameters(), voting_duration_ms: 0 }
}

fn zero_quorum() -> types.VotingParameters {
  types.VotingParameters { ..parameters(), quorum_percent: 0 }
}

fn zero_approval() -> types.VotingParameters {
  types.VotingParameters { ..parameters(), approval_percent: 0 }
}

// --- Review variants --------------------------------------------------------

fn reviewed_by_stranger() -> types.ProposalDatum {
  types.ProposalDatum { ..reviewing(), reviewers: [stranger] }
}

fn reviewed_twice() -> types.ProposalDatum {
  types.ProposalDatum {
    ..reviewing(),
    reviewers: [handler_a, handler_a],
    review_approvals: 2,
  }
}

fn review_with_inflated_snapshot() -> types.ProposalDatum {
  types.ProposalDatum {
    ..reviewing(),
    snapshot: types.Snapshot {
      powers: dict.singleton(
        voter_a,
        types.VotingPower { own: 1_000_000, delegated_in: 0 },
      ),
    },
  }
}

fn rejected_once() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    status: types.UnderReview,
    reviewers: [handler_a],
    review_rejections: 1,
  }
}

fn rejected_twice() -> types.ProposalDatum {
  types.ProposalDatum {
    ..base(),
    status: types.Rejected,
    reviewers: [handler_a, handler_b],
    review_rejections: 2,
  }
}

fn start_from_one_approval() -> types.ProposalDatum {
  types.ProposalDatum {
    ..reviewing(),
    status: types.Voting,
    voting_start_ms: Some(10),
    voting_end_ms: Some(1_010),
  }
}

fn started_from_reviewed() -> types.ProposalDatum {
  types.ProposalDatum {
    ..reviewed(),
    status: types.Voting,
    voting_start_ms: Some(10),
    voting_end_ms: Some(1_010),
  }
}

fn reviewed_zero_duration() -> types.ProposalDatum {
  types.ProposalDatum { ..reviewed(), parameters: zero_duration() }
}

fn started_zero_duration() -> types.ProposalDatum {
  types.ProposalDatum {
    ..reviewed_zero_duration(),
    status: types.Voting,
    voting_start_ms: Some(10),
    voting_end_ms: Some(10),
  }
}

// --- Vote variants ----------------------------------------------------------

fn voted_by_a() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 1_000, no: 0, abstain: 0 },
    voters: [voter_a],
  }
}

fn voted_by_b_forged() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 601, no: 0, abstain: 0 },
    voters: [voter_b],
  }
}

fn voted_by_b_exactly() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 600, no: 0, abstain: 0 },
    voters: [voter_b],
  }
}

fn voted_by_stranger() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 1_000, no: 0, abstain: 0 },
    voters: [stranger],
  }
}

fn double_voted_by_a() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 2_000, no: 0, abstain: 0 },
    voters: [voter_a, voter_a],
  }
}

fn voting_with_zero_power() -> types.ProposalDatum {
  types.ProposalDatum { ..voting(), snapshot: zero_snapshot() }
}

fn voted_with_zero_power() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    snapshot: zero_snapshot(),
    voters: [stranger],
  }
}

fn voted_with_changed_parameters() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    parameters: zero_quorum(),
    tally: types.Tally { yes: 1_000, no: 0, abstain: 0 },
    voters: [voter_a],
  }
}

// --- Finalize variants ------------------------------------------------------

fn barely_closed() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 100, no: 0, abstain: 0 },
  }
}

fn barely_closed_rejected() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 100, no: 0, abstain: 0 },
    status: types.Rejected,
    execution_time_ms: None,
  }
}

fn barely_closed_passed() -> types.ProposalDatum {
  types.ProposalDatum {
    ..voting(),
    tally: types.Tally { yes: 100, no: 0, abstain: 0 },
    status: types.Passed,
    execution_time_ms: Some(2_100),
  }
}

fn finalized_forged() -> types.ProposalDatum {
  types.ProposalDatum {
    ..closed(),
    tally: types.Tally { yes: 100, no: 0, abstain: 0 },
    status: types.Passed,
    execution_time_ms: Some(2_100),
  }
}

// --- Cancel / execute variants ---------------------------------------------

fn cancelled_from_voting() -> types.ProposalDatum {
  types.ProposalDatum { ..voting(), status: types.Cancelled }
}

fn cancelled_from_passed() -> types.ProposalDatum {
  types.ProposalDatum { ..passed(), status: types.Cancelled }
}

fn executed_from_passed() -> types.ProposalDatum {
  types.ProposalDatum { ..passed(), status: types.Executed }
}

fn executed_from_voting() -> types.ProposalDatum {
  types.ProposalDatum { ..voting(), status: types.Executed }
}

fn passed_parameter_change() -> types.ProposalDatum {
  types.ProposalDatum {
    ..passed(),
    proposal_type: types.ParameterChange,
    parameter_change: Some(types.ConfigDatum { voting_supply: 110_000_000 }),
  }
}

fn executed_parameter_change() -> types.ProposalDatum {
  types.ProposalDatum { ..passed_parameter_change(), status: types.Executed }
}

fn executed_parameter_change_with_swapped_value() -> types.ProposalDatum {
  types.ProposalDatum {
    ..executed_parameter_change(),
    parameter_change: Some(types.ConfigDatum { voting_supply: 1 }),
  }
}

// --- Creation ---------------------------------------------------------------

test a_well_formed_proposal_is_created() {
  creation_is_valid(base())
}

test a_proposal_cannot_be_created_mid_lifecycle() {
  creation_is_valid(created_as_voting()) == False
}

test creation_rejects_an_empty_snapshot() {
  creation_is_valid(created_with_snapshot(empty_power_snapshot())) == False
}

test creation_rejects_negative_power() {
  creation_is_valid(created_with_snapshot(negative_power_snapshot())) == False
}

test creation_rejects_a_funding_request_without_funding() {
  creation_is_valid(bare_funding_request()) == False
}

test creation_rejects_funding_on_another_type() {
  creation_is_valid(general_with_funding()) == False
}

test creation_accepts_a_funding_request_with_a_positive_amount() {
  creation_is_valid(funded_request())
}

test creation_rejects_degenerate_voting_parameters() {
  creation_is_valid(created_with(zero_duration())) == False && creation_is_valid(
    created_with(zero_quorum()),
  ) == False && creation_is_valid(created_with(zero_approval())) == False
}

test creation_accepts_a_parameter_change_committing_its_value() {
  creation_is_valid(parameter_change_request())
}

test creation_rejects_a_parameter_change_without_a_value() {
  // Without a committed value the proposal would authorise nothing specific,
  // which is the opposite of what the parameter validator needs.
  creation_is_valid(parameter_change_request_without_a_value()) == False
}

test creation_rejects_a_zero_supply_parameter_change() {
  creation_is_valid(zero_supply_change()) == False
}

test creation_rejects_a_parameter_change_on_another_type() {
  creation_is_valid(general_with_a_parameter_change()) == False
}

// --- Review -----------------------------------------------------------------

test a_node_handler_review_is_accepted_once() {
  review_is_valid(base(), reviewing(), handler_a, True, handlers(), 2)
}

test a_non_handler_cannot_review() {
  review_is_valid(base(), reviewed_by_stranger(), stranger, True, handlers(), 2) == False
}

test the_same_handler_cannot_review_twice() {
  review_is_valid(reviewing(), reviewed_twice(), handler_a, True, handlers(), 2) == False
}

test a_majority_of_rejections_rejects_the_proposal() {
  review_is_valid(base(), rejected_once(), handler_a, False, handlers(), 2) && review_is_valid(
    rejected_once(),
    rejected_twice(),
    handler_b,
    False,
    handlers(),
    2,
  )
}

test a_review_cannot_change_the_snapshot() {
  review_is_valid(
    base(),
    review_with_inflated_snapshot(),
    handler_a,
    True,
    handlers(),
    2,
  ) == False
}

// --- Start voting -----------------------------------------------------------

test voting_starts_only_after_the_review_threshold() {
  // Only one approval so far.
  start_voting_is_valid(
    reviewing(),
    start_from_one_approval(),
    handlers(),
    2,
    10,
  ) == False
}

test voting_starts_with_the_window_set_from_the_validity_bound() {
  start_voting_is_valid(reviewed(), started_from_reviewed(), handlers(), 2, 10)
}

test starting_voting_with_a_zero_duration_fails_closed() {
  start_voting_is_valid(
    reviewed_zero_duration(),
    started_zero_duration(),
    handlers(),
    2,
    10,
  ) == False
}

// --- Voting -----------------------------------------------------------------

test a_snapshot_voter_can_vote_inside_the_window() {
  vote_is_valid(voting(), voted_by_a(), voter_a, types.Yes, 1_200, 1_300)
}

test a_vote_outside_the_window_fails() {
  vote_is_valid(voting(), voted_by_a(), voter_a, types.Yes, 900, 1_100) == False && vote_is_valid(
    voting(),
    voted_by_a(),
    voter_a,
    types.Yes,
    1_900,
    2_100,
  ) == False
}

test a_non_snapshot_voter_cannot_vote() {
  vote_is_valid(
    voting(),
    voted_by_stranger(),
    stranger,
    types.Yes,
    1_200,
    1_300,
  ) == False
}

test a_voter_cannot_vote_twice() {
  vote_is_valid(
    voted_by_a(),
    double_voted_by_a(),
    voter_a,
    types.Yes,
    1_200,
    1_300,
  ) == False
}

test a_vote_must_update_the_tally_by_exactly_its_weight() {
  // voter_b's raw power is 600, so 601 is a forged tally.
  vote_is_valid(voting(), voted_by_b_forged(), voter_b, types.Yes, 1_200, 1_300) == False
}

test delegation_is_read_from_the_snapshot_not_a_live_balance() {
  // voter_b's 600 is own 500 + delegated_in 100, so the vote is 600.
  vote_is_valid(
    voting(),
    voted_by_b_exactly(),
    voter_b,
    types.Yes,
    1_200,
    1_300,
  )
}

test a_zero_power_entry_cannot_vote() {
  vote_is_valid(
    voting_with_zero_power(),
    voted_with_zero_power(),
    stranger,
    types.Yes,
    1_200,
    1_300,
  ) == False
}

test a_vote_cannot_change_the_proposal_parameters() {
  vote_is_valid(
    voting(),
    voted_with_changed_parameters(),
    voter_a,
    types.Yes,
    1_200,
    1_300,
  ) == False
}

// --- Finalize ---------------------------------------------------------------

test a_passing_proposal_becomes_passed_with_the_timelock() {
  finalize_is_valid(closed(), passed(), 1_000, 2_001, 100)
}

test finalize_before_the_window_ends_fails_closed() {
  finalize_is_valid(closed(), passed(), 1_000, 2_000, 100) == False
}

test a_zero_voting_supply_cannot_finalize() {
  // With no denominator, quorum has no meaning; voting.is_passed fails closed
  // and the proposal must be rejected, never passed.
  finalize_is_valid(closed(), barely_closed_passed(), 0, 2_001, 100) == False
}

test a_proposal_without_quorum_is_rejected() {
  // voting_supply 100_000, quorum 5% = 5_000; only 100 was cast.
  finalize_is_valid(
    barely_closed(),
    barely_closed_rejected(),
    100_000,
    2_001,
    100,
  ) && finalize_is_valid(
    barely_closed(),
    barely_closed_passed(),
    100_000,
    2_001,
    100,
  ) == False
}

test finalize_cannot_change_the_tally() {
  finalize_is_valid(closed(), finalized_forged(), 1_000, 2_001, 100) == False
}

// --- Cancel and execute -----------------------------------------------------

test the_proposer_can_cancel_before_the_window_closes() {
  cancel_is_valid(voting(), cancelled_from_voting(), [proposer], 1_900)
}

test cancellation_after_the_window_closes_fails() {
  cancel_is_valid(voting(), cancelled_from_voting(), [proposer], 2_001) == False
}

test a_non_proposer_cannot_cancel() {
  cancel_is_valid(voting(), cancelled_from_voting(), [stranger], 1_500) == False
}

test a_passed_proposal_cannot_be_cancelled() {
  cancel_is_valid(passed(), cancelled_from_passed(), [proposer], 2_500) == False
}

test execution_waits_for_the_timelock() {
  execute_is_valid(passed(), executed_from_passed(), 2_100) && execute_is_valid(
    passed(),
    executed_from_passed(),
    2_099,
  ) == False
}

test an_unpassed_proposal_cannot_be_executed() {
  execute_is_valid(voting(), executed_from_voting(), 9_999) == False
}

test executing_a_parameter_change_preserves_the_committed_value() {
  execute_is_valid(
    passed_parameter_change(),
    executed_parameter_change(),
    2_100,
  )
}

test execution_cannot_swap_the_committed_value() {
  // The executor must not be able to install a different supply from the one
  // the electorate voted on, even while marking the proposal Executed.
  execute_is_valid(
    passed_parameter_change(),
    executed_parameter_change_with_swapped_value(),
    2_100,
  ) == False
}

// --- Degenerate configuration ----------------------------------------------

test a_degenerate_review_configuration_fails_closed() {
  configuration_is_sane([], 1, 100) == False && configuration_is_sane(
    handlers(),
    0,
    100,
  ) == False && configuration_is_sane(handlers(), 4, 100) == False && configuration_is_sane(
    handlers(),
    2,
    0,
  ) == False && configuration_is_sane(handlers(), 2, 100)
}

// --- The extracted spend body ----------------------------------------------
// Added 2026-12-25 (M0). These run the lines `validators/governance.ak` used
// to hold inline, against a constructed Transaction.

const gov_script: ScriptHash =
  #"90909090909090909090909090909090909090909090909090909090"

const other_script: ScriptHash =
  #"91919191919191919191919191919191919191919191919191919191"

const state_policy_name: PolicyId =
  #"70707070707070707070707070707070707070707070707070707070"

const state_nft_name: AssetName = #"50524f50"

const gov_cfg_policy: PolicyId =
  #"60606060606060606060606060606060606060606060606060606060"

const gov_cfg_name: AssetName = #"636667"

const gov_own_ref: OutputReference =
  OutputReference {
    transaction_id: #"0101010101010101010101010101010101010101010101010101010101010101",
    output_index: 0,
  }

const unrelated_ref: OutputReference =
  OutputReference {
    transaction_id: #"0202020202020202020202020202020202020202020202020202020202020202",
    output_index: 0,
  }

fn gov_as_data(value: Data) -> Data {
  value
}

fn gov_output(
  address: Address,
  p: types.ProposalDatum,
  with_nft: Bool,
) -> Output {
  Output {
    address,
    value: if with_nft {
      from_asset(state_policy_name, state_nft_name, 1)
    } else {
      zero
    },
    datum: InlineDatum(p),
    reference_script: None,
  }
}

fn gov_input(
  ref: OutputReference,
  address: Address,
  p: types.ProposalDatum,
) -> Input {
  Input { output_reference: ref, output: gov_output(address, p, True) }
}

fn gov_cfg_datum(supply: Int) -> types.ConfigDatum {
  types.ConfigDatum { voting_supply: supply }
}

fn gov_config_input(supply: Int) -> Input {
  Input {
    output_reference: unrelated_ref,
    output: Output {
      address: from_script(other_script),
      value: from_asset(gov_cfg_policy, gov_cfg_name, 1),
      datum: InlineDatum(gov_cfg_datum(supply)),
      reference_script: None,
    },
  }
}

fn gov_tx(
  inputs: List<Input>,
  reference_inputs: List<Input>,
  outputs: List<Output>,
  signatories: List<VerificationKeyHash>,
  validity: Interval,
) -> Transaction {
  Transaction {
    inputs,
    reference_inputs,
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

fn gov_body(
  old: types.ProposalDatum,
  new: types.ProposalDatum,
  redeemer: types.GovernanceAction,
  tx: Transaction,
) -> Bool {
  governance_spend_is_valid(
    Some(gov_as_data(old)),
    redeemer,
    gov_own_ref,
    tx,
    handlers(),
    2,
    100,
    state_policy_name,
    state_nft_name,
    gov_cfg_policy,
    gov_cfg_name,
  )
}

fn review_tx(signatories: List<VerificationKeyHash>) -> Transaction {
  gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), base())],
    [],
    [gov_output(from_script(gov_script), reviewing(), True)],
    signatories,
    everything,
  )
}

test gov_body_accepts_a_signed_review() {
  gov_body(
    base(),
    reviewing(),
    types.Review { reviewer: handler_a, approve: True },
    review_tx([handler_a]),
  )
}

test gov_body_refuses_a_review_without_the_signature() {
  gov_body(
    base(),
    reviewing(),
    types.Review { reviewer: handler_a, approve: True },
    review_tx([]),
  ) == False
}

test gov_body_refuses_a_continuation_carried_off_the_script_address() {
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), base())],
    [],
    [gov_output(from_script(other_script), reviewing(), True)],
    [handler_a],
    everything,
  )
  gov_body(
    base(),
    reviewing(),
    types.Review { reviewer: handler_a, approve: True },
    tx,
  ) == False
}

test gov_body_refuses_a_continuation_without_the_state_nft() {
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), base())],
    [],
    [gov_output(from_script(gov_script), reviewing(), False)],
    [handler_a],
    everything,
  )
  gov_body(
    base(),
    reviewing(),
    types.Review { reviewer: handler_a, approve: True },
    tx,
  ) == False
}

test gov_body_refuses_when_the_own_input_is_not_in_the_transaction() {
  let tx = gov_tx(
    [gov_input(unrelated_ref, from_script(gov_script), base())],
    [],
    [gov_output(from_script(gov_script), reviewing(), True)],
    [handler_a],
    everything,
  )
  gov_body(
    base(),
    reviewing(),
    types.Review { reviewer: handler_a, approve: True },
    tx,
  ) == False
}

test gov_body_starts_voting_from_the_lower_validity_bound() {
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), reviewed())],
    [],
    [gov_output(from_script(gov_script), started_from_reviewed(), True)],
    [],
    after(10),
  )
  gov_body(reviewed(), started_from_reviewed(), types.StartVoting, tx)
}

test gov_body_reads_the_voting_supply_from_the_config_reference_input() {
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), closed())],
    [gov_config_input(1_000)],
    [gov_output(from_script(gov_script), passed(), True)],
    [],
    after(2_001),
  )
  gov_body(closed(), passed(), types.Finalize, tx)
}

test gov_body_refuses_to_finalize_without_a_config_reference_input() {
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), closed())],
    [],
    [gov_output(from_script(gov_script), passed(), True)],
    [],
    after(2_001),
  )
  gov_body(closed(), passed(), types.Finalize, tx) == False
}

test gov_body_refuses_an_unbounded_lower_validity_bound() {
  // `before(2_001)` has no finite lower bound; every time-dependent transition
  // must fail closed rather than assume the earliest possible time.
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), closed())],
    [gov_config_input(1_000)],
    [gov_output(from_script(gov_script), passed(), True)],
    [],
    before(2_001),
  )
  gov_body(closed(), passed(), types.Finalize, tx) == False
}

test gov_body_refuses_to_finalize_before_the_window_closes() {
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), closed())],
    [gov_config_input(1_000)],
    [gov_output(from_script(gov_script), passed(), True)],
    [],
    between(0, 2_000),
  )
  // Bounded, but the lower bound (0) is not after the window's end (2_000),
  // so the failure is the rule's, not the bound's.
  gov_body(closed(), passed(), types.Finalize, tx) == False
}

test gov_body_executes_a_passed_proposal_after_its_timelock() {
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), passed())],
    [],
    [gov_output(from_script(gov_script), executed_from_passed(), True)],
    [],
    after(2_100),
  )
  gov_body(passed(), executed_from_passed(), types.Execute, tx)
}

test gov_body_executes_without_any_treasury_input_known_gap() {
  // Documents the open governance gap recorded in AGENTS.md §2.5: `Execute`
  // is not bound to a treasury spend. The transaction below contains no
  // treasury input at all and still executes. When the gap is closed, this
  // test must be changed to assert the refusal.
  let tx = gov_tx(
    [gov_input(gov_own_ref, from_script(gov_script), passed())],
    [],
    [gov_output(from_script(gov_script), executed_from_passed(), True)],
    [],
    after(2_100),
  )
  gov_body(passed(), executed_from_passed(), types.Execute, tx)
}
