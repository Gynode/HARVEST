//// The bridge lock — rules for releasing HRV locked on Cardano.
////
//// Design and reasoning: `blockchain/bridge_design.md`. The short version:
//// a Cardano validator cannot see the sidechain, so "burning the sidechain
//// representation releases the locked HRV" is not something a script can
//// establish by itself. Something must tell it, and the only thing a script can
//// verify is a signature. This is a **custodial** bridge: the user holds the
//// signing key, and settled 2026-09-19 that a single signature releases.
////
//// It is built as M-of-N anyway. Since 2026-12-25 (M0 of `NETWORK-PLAN.md`)
//// the attester set and threshold live in a `BridgeConfigDatum` held at the
//// bridge-config script and read here as a reference input; they began as
//// script parameters, and moving to a committee (or rotating keys) is now a
//// config transaction signed by the current threshold, not a new lock script.

use aiken/collection/dict.{Dict, is_empty, singleton}
use aiken/collection/list
use aiken/crypto.{ScriptHash, VerificationKeyHash}
use cardano/address.{
  Script, VerificationKey, from_script, from_verification_key,
}
use cardano/assets.{
  AssetName, PolicyId, contains, from_asset, quantity_of, tokens,
}
use cardano/transaction.{InlineDatum, Input, NoDatum, Output, OutputReference}

/// What a lock records. Deliberately minimal.
///
/// **There is no `amount` field.** The amount is read from the UTxO's actual
/// value when the lock is released, not from the datum — so a lock cannot
/// claim to hold more than it does. A datum field would be a second source of
/// truth for the same fact, and the wrong one to trust.
///
/// `owner` is a key hash rather than a full address, so the validator cannot be
/// talked into paying a script and the check is a single equality.
pub type LockDatum {
  owner: VerificationKeyHash,
  /// Where to credit the representation on the sidechain. Opaque here — the
  /// sidechain decides its own address format, and the Chain Follower reads it.
  sidechain_recipient: ByteArray,
}

/// The bridge's attester configuration — who may sign a release, and how many
/// of them are needed.
///
/// Introduced 2026-12-25 (M0 of `NETWORK-PLAN.md`). The attester set used to be
/// script *parameters* of `validators/lock.ak`, which meant rotating it was a
/// new lock script and the HRV already locked under the old one stayed under
/// the old rule. It now lives in a datum at the bridge-config script
/// (`validators/bridge_config.ak`), identified by a config NFT and read as a
/// reference input by the lock validator. Rotation is a transaction signed by
/// the current threshold.
///
/// `threshold` is the number of distinct attesters that must sign, not a
/// fraction: with the three Node Handlers as attesters the beta runs at
/// `threshold = 2`.
pub type BridgeConfigDatum {
  attesters: List<VerificationKeyHash>,
  threshold: Int,
}

/// Whether an attester configuration is one the bridge may run under.
///
/// Fail-closed on every degenerate shape: an empty set, a threshold of zero or
/// less, a threshold larger than the set, and **duplicates in the set**.
///
/// The duplicate check is new with the datum. While the set was a deployment
/// parameter the rule relied on the deployer (recorded in the old header and in
/// `AGENTS.md`); a datum is data, so the rule now refuses a set that lists the
/// same key twice, because a duplicate would let one signature count towards a
/// higher threshold.
pub fn config_is_sane(
  attesters: List<VerificationKeyHash>,
  threshold: Int,
) -> Bool {
  !list.is_empty(attesters) && threshold > 0 && threshold <= list.length(
    attesters,
  ) && list.length(list.unique(attesters)) == list.length(attesters)
}

/// Whether enough attesters signed.
///
/// `threshold <= 0` is **false**, not vacuously true: a configuration with a
/// zero threshold would let anyone spend the lock, so a configuration mistake
/// must fail closed. An empty set, a threshold above the set size, and
/// duplicates in the set are rejected for the same reason (`config_is_sane`).
///
/// **The count runs over `attesters`, not over `signatories`, and that
/// direction is load-bearing.** Counting matching signatories means a list that
/// names the same key twice counts twice, so a single signer could satisfy a
/// threshold of two — confirmed by test before it was fixed. The ledger's own
/// `extra_signatories` is a set, so today that cannot happen; a future design
/// carrying the signer list in a redeemer would be caller-supplied, and this is
/// the line that would have broken. Counting over `attesters` bounds each
/// attester's contribution to one.
pub fn attester_threshold_met(
  signatories: List<VerificationKeyHash>,
  attesters: List<VerificationKeyHash>,
  threshold: Int,
) -> Bool {
  if !config_is_sane(attesters, threshold) {
    False
  } else {
    list.count(attesters, fn(kh) { list.has(signatories, kh) }) >= threshold
  }
}

