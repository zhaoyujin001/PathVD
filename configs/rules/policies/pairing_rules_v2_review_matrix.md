# Pairing Rules V2 Compatibility and Risk Review Matrix

## 1. Review Scope

This document reviews the 25 candidate rules in
`pairing_rules_v2_draft.yaml`. It is an offline design artifact and is not
referenced by `configs/rules/index.yaml`.

The review follows four principles:

1. A matched pair is candidate evidence, not a vulnerability label.
2. Endpoint availability does not imply that the relation between endpoints
   can be recovered precisely.
3. Rules derived from missing events require path-sensitive state analysis and
   must not be approximated by an unrestricted Cartesian event pair.
4. Rule selection must be frozen before inspecting test-set vulnerabilities.

### Support levels

| Level | Meaning |
|---|---|
| Full | Existing anchor kinds and entity locations can express both endpoints. |
| Partial | Endpoints exist, but object identity, value binding, or path constraints are insufficient. |
| None | At least one required endpoint or binding is absent from the current rule pack. |

### Decisions

| Decision | Meaning |
|---|---|
| Core retain | Candidate for the default rule set after rule-level validation. |
| Retain after extension | Excluded until the listed anchor or binding extension is implemented and validated. |
| Supplementary sensitivity | Excluded from the default rule set; optionally added in a supplementary sensitivity study to quantify coverage and noise. |
| Delete/replace | The pair itself is not a sufficiently valid vulnerability-evidence relation. |

## 2. Dataflow, Structural, and Nullness Rules

| Rule | Current support | Expected coverage | Main false-positive or ambiguity risk | Required extension or constraint | Decision |
|---|---|---|---|---|---|
| `pair_size_to_memory_extent` | Partial | External or parameter-derived lengths reaching copy sizes, read sizes, allocation sizes, or inconsistent size uses | A size value reaching a memory operation can be safe when constrained by capacity checks; current `read/recv` anchors do not consistently expose the returned byte count as a separate entity | Preserve size guards; add `produced_values` for APIs that produce both buffer data and a return length | Core retain |
| `pair_index_to_memory_access` | Full | External or parameter-derived indices reaching array access or pointer arithmetic | Checked indices, masked indices, and loop induction variables may be reported as risky without their dominating bounds conditions | Preserve control-dependent bound checks and track the exact index expression | Core retain |
| `pair_string_to_unbounded_copy` | Full | External strings or buffers reaching `strcpy`-like unbounded operations | A statically bounded source or sufficiently large destination may make an individual call safe | Retain source-length and destination-capacity evidence when available | Core retain |
| `pair_string_to_command` | Full | External strings reaching command-execution APIs | Fixed command templates, strict allowlists, escaping, or argument-vector APIs can reduce risk | Preserve command sanitizers and distinguish shell strings from argument arrays | Core retain |
| `pair_string_to_path` | Full | External path components reaching filesystem operations | Canonicalization, directory confinement, allowlists, and already trusted configuration paths can be omitted | Preserve path canonicalization and validation evidence | Core retain |
| `pair_string_to_format` | Full | Non-literal external strings reaching format-string positions | The value may be converted into data before the format call, or the selected API position may not be the format argument | Require exact danger-argument binding and preserve literal/escaped transformations | Core retain |
| `pair_string_to_sql` | Full | External strings reaching SQL execution APIs | Prepared statements, parameter binding, escaping, and non-SQL database APIs may be conflated with raw query execution | Preserve SQL sanitizers and require exact query-argument binding | Core retain |
| `pair_numeric_to_integer_overflow` | Full | External numeric values participating in arithmetic whose result controls memory sizes, offsets, indices, or loop bounds | Arithmetic on external values is common and often protected by checked arithmetic, range guards, or sufficiently wide types | Require a downstream security-sensitive use and preserve range/overflow guards | Core retain |
| `pair_numeric_to_divisor` | Full | External or parameter-derived values used as division or modulo denominators | Nonzero guards, value normalization, and constants propagated through expressions may be missed | Require exact denominator binding and preserve dominating nonzero guards | Core retain |
| `pair_numeric_to_type_conversion` | Full | External values undergoing narrowing, signedness-changing, or pointer-related conversions before sensitive use | A cast alone is not vulnerability evidence; benign conversions are substantially more common than unsafe conversions | Require a downstream size/index/pointer use and record source and destination types | Supplementary sensitivity |
| `pair_maynull_to_deref` | Full | Allocation results, error pointers, parameters, or globals reaching dereference operations | Path-feasible null/error checks, APIs guaranteed non-null by contract, and correlated conditions may be omitted | Preserve null/error guards and require the same value or alias binding | Core retain |

