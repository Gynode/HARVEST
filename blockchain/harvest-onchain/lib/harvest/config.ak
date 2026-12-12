//// Parameter/config rules for the HARVEST DAO.
////
//// Design: `blockchain/harvest_dao_package/onchain_design.md` §D — quorum is
//// denominated against a governance-set `voting_supply`, never the minted
//// 1,000,000,000 — and the phase-4 step in `dao_deployment_steps.md`. The shell
//// around these rules is `validators/config.ak`.
////
//// ## Three independent conditions, all required
////
////   1. **A vote.** The proposal being spent must be `Passed`, of type
////      `ParameterChange`, and past its execution timelock.
////   2. **A commitment.** The replacement datum must equal the value the
////      proposal committed in `ProposalDatum.parameter_change` — exactly, not
////      approximately. This is what stops "Passed" from authorising any config
////      the executor happens to supply.
////   3. **An execution.** The same committee M-of-N signature rule as the
////      treasury (`treasury.committee_approved`), so a passed proposal still
////      needs the keys that are trusted to act on it.
////
//// Anything less fails closed: an unpassed proposal, another proposal type, a
//// missing or mismatched commitment, a zero or negative supply, a degenerate
//// committee configuration, or an unscheduled proposal all produce `False`.
////
//// ## What is deliberately not here
////
////   - **No threshold overrides.** `ConfigDatum` carries `voting_supply` only.
////     Adding per-type thresholds would require the governance validator to
////     read them, and until it does they would be unread parameters — the exact
////     kind of parameter this project removed rather than ported.
////   - **No upper bound on `voting_supply`.** A value larger than the minted
////     supply makes quorum *harder*, not easier, so it cannot weaken
////     governance; it can make voting impractical, which is a deliberate act
////     authorised by a vote and the committee, and is correctable by the same
////     path. The dangerous direction — small enough to make quorum trivial —
////     is bounded below by `> 0`, and zero itself is refused because
////     `voting.quorum_met` fails closed on it and would freeze all voting.

use aiken/collection/dict
use aiken/crypto.{VerificationKeyHash}
use harvest/treasury.{committee_approved}
use harvest/types

/// Whether a config datum is one governance may install.
pub fn config_is_sane(config: types.ConfigDatum) -> Bool {
  config.voting_supply > 0
}

/// Whether this proposal authorises exactly this config, at this time.
///
/// Every clause is required: `Passed`, a `ParameterChange`, a committed value
/// equal to `config.voting_supply`, and a timelock that has elapsed
/// (`lower_ms >= execution_time_ms`). A proposal of another type, one still in
/// `Voting`, or one with no committed value cannot authorise an update.
pub fn proposal_authorises_config(
  proposal: types.ProposalDatum,
  config: types.ConfigDatum,
  lower_ms: Int,
) -> Bool {
  proposal.status == types.Passed && when
    (proposal.proposal_type, proposal.parameter_change, proposal.execution_time_ms)
  is {
    (types.ParameterChange, Some(committed), Some(deadline)) ->
      committed.voting_supply == config.voting_supply && lower_ms >= deadline
    _ -> False
  }
}

/// The whole update rule, as one testable predicate.
pub fn update_is_valid(
  committee: List<VerificationKeyHash>,
  threshold: Int,
  signatories: List<VerificationKeyHash>,
  new: types.ConfigDatum,
  proposal: types.ProposalDatum,
  lower_ms: Int,
) -> Bool {
  config_is_sane(new) && committee_approved(
    signatories,
    committee,
    threshold,
  ) && proposal_authorises_config(proposal, new, lower_ms)
}

// ---------------------------------------------------------------------------
// Tests
//
// As in the other modules: every datum is built by a helper function, never by
// record spread inside a `test` body — that crashes Aiken 1.1.23 silently.
// Dict fixtures use `dict.singleton`, not `dict.from_pairs`.
// ---------------------------------------------------------------------------

const member_a = #"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

const member_b = #"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

const member_c = #"cccccccccccccccccccccccccccccccccccccccccccccccccccccccc"

const outsider = #"dddddddddddddddddddddddddddddddddddddddddddddddddddddddd"

fn committee() -> List<VerificationKeyHash> {
  [member_a, member_b, member_c]
}

