# Defect hunt after the drain: handoff

Public path: `docs/handoffs/2026-12-25-defect-hunt-folio-insights.md`. There is no private companion.

## State

2026-12-25: a cloud session fixed the defects below, one pull request per cause. This session merged, deployed, and released nothing. Each fix has a test that failed first; for #132 that test is the CI run itself. Each head ran the full suite without gate 5, plus lint and types.

| PR | What it fixes | Base | Reviewer's replacement |
|---|---|---|---|
| #113 | read a corpus status from the job queue | `master` |  |
| #114 | match a saved discovery run to what it read | `master` |  |
| #115 | keep task IDs and reviewer decisions across runs | #114 | #153 |
| #116 | record review decisions in the selected corpus | `master` |  |
| #117 | keep the reviewer's edit when a unit or task is approved | `master` |  |
| #118 | leave decided units and tasks out of a bulk approval | #117 |  |
| #119 | follow the reviewer's unit decisions | `master` |  |
| #120 | show the extraction that is on disk now | `master` |  |
| #121 | report audit calls that failed | `master` |  |
| #122 | keep the unit editor open and its text safe | #116 |  |
| #123 | read the task tree and units as the API sends them | #122 |  |
| #124 | let shortcuts act only on their own key presses | #123 |  |
| #125 | score a book by its chapters, from the grades given | `master` |  |
| #126 | keep every task when the tree is edited | `master` | #151 |
| #127 | mint one IRI for a file name in either Unicode form | `master` | #152 |
| #128 | do not resume an extraction over changed sources | `master` |  |
| #129 | name the sources that gave no text | #128 | #154 |
| #130 | give a unit the same ID in every extraction | #128 | #155 |
| #131 | report the model calls made before a resume | #128 |  |
| #132 | pin the runner Playwright supports | `master` |  |
| #133 | list every source and what the last run did with it | #113 | #156 |
| #134 | refine long paragraphs after any blank line | `master` |  |
| #135 | ignore late answers and clear the old corpus | #124 | #157 |
| #136 | fail the run when its tasks cannot be saved | #153 |  |
| #137 | read sources that are not UTF-8 | #129 |  |
| #138 | keep an XML sentence whole | `master` |  |
| #139 | read wrapped list items and code blocks as Markdown does | `master` |  |
| #140 | refuse a held-out score on a retired split | `master` |  |
| #141 | send a source judged incomplete to adjudication | `master` |  |
| #142 | keep one matter on one side of the split | `master` |  |
| #143 | say when a save fails and keep the reviewer's work | #135 | #157 |
| #144 | approve a task's units, and show what was decided | #143 |  |
| #145 | let Enter press the focused dialog button | #144 |  |
| #146 | stack the panes on a phone | #145 |  |
| #147 | make highlighted source text readable | #146 |  |
| #148 | show the jobs and results a corpus already has | #147 |  |
| #149 | let a folder upload go through | #148 |  |
| #150 | count rejected and edited units as reviewed | #149 |  |
| #158 | compare units only with units that stay | `master` |  |
| #160 | keep the units of a repeated heading | #136 |  |
| #161 | apply the threshold options | #160 |  |

Where the last column names a pull request, merge that one instead and close mine: it holds my commits plus a correction found in review.

A local merge onto `master` of every branch here, with those replacements, passes the browser suite, and adds no failure to the Python suite.

## Merge order

2026-12-25, 15:47 UTC: the drain PRs merged into `master`. The branches built on them now include `master`.

A second session then reviewed #113 to #150 and #158. Its record is `docs/handoffs/2026-12-25-drain-1225-review.md` in #159. Follow its order, conflict resolutions, and tree hash. #160 and #161 came later, so nobody has reviewed them:

1. **First:** every PR in #159's order. #132 leads it, because `browser-a11y` fails on every viewer PR until #132 merges.
2. **Then:** #160 and #161, after a review.
3. **Last:** the two handoff PRs.

## Constraints

- Run pytest with `-m "not gate5"`. Gate 5 publishes images.
- This box lacked the `all-MiniLM-L6-v2` model, a folio-enrich checkout, and the judge CLIs. So 60 failures and 3 errors appear on untouched `master` too. Run the suite once where those exist.

## Not reached

- **fi-2 U2 Rule 3:** needs the embedding model.
- **Outlook `.msg` files:** they pass through a text reader. The fix depends on what folio-enrich's parser expects.
- **Word, PDF, and other bridge formats, end to end:** need a folio-enrich checkout.
- **Held-out leaks:** none found in the code. The sealed corpus is not in the repository, so its contents went unchecked.
- **False-positive gate:** repeated reviews of one cluster each count. Existing tests pin that, so it needs a decision.
- **"Process Corpus" always reprocesses every file:** the page sends `force=true`, which bypasses the incremental run from #103. Changing it takes away the only way to reprocess from the page.
- **"Remove file" on the Upload page:** it hides the row and leaves the file in the corpus.
- **Dead controls:** the Tasks page's flag filter and the Review page's list view do nothing.
- **Source panel for Word and PDF:** highlights use offsets into extracted text, which the panel does not have.
- **`judge_proposals collect` run again after discovery:** under the same run name stops with a conflict, because the unit spans changed. A new run name works.
- **Superseded labels:** an operator can still name a replaced annotation when verifying a judge's anchor. Decide whether to refuse it.

## Next step

Review #160 and #161. Then merge in the order above.