## 3. Lifetime, Resource, and Lock-State Rules

| Rule | Current support | Expected coverage | Main false-positive or ambiguity risk | Required extension or constraint | Decision |
|---|---|---|---|---|---|
| `pair_free_to_use` | Partial | Use-after-free through the original pointer, aliases, fields, parameters, or caller-side uses | The variable may be reassigned or the address may represent a newly allocated object before the later use | Require `state_object_binding`, alias tracking, object generation identity, feasible order, and no intervening redefinition | Retain after extension |
| `pair_free_to_free` | Partial | Double free across branches or function boundaries | Two frees of the same variable are not a double free if it is reassigned to a new allocation or the branches are mutually exclusive | Require object generation identity, feasible order, and no intervening reallocation/rebinding | Retain after extension |
| `pair_refdec_to_use` | Partial | Use after a reference-count operation that performs the final release | Most decrements do not reduce the count to zero; APIs such as `kref_put` and `refcount_dec_and_test` have API-specific release semantics | Add `refcount_release_binding` for zero-result or release-callback semantics | Supplementary sensitivity |
| `pair_refdec_to_refdec` | Partial | Repeated decrements that may underflow a reference count | Multiple decrements can be correct when matched by multiple acquired references; the pair ignores increments and path-specific count state | A complete reference-count state machine would be required | Delete/replace |
| `pair_close_to_close` | Partial | Repeated close of the same file, socket, directory, or resource object | Numeric handles can be reused after reopen; the same variable can hold different resource generations | Require `state_object_binding` with resource generation identity and no intervening reopen/rebinding | Retain after extension |
| `pair_unlock_to_unlock` | Partial | Repeated unlock or unlock of an already-unlocked object | Two unlock sites may occur on mutually exclusive paths; invalid unlock is fundamentally an unmet-state-precondition problem | Replace the pair with a lock-state transition check requiring the object to be locked before each unlock | Delete/replace |
| `pair_lock_to_lock` | Partial | Re-locking a non-recursive lock without an intervening unlock | Recursive locks permit repeated acquisition; two lock sites may be mutually exclusive; lock type and intervening events matter | Replace endpoint pairing with a lock-state transition analysis | Delete/replace |
| `pair_consume_to_use` | None | Caller- or callee-side use of an object after an ownership-consuming API such as `consume_skb` | Consumption contracts are API-specific; conditional consumption can be confused with unconditional release | Add `event_consume`, ownership semantics, and `state_object_binding` | Retain after extension |
| `pair_consume_to_release` | None | Free or repeated consume after ownership has already transferred or terminated | Some APIs consume only on selected return states; wrapper functions may change the contract | Add `event_consume`, outcome-sensitive ownership semantics, and object generation identity | Retain after extension |
| `pair_close_to_resource_use` | None | Operation on a file, socket, directory, device, or other handle after close | Handle reuse, wrapper APIs, implicit reopen, and non-owning handles can create false relations | Add `event_resource_use`, API-specific handle positions, and resource generation identity | Retain after extension |

## 4. Return-State and Shared-State Rules