fn config(voting_supply: Int) -> types.ConfigDatum {
  types.ConfigDatum { voting_supply: voting_supply }
}

fn proposal(
  proposal_type: types.ProposalType,
  status: types.ProposalStatus,
  committed: Option<types.ConfigDatum>,
) -> types.ProposalDatum {
  types.ProposalDatum {
    id: 9,
    proposer: member_a,
    proposal_type: proposal_type,
    status: status,
    metadata_hash: #"bb",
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
    funding: None,
    parameter_change: committed,
  }
}

fn approved_change(voting_supply: Int) -> types.ProposalDatum {
  proposal(
    types.ParameterChange,
    types.Passed,
    Some(config(voting_supply)),
  )
}

fn unscheduled_change() -> types.ProposalDatum {
  types.ProposalDatum {
    ..approved_change(110_000_000),
    execution_time_ms: None,
  }
}

// --- The happy path ---------------------------------------------------------

test a_passed_parameter_change_with_the_committee_updates_the_config() {
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(110_000_000),
    approved_change(110_000_000),
    2_100,
  )
}

test the_update_is_allowed_exactly_at_the_deadline() {
  // The treasury uses the same `>=` boundary; one millisecond earlier fails.
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(110_000_000),
    approved_change(110_000_000),
    2_100,
  ) && update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(110_000_000),
    approved_change(110_000_000),
    2_099,
  ) == False
}

// --- Fail-closed cases ------------------------------------------------------

test an_unpassed_proposal_cannot_change_the_config() {
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(110_000_000),
    proposal(types.ParameterChange, types.Voting, Some(config(110_000_000))),
    9_999,
  ) == False
}

test a_funding_request_cannot_change_the_config() {
  // A committed value on the wrong type must not be a back door: creation
  // refuses it, and this rule refuses it again.
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(110_000_000),
    proposal(
      types.FundingRequest,
      types.Passed,
      Some(config(110_000_000)),
    ),
    9_999,
  ) == False
}

test a_proposal_without_a_committed_value_cannot_change_the_config() {
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(110_000_000),
    proposal(types.ParameterChange, types.Passed, None),
    9_999,
  ) == False
}

test a_value_other_than_the_committed_one_is_refused() {
  // This is the binding the commitment exists for: the executor cannot install
  // a different supply from the one the electorate approved.
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(1),
    approved_change(110_000_000),
    9_999,
  ) == False
}

test an_unscheduled_proposal_cannot_change_the_config() {
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(110_000_000),
    unscheduled_change(),
    9_999,
  ) == False
}

test zero_and_negative_supply_are_refused() {
  update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(0),
    approved_change(0),
    9_999,
  ) == False && update_is_valid(
    committee(),
    2,
    [member_a, member_b],
    config(-1),
    approved_change(-1),
    9_999,
  ) == False
}

// --- Committee ---------------------------------------------------------------

test the_committee_threshold_is_required() {
  update_is_valid(
    committee(),
    2,
    [member_a],
    config(110_000_000),
    approved_change(110_000_000),
    9_999,
  ) == False
}

test an_outsider_signature_cannot_stand_in() {
  update_is_valid(
    committee(),
    2,
    [outsider, outsider],
    config(110_000_000),
    approved_change(110_000_000),
    9_999,
  ) == False
}

test a_repeated_signatory_does_not_count_twice() {
  update_is_valid(
    committee(),
    2,
    [member_a, member_a],
    config(110_000_000),
    approved_change(110_000_000),
    9_999,
  ) == False
}

test a_duplicated_committee_member_invalidates_the_configuration() {
  update_is_valid(
    [member_a, member_a, member_b],
    2,
    [member_a, member_b],
    config(110_000_000),
    approved_change(110_000_000),
    9_999,
  ) == False
}

test a_zero_threshold_would_let_anyone_update() {
  update_is_valid(
    committee(),
    0,
    [],
    config(110_000_000),
    approved_change(110_000_000),
    9_999,
  ) == False
}

test an_empty_committee_can_never_update() {
  update_is_valid(
    [],
    1,
    [member_a],
    config(110_000_000),
    approved_change(110_000_000),
    9_999,
  ) == False
}
