---
name: formal-methods
description: Check that code follows stated rules with tools stronger than example tests - property and fuzz tests, TLA+ model checking, and (rarely) proof assistants. Use when the user asks for formal verification, a TLA+ or PlusCal spec, model checking, fuzzing or property-based tests, or when a design change to a protocol, job or lease lifecycle, recovery path, or byte-exact editing or parsing core carries a concrete correctness risk that example tests are unlikely to cover. Do not use it for routine edits to such code.
---

# Formal methods

These tools search for a counterexample to a rule you write down. Example tests check the cases someone thought of; a fuzzer or model checker checks the cases nobody thought of, within stated bounds. They are worth their cost only where a rule is crisp and a violation is expensive.

## Choosing the tool

Pick the cheapest tool that can express the rule.

- **Property and fuzz tests** suit pure or nearly pure code with a byte- or value-level contract: parsers, encoders, diffing, text replacement, path handling. Start here. In Go use native fuzzing (`func FuzzX(f *testing.F)`); in Python use Hypothesis; in TypeScript use fast-check.
- **TLA+ with the TLC model checker** suits distributed or concurrent protocols: several actors, crashes, retries, timeouts, fallbacks and at-most-once or exactly-once claims. Model the decisions, not the code.
- **Proof assistants and verifiers** (Lean, Coq, Dafny) give unbounded proofs, but cost far more. Use one only when the user asks for it or a bounded check is demonstrably not enough.

## Property and fuzz tests

1. State the oracle before writing the target: what must always be true of the output, independent of how it is computed. Good oracles are round trips, "bytes outside the changed span are untouched", "result equals a simple reference implementation", and "refusal leaves the file unchanged".
2. Seed the corpus with real inputs and with every bug you already know, including control bytes such as NUL, CRLF, empty strings and unusual indentation.
3. Run the fuzzer through Chaldea with a time box, for example `chaldea exec -- env HUYANG_FRICTION=0 go test -run '^$' -fuzz '^FuzzX$' -fuzztime 60s ./pkg`. Run one fuzz target in one package per command, because Go refuses `-fuzz` otherwise. Make every failure message in the target print its inputs losslessly: `%q` for strings and byte slices, `%d` for integers, and `%v` or `%#v` for other types that round-trip exactly. The corpus file Go writes on the job host is discarded with the job snapshot, and `--artifact` cannot return it: it takes only existing files, and a missing path or a directory makes the job end uncertain. The job log is what comes back.
4. When the fuzzer finds a failure, copy the quoted input from the job log into an `f.Add` seed, so it stays a permanent regression case. Then fix the code, not the oracle, unless the oracle was wrong.
5. The ordinary `go test` run replays the seeds, so the target keeps protecting CI without a fuzzing lane.

Reference: the `internal/workspace/literal_fuzz_test.go` targets in the Huyang repository found a partial write after a NUL byte and a wrong indentation verdict.

## TLA+ models

1. Read the code and write down the protocol as actors, messages, persisted state and failure points. Keep only state that changes a decision. A model with fewer variables finishes and is easier to review.
2. Name each requirement after what it guarantees, not the mechanism. A state predicate such as `AtMostOnce` goes under `INVARIANTS` in the `.cfg` file. A temporal formula such as `EventuallyQuiet` goes under `PROPERTIES`. A progress property usually also needs a fairness assumption in the specification, such as weak fairness (an action that stays enabled must eventually happen), because a specification that permits stuttering lets TLC report a counterexample in which nothing more happens. Report which actions any fairness assumption covers.
3. Model faults explicitly as bounded nondeterministic actions (crash, lost reply, unreadable marker) with a constant such as `MaxFaults`, so the state space stays finite.
4. Every model must be able to fail. Keep at least one configuration that reproduces the known bug or an unsafe variant, and assert that TLC reports a violation for it. A model that passes every configuration may simply not express the bug.
5. Check the model against every side of the protocol, not only the side that is easiest to observe. A reviewer once found that a model checked the client's journal while the server could still record a false refusal; the fix added a server-side ledger and its own invariant.
6. Keep bounds small (two clients and two faults usually find interleaving bugs) and report them. A passing run is reported as "no violation for 2 clients, 2 faults, N distinct states", never "proved correct".
7. When the model shows that the code is wrong, fix the code, then re-check that the fixed configuration passes and the known-bad configurations still fail.

Package the check so anyone can rerun it:

- Commit the specs with one `.cfg` file per configuration and a script that states the expected result for each (pass or a named violation).
- Pin `tla2tools.jar` by version and SHA-256 in the script. Use a system Java 11 or newer when present, and otherwise download a pinned JRE, also checked by SHA-256. Job hosts currently have no Java.
- Run the script through Chaldea with the tool cache and `TMPDIR` on disk, because TLC writes large state files. For Chaldea's script: `chaldea exec -- sh -c 'mkdir -p .cache/specs/tmp && TMPDIR=$PWD/.cache/specs/tmp CHALDEA_SPEC_CACHE=$PWD/.cache/specs sh scripts/check-specs.sh'`. A local run sets the same variables under `~/.cache/<task>/`.
- Add a CI lane that runs the script, and an option that prints counterexample traces.
- Write a short document mapping each model action and constant to the code it represents, and list what the model does not cover.

Reference: Chaldea's `specs/exec-dispatch/`, `scripts/check-specs.sh` and `docs/formal-specs.md` follow this pattern; read them before writing a new model.

## Review and reporting

The model-to-code gap is the main risk: a correct model of the wrong protocol proves nothing. Give each required independent reviewer the code and the spec together and ask whether each model action matches the code, whether any code path is missing from the model, and whether each fault branch is realistic. Agent guidance and verification of high-impact lifecycles follow the normal review tiers in `review-delegation`.

In the final report, state what was checked, under which bounds, which known-bad configurations were confirmed to fail, and which bugs the check found.
