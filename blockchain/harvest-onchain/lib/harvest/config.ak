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
use aiken/collection/list
use aiken/crypto.{ScriptHash, VerificationKeyHash}
use aiken/interval.{Finite, Interval, after, before, between, everything}
use cardano/address.{Address, from_script}
use cardano/assets.{
  AssetName, PolicyId, Value, from_asset, from_lovelace, quantity_of, zero,
}
use cardano/transaction.{
  Datum, InlineDatum, Input, NoDatum, Output, OutputReference, Transaction,
  find_input,
}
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
    (
      proposal.proposal_type,
      proposal.parameter_change,
      proposal.execution_time_ms,
    )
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
  config_is_sane(new) && committee_approved(signatories, committee, threshold) && proposal_authorises_config(
    proposal,
    new,
    lower_ms,
  )
}

// ---------------------------------------------------------------------------
// The spend validator's whole body, extracted so `aiken check` runs it
// ---------------------------------------------------------------------------
//
// Added 2026-12-25 (M0 of `NETWORK-PLAN.md`). `validators/config.ak` used to
// hold these lines inline and they were only type-checked.

fn finite_lower_bound(tx: Transaction) -> Option<Int> {
  when tx.validity_range.lower_bound.bound_type is {
    Finite(t) -> Some(t)
    _ -> None
  }
}