/// Whether an update to the bridge configuration is authorised.
///
/// The rule is the same shape as the DAO's committee rule: the **old**
/// configuration's threshold must sign the transaction, and the **new**
/// configuration must itself be sane. Adoption of a new set is therefore
/// self-authorised by the set being replaced — the bootstrapping point
/// `bridge_design.md` §4 records. A new attester can never sign their own way
/// in before the old threshold adopts them.
///
/// Rotation is only possible while the old threshold is reachable. If enough
/// old attesters are lost to fall below the threshold, the config is frozen and
/// the lock with it — the same "lost key is unrecoverable" cost the design
/// already states, now applying to the committee rather than one key.
pub fn config_update_is_valid(
  old: BridgeConfigDatum,
  new: BridgeConfigDatum,
  signatories: List<VerificationKeyHash>,
) -> Bool {
  config_is_sane(new.attesters, new.threshold) && attester_threshold_met(
    signatories,
    old.attesters,
    old.threshold,
  )
}

/// Whether the locked tokens go back to the address the lock named.
///
/// **This is what limits the signer's power.** The attesters decide *when* a
/// release happens; they cannot redirect it. The transaction must contain an
/// output paying `owner` at least everything of `policy_id` that the lock UTxO
/// held, so a release sending the tokens anywhere else fails, whoever signed it.
///
/// The check is against the UTxO's real value, and an empty holding is rejected
/// so a lock containing none of the policy cannot be released as a no-op.
///
/// Two boundaries worth stating rather than discovering:
///
///   - **One output must carry the whole amount.** A release that split the
///     payout across two outputs to the owner would be rejected. That is
///     stricter than necessary, not wrong — and since whoever builds the release
///     transaction can simply not split it, the constraint costs a rebuild in an
///     unusual case rather than losing anything.
///   - **Only `policy_id` is protected.** Anything else sitting on the lock UTxO
///     — an asset sent there by mistake, say — is not required to go to the
///     owner, so the signer could direct it elsewhere. That is not a hole in the
///     custody model, because the signer could equally refuse to release at all;
///     it is a reason not to send anything to the lock address except the asset
///     being locked.
pub fn returns_to_owner(
  outputs: List<Output>,
  owner: VerificationKeyHash,
  policy_id: PolicyId,
  locked_tokens: Dict<AssetName, Int>,
) -> Bool {
  if is_empty(locked_tokens) {
    False
  } else {
    list.any(
      outputs,
      fn(output) {
        output.address.payment_credential == VerificationKey(owner) && contains(
          tokens(output.value, policy_id),
          locked_tokens,
        )
      },
    )
  }
}

/// The whole release rule, as one testable predicate.
///
/// Both halves must hold. With a single attester and a threshold of one this
/// reduces to "the user signed, and the tokens go back to the locker" — but the
/// shape is the committee shape, so tightening it later is configuration, not a
/// rewrite.
pub fn release_is_valid(
  signatories: List<VerificationKeyHash>,
  attesters: List<VerificationKeyHash>,
  threshold: Int,
  outputs: List<Output>,
  owner: VerificationKeyHash,
  policy_id: PolicyId,
  locked_tokens: Dict<AssetName, Int>,
) -> Bool {
  attester_threshold_met(signatories, attesters, threshold) && returns_to_owner(
    outputs,
    owner,
    policy_id,
    locked_tokens,
  )
}

/// The bridge config reference input: an input at the bridge-config script
/// address carrying one unit of the config NFT.
///
/// Both conditions are checked. The NFT makes the config unique (it is
/// supposed to be minted once, like the DAO config NFT — that mint policy is
/// not written yet, and that limit is recorded in `AGENTS.md`); the address
/// check makes sure a UTxO holding a look-alike token somewhere else cannot be
/// passed off as the config.
pub fn find_bridge_config(
  reference_inputs: List<Input>,
  bridge_config_hash: ScriptHash,
  config_policy: PolicyId,
  config_name: AssetName,
) -> Option<Input> {
  list.find(
    reference_inputs,
    fn(input) {
      input.output.address.payment_credential == Script(bridge_config_hash) && quantity_of(
        input.output.value,
        config_policy,
        config_name,
      ) == 1
    },
  )
}

