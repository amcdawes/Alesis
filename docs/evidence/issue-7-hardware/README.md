# Issue 7 hardware evidence assessment

## Recorded frames

The [identity record](all-candidates-summary.json#L2-L6) reports a QS6
revision `0200`. The [initial baseline](02-initial-baseline-received.syx) is a
408-byte Program Edit Buffer frame. The candidate records contain actual
baseline, value-64 read-back, and restored frames:

| Candidate | Recorded baseline → test | Record |
| --- | --- | --- |
| Filter Cutoff | 38 → 64 | [frames](all-candidates-summary.json#L10-L34) |
| Amp Attack | 10 → 64 | [frames](all-candidates-summary.json#L37-L61) |
| Amp Decay | 99 → 64 | [frames](all-candidates-summary.json#L64-L88) |
| Amp Sustain | 0 → 64 | [frames](all-candidates-summary.json#L91-L115) |
| Amp Release | 33 → 64 | [frames](all-candidates-summary.json#L118-L142) |

The recorded frame hashes match the embedded frames, and each restored frame
equals its baseline. These comparisons do not independently establish what the
instrument panel displayed.

## Reported endpoints and gaps

The [endpoint summary](endpoint-summary.json) reports matching tests at 0 and
99 for each candidate, but the eight changed endpoint read-backs are recorded
as hashes, not actual frames in this evidence directory. The other two endpoint
hashes match the unchanged baseline: [Amp Decay at 99](endpoint-summary.json#L77-L80)
and [Amp Sustain at 0](endpoint-summary.json#L97-L100). Endpoints and a
midpoint do not establish read-back decoding across the full range.

The [initial Cutoff attempt](summary.json#L20-L33) reports an uncertain
87-bit decode. Its read-back hash is the same as the frame later reported as
64 in the [candidate summary](all-candidates-summary.json#L24-L29); these
records do not document an independent review resolving the discrepancy.

The evidence directory does not document independently attributed panel
observations or an independent decoder review. The address and decoded-value
fields are reported results, not sufficient independent confirmation of a
decoder. Consequently, no candidate's full 0–99 range is established here for
issue #9's verified read-back. Existing endpoint frames, panel observations,
decoder definition, and review records, if preserved elsewhere, should be
examined before proceeding. No new hardware test is implied by this assessment.