pub fn config_spend_is_valid(
  old_datum: Option<Data>,
  proposal_ref: OutputReference,
  own_ref: OutputReference,
  tx: Transaction,
  committee: List<VerificationKeyHash>,
  threshold: Int,
  config_policy: PolicyId,
  config_name: AssetName,
  proposal_state_policy: PolicyId,
  proposal_state_name: AssetName,
) -> Bool {
  if proposal_ref == own_ref {
    False
  } else {
    when
      (
        old_datum,
        find_input(tx.inputs, own_ref),
        find_input(tx.inputs, proposal_ref),
      )
    is {
      (Some(_), Some(spent_input), Some(proposal_input)) ->
        if quantity_of(
          proposal_input.output.value,
          proposal_state_policy,
          proposal_state_name,
        ) == 1 {
          when proposal_input.output.datum is {
            InlineDatum(proposal_raw) -> {
              expect proposal: types.ProposalDatum = proposal_raw
              let continuations = list.filter(
                tx.outputs,
                fn(output) {
                  quantity_of(output.value, config_policy, config_name) == 1
                },
              )
              when continuations is {
                [continuing] ->
                  if continuing.address == spent_input.output.address {
                    when continuing.datum is {
                      InlineDatum(new_raw) -> {
                        expect new_config: types.ConfigDatum = new_raw
                        when finite_lower_bound(tx) is {
                          Some(lower_ms) ->
                            update_is_valid(
                              committee,
                              threshold,
                              tx.extra_signatories,
                              new_config,
                              proposal,
                              lower_ms,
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
  types.ConfigDatum { voting_supply }
}

fn proposal(
  proposal_type: types.ProposalType,
  status: types.ProposalStatus,
  committed: Option<types.ConfigDatum>,
) -> types.ProposalDatum {
  types.ProposalDatum {
    id: 9,
    proposer: member_a,
    proposal_type,
    status,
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
  proposal(types.ParameterChange, types.Passed, Some(config(voting_supply)))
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
    proposal(types.FundingRequest, types.Passed, Some(config(110_000_000))),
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

// --- The extracted spend body ----------------------------------------------
// Added 2026-12-25 (M0). These run the lines `validators/config.ak` used to
// hold inline, against a constructed Transaction.

const cfg_config_script: ScriptHash =
  #"90909090909090909090909090909090909090909090909090909090"

const cfg_gov_script: ScriptHash =
  #"91919191919191919191919191919191919191919191919191919191"

const cfg_state_policy: PolicyId =
  #"70707070707070707070707070707070707070707070707070707070"

const cfg_state_name: AssetName = #"50524f50"

const cfg_nft_policy: PolicyId =
  #"60606060606060606060606060606060606060606060606060606060"

const cfg_nft_name: AssetName = #"434647"

const cfg_own_ref: OutputReference =
  OutputReference {
    transaction_id: #"0101010101010101010101010101010101010101010101010101010101010101",
    output_index: 0,
  }

const cfg_proposal_ref: OutputReference =
  OutputReference {
    transaction_id: #"0202020202020202020202020202020202020202020202020202020202020202",
    output_index: 0,
  }

fn cfg_as_data(value: Data) -> Data {
  value
}

fn cfg_input(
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

fn cfg_tx(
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

fn cfg_spent_utxo() -> Input {
  cfg_input(
    cfg_own_ref,
    from_script(cfg_config_script),
    from_asset(cfg_nft_policy, cfg_nft_name, 1),
    InlineDatum(config(100_000_000)),
  )
}

fn cfg_proposal_input(p: types.ProposalDatum, with_nft: Bool) -> Input {
  cfg_input(
    cfg_proposal_ref,
    from_script(cfg_gov_script),
    if with_nft {
      from_asset(cfg_state_policy, cfg_state_name, 1)
    } else {
      zero
    },
    InlineDatum(p),
  )
}

fn cfg_continuation(address_hash: ScriptHash, c: types.ConfigDatum) -> Output {
  Output {
    address: from_script(address_hash),
    value: from_asset(cfg_nft_policy, cfg_nft_name, 1),
    datum: InlineDatum(c),
    reference_script: None,
  }
}

fn cfg_body(tx: Transaction) -> Bool {
  config_spend_is_valid(
    Some(cfg_as_data(config(100_000_000))),
    cfg_proposal_ref,
    cfg_own_ref,
    tx,
    committee(),
    2,
    cfg_nft_policy,
    cfg_nft_name,
    cfg_state_policy,
    cfg_state_name,
  )
}

test cfg_body_installs_a_passed_parameter_change() {
  cfg_body(
    cfg_tx(
      [cfg_spent_utxo(), cfg_proposal_input(approved_change(110_000_000), True)],
      [cfg_continuation(cfg_config_script, config(110_000_000))],
      [member_a, member_b],
      after(2_100),
    ),
  )
}

test cfg_body_refuses_an_unpassed_proposal() {
  cfg_body(
    cfg_tx(
      [
        cfg_spent_utxo(),
        cfg_proposal_input(
          proposal(
            types.ParameterChange,
            types.Voting,
            Some(config(110_000_000)),
          ),
          True,
        ),
      ],
      [cfg_continuation(cfg_config_script, config(110_000_000))],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test cfg_body_refuses_a_continuation_moved_off_the_config_address() {
  cfg_body(
    cfg_tx(
      [cfg_spent_utxo(), cfg_proposal_input(approved_change(110_000_000), True)],
      [cfg_continuation(cfg_gov_script, config(110_000_000))],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test cfg_body_refuses_two_config_continuations() {
  cfg_body(
    cfg_tx(
      [cfg_spent_utxo(), cfg_proposal_input(approved_change(110_000_000), True)],
      [
        cfg_continuation(cfg_config_script, config(110_000_000)),
        cfg_continuation(cfg_config_script, config(1)),
      ],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test cfg_body_refuses_without_a_config_continuation() {
  cfg_body(
    cfg_tx(
      [cfg_spent_utxo(), cfg_proposal_input(approved_change(110_000_000), True)],
      [],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test cfg_body_refuses_when_the_proposal_input_lacks_the_state_nft() {
  cfg_body(
    cfg_tx(
      [
        cfg_spent_utxo(),
        cfg_proposal_input(approved_change(110_000_000), False),
      ],
      [cfg_continuation(cfg_config_script, config(110_000_000))],
      [member_a, member_b],
      after(2_100),
    ),
  ) == False
}

test cfg_body_refuses_when_the_committee_threshold_is_not_met() {
  cfg_body(
    cfg_tx(
      [cfg_spent_utxo(), cfg_proposal_input(approved_change(110_000_000), True)],
      [cfg_continuation(cfg_config_script, config(110_000_000))],
      [member_a],
      after(2_100),
    ),
  ) == False
}

test cfg_body_refuses_before_the_timelock() {
  cfg_body(
    cfg_tx(
      [cfg_spent_utxo(), cfg_proposal_input(approved_change(110_000_000), True)],
      [cfg_continuation(cfg_config_script, config(110_000_000))],
      [member_a, member_b],
      between(0, 2_099),
    ),
  ) == False
}

test cfg_body_refuses_an_unbounded_lower_validity_bound() {
  cfg_body(
    cfg_tx(
      [cfg_spent_utxo(), cfg_proposal_input(approved_change(110_000_000), True)],
      [cfg_continuation(cfg_config_script, config(110_000_000))],
      [member_a, member_b],
      before(999_999),
    ),
  ) == False
}