/// The lock validator's whole spend rule, with the wiring the validator shell
/// runs pulled in so it can be executed in a test.
///
/// Everything the shell used to do inline — decoding the lock datum and the
/// config datum, resolving the spent UTxO, reading the locked tokens from its
/// real value — is here. A test can therefore build a `Transaction`-shaped
/// fixture and see the release refused for the right reason, not merely trust
/// that the three lines in `validators/lock.ak` call the pure rule correctly.
///
/// Fail-closed on every missing piece: no lock datum, no config input, no
/// config datum, no matching own input — all return `False`. A datum that does
/// not decode to the expected type aborts the script, which the ledger treats
/// as a failed transaction.
pub fn lock_spend_is_valid(
  datum: Option<Data>,
  config_input: Option<Input>,
  inputs: List<Input>,
  outputs: List<Output>,
  signatories: List<VerificationKeyHash>,
  own_ref: OutputReference,
  policy_id: PolicyId,
) -> Bool {
  when
    (
      datum,
      config_input,
      list.find(inputs, fn(input) { input.output_reference == own_ref }),
    )
  is {
    (Some(raw_lock), Some(cfg_input), Some(own_input)) ->
      when cfg_input.output.datum is {
        InlineDatum(raw_config) -> {
          expect lock_datum: LockDatum = raw_lock
          expect bridge_config: BridgeConfigDatum = raw_config
          release_is_valid(
            signatories,
            bridge_config.attesters,
            bridge_config.threshold,
            outputs,
            lock_datum.owner,
            policy_id,
            tokens(own_input.output.value, policy_id),
          )
        }
        _ -> False
      }
    _ -> False
  }
}

/// The bridge-config validator's spend rule, extracted the same way.
///
/// A spend is valid when the spent UTxO holds the config NFT, there is exactly
/// one output holding that NFT, that output is at the spent address, its datum
/// is a sane `BridgeConfigDatum`, and the old configuration's threshold signed.
/// The NFT moving to a different address fails, so the config cannot be carried
/// somewhere else and replaced by hand-written data.
pub fn config_spend_is_valid(
  old_datum: Option<Data>,
  config_policy: PolicyId,
  config_name: AssetName,
  own_input: Option<Input>,
  outputs: List<Output>,
  signatories: List<VerificationKeyHash>,
) -> Bool {
  when (old_datum, own_input) is {
    (Some(raw_old), Some(spent)) ->
      if quantity_of(spent.output.value, config_policy, config_name) == 1 {
        expect old: BridgeConfigDatum = raw_old
        let continuations = list.filter(
          outputs,
          fn(output) {
            quantity_of(output.value, config_policy, config_name) == 1
          },
        )
        when continuations is {
          [continuing] ->
            if continuing.address == spent.output.address {
              when continuing.datum is {
                InlineDatum(raw_new) -> {
                  expect new: BridgeConfigDatum = raw_new
                  config_update_is_valid(old, new, signatories)
                }
                _ -> False
              }
            } else {
              False
            }
          _ -> False
        }
      } else {
        False
      }
    _ -> False
  }
}

// ---------------------------------------------------------------------------
// Tests
//
// Note for whoever edits this: `dict.from_pairs` and `dict.from_ascending_pairs`
// crash the Aiken 1.1.23 compiler outright — no diagnostic, just exit 1 — so the
// fixtures build dicts with `singleton`. See AGENTS.md §2.5.
// ---------------------------------------------------------------------------

const owner_a = #"11111111111111111111111111111111111111111111111111111111"

const owner_b = #"22222222222222222222222222222222222222222222222222222222"

const signer_1 = #"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

const signer_2 = #"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

const hrv = #"cccccccccccccccccccccccccccccccccccccccccccccccccccccccc"

const other_policy = #"dddddddddddddddddddddddddddddddddddddddddddddddddddddddd"

const no_name = #""

fn locked(qty: Int) -> Dict<AssetName, Int> {
  singleton(no_name, qty)
}

fn paying(to: VerificationKeyHash, policy: PolicyId, qty: Int) -> List<Output> {
  [
    Output {
      address: from_verification_key(to),
      value: from_asset(policy, no_name, qty),
      datum: NoDatum,
      reference_script: None,
    },
  ]
}

test a_single_signer_meeting_the_threshold_releases() {
  release_is_valid(
    [signer_1],
    [signer_1],
    1,
    paying(owner_a, hrv, 1_000),
    owner_a,
    hrv,
    locked(1_000),
  )
}

