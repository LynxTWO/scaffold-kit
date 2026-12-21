# Optional exact local acceptance evidence

Plain `kit_audit.py --ready` still checks document structure, including existing
manual procedures. It does not run or endorse a check. To resolve local
`gate: <id>` references, add `--gate-record ./gates.json`, using an explicit
copy of the trusted project calibration. The auditor reads it as data and
does not execute its commands. A disabled, unapproved, missing or ambiguous
gate is a finding. The local file cannot verify CI, manual results or a
capability category; review those separately rather than treating them as runs.

For opt-in ADC run evidence, additionally supply `--run-record <summary.json>`,
`--repo-binding <repo-binding.json>`, `--source-commit <full clean commit>` and
`--environment-fingerprint <expected gate fingerprint>`. Obtain the current
clean commit, binding and intended environment independently, not by copying
them out of the receipt being checked. Only use trusted local records: this is
a consistency check, not signed attestation or proof of human acceptance.
`--json` adds per-criterion evidence statuses and reasons only in this mode.
A routing receipt, an older run without coverage, a stale run, an exit-zero
command that tested nothing, and a different project cannot close a criterion.

For a disposable reading-list example, write a confirmed requirement and one
acceptance row for adding the same title twice and retaining exactly one
entry. The reviewed local check should assert that behavior and emit
`ADC-ACCEPTANCE-PASS <criterion_sha256> 1` only after that assertion passes.
The criterion fingerprint in audit evidence is computed from the active
brief filename, acceptance row cells and confirmed requirement rows, so an
unchanged ID cannot make changed intent look verified. ADC requires the
separate literal `acceptance_evidence: true` gate opt-in and retains existing
command approval requirements. A pass marker must be produced by the exact
reviewed test, not scraped from arbitrary activity or hard-coded after a run.
Try the check on the original clean revision, then remove duplicate rejection
and commit again. Audit the first receipt against the new revision before
rerunning; it is stale. Execute the reviewed check, retain its failure, repair
the behavior and retain a new run. Preserve earlier evidence; use the finding
to reopen only this criterion, not to revise the requirement silently. Writing
a report into the existing ignored run store need not change the source; edits
to tracked planning documents still require evidence for their new revision.

When two criteria share a gate, each needs its own positive result. If one
scenario was skipped, keep its row pending even if the command succeeded.
Link the receipt by S-ID outside the checked cells so the link itself does
not rewrite the criterion. The auditor requires one environment per gate,
one unambiguous marker per checked digest and no more than 64 markers per
gate. Each count must be an integer from 1 to 999999. A missing or conflicting
result for one criterion leaves an independently supported peer intact.
Older ADC runs sampled log excerpts. Rerun a gate with the full-log reader
if an omitted marker could change the decision.

A separate `--manual-record` is optional. Supply it with `--repo-binding` and
`--source-commit` under `--ready`; no gate or run record is needed for this
case. A version-1 object has a matching `repository_id`, `source_commit` and
`results` list. The selected result names the `criterion`, its
`criterion_sha256`, the recorded `steps` and `observed` result,
`recorded_by`, `result_location` and `outcome` (literal `pass` for a
successful observation). A complete result is identified as a manual
observation, not a machine run or owner approval. No described steps are
executed and no locations in the record are followed. Missing, duplicate,
stale and failed records do not close the criterion. Without the optional
flag, the standalone audit still accepts a structurally valid manual plan.

Run the complete disposable example from a Scaffold checkout with a reviewed
ADC checkout: `python3.12 -B design/paired-acceptance-demo.py /path/to/adc`.
It uses one local synthetic Git repository, confirms its single fictional
gate only, and leaves the receipts in the temporary location it prints. The
demo derives both expected fingerprints before running ADC, from the
reviewed gate and the intended subprocess environments. It differs only in
the inherited time zone, keeping the source and gate definition unchanged.
A/A and B/B support the criterion; expected A against the passing B receipt
is rejected specifically because the run environment is not verified. The
demo also checks dry run (no receipt), stale evidence, failure, and recovery,
and verifies that recording the review does not alter the original summaries.
The gate fingerprint describes the selected environment variables, not the
entire host or the authenticity of evidence.

In either evidence mode, every active acceptance row without a matching result
is reported as unverified. A manual record does not close a different local
or CI check, and a local run does not close an unrecorded manual step.