| Rule | Current support | Expected coverage | Main false-positive or ambiguity risk | Required extension or constraint | Decision |
|---|---|---|---|---|---|
| `pair_return_status_to_caller_guard` | None | Callee return status bound in the target and checked in the target or its caller | A comparison may concern another value; direct conditions and switch expressions may not have a local receiver variable | Add `event_return_status`, `event_status_guard`, and `callsite_binding`; classify the guard as safety evidence rather than vulnerability evidence | Retain after extension |
| `pair_return_status_to_propagation` | None | Status values assigned, transformed, or returned across target and caller boundaries | Constants, remapped error codes, and merged values may be mistaken for direct propagation | Add `event_return_status`, `event_status_propagation`, and expression-level return binding | Retain after extension |
| `pair_shared_state_write_to_read` | None | A global or object-field write in one function affecting a later read in another function | A write-to-read relation is normally a propagation edge rather than a vulnerability endpoint pair; treating every read as a sink would greatly expand candidates | Move exact shared-field reaching definitions into evidence-neighbor propagation instead of endpoint pairing | Delete/replace |
| `pair_shared_state_write_to_operation` | None | Shared-state changes affecting a later state-dependent operation | The operation category is currently underspecified; the write may be overwritten or may concern a different object generation or field | Define security-sensitive operation classes, exact field/object binding, reaching-definition checks, and overwrite handling | Supplementary sensitivity |

## 5. Unsupported Missing-Event Rules

| Candidate rule | Why endpoint pairing is insufficient | Decision |
|---|---|---|
| `acquire_without_release` | The evidence is the absence of a release on at least one feasible exit path, not an acquire-to-event pair | Exclude from V2 pairing rules; consider a separate path-state analysis |
| `lock_without_unlock` | The evidence is an unmatched lock at function or scope exit | Exclude from V2 pairing rules; consider a separate lock-state analysis |
| `dereference_without_null_check` | Absence of a syntactic null check is not equivalent to possible nullness; contracts and correlated predicates also matter | Delete as a separate rule; use `maynull_to_deref` with guard evidence |
| `memory_access_without_bound_check` | Absence of a syntactic bounds check is not sufficient; inferred ranges, masks, container invariants, and caller constraints may establish safety | Delete as a separate rule; use index/size evidence with bound constraints |

## 6. Final Decision Summary

| Decision | Rules |
|---|---|
| Core retain | `pair_size_to_memory_extent`, `pair_index_to_memory_access`, `pair_string_to_unbounded_copy`, `pair_string_to_command`, `pair_string_to_path`, `pair_string_to_format`, `pair_string_to_sql`, `pair_numeric_to_integer_overflow`, `pair_numeric_to_divisor`, `pair_maynull_to_deref` |
| Retain after extension | `pair_free_to_use`, `pair_free_to_free`, `pair_close_to_close`, `pair_consume_to_use`, `pair_consume_to_release`, `pair_close_to_resource_use`, `pair_return_status_to_caller_guard`, `pair_return_status_to_propagation` |
| Supplementary sensitivity | `pair_numeric_to_type_conversion`, `pair_refdec_to_use`, `pair_shared_state_write_to_operation` |
| Delete/replace | `pair_refdec_to_refdec`, `pair_unlock_to_unlock`, `pair_lock_to_lock`, `pair_shared_state_write_to_read` |

The default V2 experiment must not activate rules from the last three rows until
their stated conditions are implemented and separately validated.

## 7. Activation Gates

A rule may enter the default experiment only after all applicable gates pass:

1. Both endpoints and their evidence entities are generated by the current
   anchor pack.
2. The pair is connected to the target through an argument, return value,
   target callsite, alias/object relation, or target-related shared state.
3. Object-sensitive rules preserve alias identity and object generation.
4. Control-flow order is feasible, and required guards or sanitizers remain in
   the extracted evidence.
5. At least one positive and one confounding negative unit case have been
   reviewed without using BigVul or Devign test labels.
6. The rule set is frozen before final dataset evaluation.