test an_unconfigured_signer_cannot_release() {
  // signer_2 is not in the attester set.
  release_is_valid(
    [signer_2],
    [signer_1],
    1,
    paying(owner_a, hrv, 1_000),
    owner_a,
    hrv,
    locked(1_000),
  ) == False
}

test a_committee_needs_the_threshold_not_just_one() {
  let paid = paying(owner_a, hrv, 1_000)
  // Two attesters, threshold two: one signature is not enough, two is.
  release_is_valid(
    [signer_1],
    [signer_1, signer_2],
    2,
    paid,
    owner_a,
    hrv,
    locked(1_000),
  ) == False && release_is_valid(
    [signer_1, signer_2],
    [signer_1, signer_2],
    2,
    paid,
    owner_a,
    hrv,
    locked(1_000),
  )
}

test repeated_signatories_cannot_stand_in_for_distinct_attesters() {
  // One signer listed twice must not satisfy a threshold of two. The ledger's
  // own `extra_signatories` is a set so this cannot arise today, but the rule
  // should not depend on that — a future design that carries the signer list in
  // a redeemer would be caller-supplied, and this is where it would break.
  attester_threshold_met([signer_1, signer_1], [signer_1, signer_2], 2) == False
}

test a_zero_threshold_fails_closed() {
  // A misconfigured deployment must not become an open lock.
  attester_threshold_met([signer_1], [signer_1], 0) == False && attester_threshold_met(
    [signer_1],
    [signer_1],
    -1,
  ) == False && attester_threshold_met([signer_1], [], 1) == False
}

test a_signer_cannot_redirect_the_release() {
  // The heart of the trust limit: the attester signed, but the tokens are not
  // going back to the locker.
  release_is_valid(
    [signer_1],
    [signer_1],
    1,
    paying(owner_b, hrv, 1_000),
    owner_a,
    hrv,
    locked(1_000),
  ) == False
}

test a_release_paying_only_part_of_the_lock_fails() {
  release_is_valid(
    [signer_1],
    [signer_1],
    1,
    paying(owner_a, hrv, 999),
    owner_a,
    hrv,
    locked(1_000),
  ) == False
}

test a_release_paying_more_than_locked_is_allowed() {
  // Over-paying the owner cannot happen by accident — the transaction would not
  // balance — and it is not a failure mode worth rejecting.
  release_is_valid(
    [signer_1],
    [signer_1],
    1,
    paying(owner_a, hrv, 1_001),
    owner_a,
    hrv,
    locked(1_000),
  )
}

test tokens_of_another_policy_do_not_count() {
  // Paying the owner in some other token is not returning the lock.
  release_is_valid(
    [signer_1],
    [signer_1],
    1,
    paying(owner_a, other_policy, 1_000),
    owner_a,
    hrv,
    locked(1_000),
  ) == False
}

test an_empty_lock_cannot_be_released() {
  // A lock holding none of the policy is not a lock, whatever its datum says.
  release_is_valid(
    [signer_1],
    [signer_1],
    1,
    paying(owner_a, hrv, 0),
    owner_a,
    hrv,
    locked(0),
  ) == False
}

// --- Attester config: sanity, rotation, and the extracted lock body ---------
// Added 2026-12-25 with the move of the attester set from script parameters
// into `BridgeConfigDatum`.

const signer_3 = #"cccccccccccccccccccccccccccccccccccccccccccccccccccccccc"

const config_policy: PolicyId =
  #"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"

const config_name: AssetName = #"636667"

const bridge_config_hash: ScriptHash =
  #"99999999999999999999999999999999999999999999999999999999"

const other_address_hash: ScriptHash =
  #"88888888888888888888888888888888888888888888888888888888"

const own_ref: OutputReference =
  OutputReference {
    transaction_id: #"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee",
    output_index: 0,
  }

fn bridge_config(
  attesters: List<VerificationKeyHash>,
  threshold: Int,
) -> BridgeConfigDatum {
  BridgeConfigDatum { attesters, threshold }
}

/// Treat a typed datum as raw `Data`, which is how a test hands it to the
/// extracted bodies (those decode from `Data`, as the ledger gives them).
fn as_data(value: Data) -> Data {
  value
}

fn lock_datum(owner: VerificationKeyHash) -> LockDatum {
  LockDatum { owner, sidechain_recipient: #"726563697069656e74" }
}

fn lock_input(policy: PolicyId, qty: Int) -> Input {
  Input {
    output_reference: own_ref,
    output: Output {
      address: from_verification_key(owner_a),
      value: from_asset(policy, no_name, qty),
      datum: NoDatum,
      reference_script: None,
    },
  }
}

fn config_utxo(
  address_hash: ScriptHash,
  policy: PolicyId,
  name: AssetName,
  cfg: BridgeConfigDatum,
) -> Input {
  Input {
    output_reference: OutputReference {
      transaction_id: #"dddddddddddddddddddddddddddddddddddddddddddddddddddddddd",
      output_index: 0,
    },
    output: Output {
      address: from_script(address_hash),
      value: from_asset(policy, name, 1),
      datum: InlineDatum(cfg),
      reference_script: None,
    },
  }
}

fn config_output(
  address_hash: ScriptHash,
  policy: PolicyId,
  name: AssetName,
  cfg: BridgeConfigDatum,
) -> Output {
  Output {
    address: from_script(address_hash),
    value: from_asset(policy, name, 1),
    datum: InlineDatum(cfg),
    reference_script: None,
  }
}

// -- sanity --

test a_duplicated_attester_in_the_set_fails_closed() {
  // The residual assumption the old header recorded is now a rule: a set that
  // lists the same key twice would let one signature count twice.
  config_is_sane([signer_1, signer_1], 2) == False && attester_threshold_met(
    [signer_1],
    [signer_1, signer_1],
    2,
  ) == False
}

test a_threshold_above_the_set_size_fails_closed() {
  config_is_sane([signer_1, signer_2], 3) == False && attester_threshold_met(
    [signer_1, signer_2],
    [signer_1, signer_2],
    3,
  ) == False
}

test a_sane_committee_passes() {
  config_is_sane([signer_1, signer_2, signer_3], 2) && config_is_sane(
    [signer_1],
    1,
  )
}

// -- rotation --

fn old_config() -> BridgeConfigDatum {
  bridge_config([signer_1, signer_2, signer_3], 2)
}

fn new_config() -> BridgeConfigDatum {
  bridge_config([signer_2, signer_3, owner_a], 2)
}

test the_old_threshold_rotates_the_config() {
  config_update_is_valid(old_config(), new_config(), [signer_1, signer_2])
}

test one_old_signer_cannot_rotate_a_two_of_three_config() {
  let one = config_update_is_valid(old_config(), new_config(), [signer_1])
  let repeated = config_update_is_valid(
    old_config(),
    new_config(),
    [signer_1, signer_1],
  )
  one == False && repeated == False
}

test a_new_attester_cannot_adopt_themselves_in() {
  // owner_a is in the new set only; their signature does not count towards the
  // old set's threshold, and the old set alone is checked.
  config_update_is_valid(old_config(), new_config(), [owner_a, owner_a]) == False && config_update_is_valid(
    old_config(),
    new_config(),
    [owner_a, signer_1],
  ) == False
}

test an_insane_new_config_cannot_be_adopted() {
  let signed = [signer_1, signer_2]
  config_update_is_valid(old_config(), bridge_config([], 1), signed) == False && config_update_is_valid(
    old_config(),
    bridge_config([signer_2, signer_3], 0),
    signed,
  ) == False && config_update_is_valid(
    old_config(),
    bridge_config([signer_2, signer_2], 2),
    signed,
  ) == False && config_update_is_valid(
    old_config(),
    bridge_config([signer_2, signer_3], 3),
    signed,
  ) == False
}

test a_degenerate_old_config_cannot_rotate_anything() {
  config_update_is_valid(
    bridge_config([], 1),
    new_config(),
    [signer_1, signer_2],
  ) == False && config_update_is_valid(
    bridge_config([signer_1, signer_1], 2),
    new_config(),
    [signer_1],
  ) == False
}

// -- config lookup --

test the_bridge_config_is_found_at_the_config_script_address() {
  let cfg = config_utxo(
    bridge_config_hash,
    config_policy,
    config_name,
    old_config(),
  )
  when
    find_bridge_config([cfg], bridge_config_hash, config_policy, config_name)
  is {
    Some(found) -> found.output_reference == cfg.output_reference
    None -> False
  }
}

test a_look_alike_token_at_another_address_is_not_the_bridge_config() {
  let impostor = config_utxo(
    other_address_hash,
    config_policy,
    config_name,
    bridge_config([signer_1], 1),
  )
  find_bridge_config([impostor], bridge_config_hash, config_policy, config_name) == None
}

// -- the extracted lock body --

test the_lock_body_releases_with_a_valid_config_and_signature() {
  lock_spend_is_valid(
    Some(as_data(lock_datum(owner_a))),
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [lock_input(hrv, 1_000)],
    paying(owner_a, hrv, 1_000),
    [signer_1, signer_2],
    own_ref,
    hrv,
  )
}

test the_lock_body_refuses_without_a_lock_datum() {
  lock_spend_is_valid(
    None,
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [lock_input(hrv, 1_000)],
    paying(owner_a, hrv, 1_000),
    [signer_1, signer_2],
    own_ref,
    hrv,
  ) == False
}

test the_lock_body_refuses_without_a_config_input() {
  lock_spend_is_valid(
    Some(as_data(lock_datum(owner_a))),
    None,
    [lock_input(hrv, 1_000)],
    paying(owner_a, hrv, 1_000),
    [signer_1, signer_2],
    own_ref,
    hrv,
  ) == False
}

test the_lock_body_refuses_when_the_own_input_is_missing() {
  lock_spend_is_valid(
    Some(as_data(lock_datum(owner_a))),
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [],
    paying(owner_a, hrv, 1_000),
    [signer_1, signer_2],
    own_ref,
    hrv,
  ) == False
}

test the_lock_body_reads_the_threshold_from_the_config() {
  let one_of_three = config_utxo(
    bridge_config_hash,
    config_policy,
    config_name,
    bridge_config([signer_1, signer_2, signer_3], 1),
  )
  lock_spend_is_valid(
    Some(as_data(lock_datum(owner_a))),
    Some(one_of_three),
    [lock_input(hrv, 1_000)],
    paying(owner_a, hrv, 1_000),
    [signer_3],
    own_ref,
    hrv,
  )
}

test the_lock_body_refuses_a_non_attester() {
  lock_spend_is_valid(
    Some(as_data(lock_datum(owner_a))),
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [lock_input(hrv, 1_000)],
    paying(owner_a, hrv, 1_000),
    [owner_b, signer_1],
    own_ref,
    hrv,
  ) == False
}

test the_lock_body_refuses_redirecting_the_release() {
  lock_spend_is_valid(
    Some(as_data(lock_datum(owner_a))),
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [lock_input(hrv, 1_000)],
    paying(owner_b, hrv, 1_000),
    [signer_1, signer_2],
    own_ref,
    hrv,
  ) == False
}

// -- the extracted config body --

test the_config_body_rotates_when_the_old_threshold_signs() {
  config_spend_is_valid(
    Some(as_data(old_config())),
    config_policy,
    config_name,
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [
      config_output(
        bridge_config_hash,
        config_policy,
        config_name,
        new_config(),
      ),
    ],
    [signer_2, signer_3],
  )
}

test the_config_body_refuses_when_the_continuation_moves_address() {
  config_spend_is_valid(
    Some(as_data(old_config())),
    config_policy,
    config_name,
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [
      config_output(
        other_address_hash,
        config_policy,
        config_name,
        new_config(),
      ),
    ],
    [signer_2, signer_3],
  ) == False
}

test the_config_body_refuses_two_continuations() {
  config_spend_is_valid(
    Some(as_data(old_config())),
    config_policy,
    config_name,
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [
      config_output(
        bridge_config_hash,
        config_policy,
        config_name,
        new_config(),
      ),
      config_output(
        bridge_config_hash,
        config_policy,
        config_name,
        bridge_config([signer_1], 1),
      ),
    ],
    [signer_2, signer_3],
  ) == False
}

test the_config_body_refuses_without_the_config_nft_in_the_spent_utxo() {
  config_spend_is_valid(
    Some(as_data(old_config())),
    config_policy,
    config_name,
    Some(lock_input(hrv, 1)),
    [
      config_output(
        bridge_config_hash,
        config_policy,
        config_name,
        new_config(),
      ),
    ],
    [signer_2, signer_3],
  ) == False
}

test the_config_body_refuses_when_the_old_threshold_does_not_sign() {
  config_spend_is_valid(
    Some(as_data(old_config())),
    config_policy,
    config_name,
    Some(
      config_utxo(bridge_config_hash, config_policy, config_name, old_config()),
    ),
    [
      config_output(
        bridge_config_hash,
        config_policy,
        config_name,
        new_config(),
      ),
    ],
    [signer_2],
  ) == False
}
