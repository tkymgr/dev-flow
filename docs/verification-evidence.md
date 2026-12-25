# Recording verification results

**English** | [日本語](verification-evidence.ja.md)

[README](../README.md) · [Workflow guide](dev-flow-overview.md)

For new runs, Planner identifies the behavior to preserve and whether the baseline can be tested. Builder records results. Reviewer checks the evidence, and Commit Prep carries the before-and-after results into the PR’s `テスト` (Tests) section.

## Report format

**Keep the Japanese headings, field names, and status values exactly as shown.** The validator matches them literally. Write descriptions and results in English if you prefer. The code fences below display examples. Copy only the contents into the report and indent required bullets by at most three spaces.

Start with `## テスト結果` (Test results) and include all five subsections.

| Required subsection | What to record |
|---|---|
| `変更前の確認` | Existing behavior at the baseline commit. Include the commit ID and the test target. |
| `変更後の自動テスト` | Automated test results for the final diff. |
| `ソース比較` | Reference source, comparison target, and matches or differences. |
| `ブラウザ・実機での確認` | Screens and interactions actually checked in a browser or on a device. Put planned manual work in a separate checklist. |
| `未確認事項` | Outstanding checks. Write `なし` if none remain. |

For each of the first four sections, choose one `状態` (status).

- `実施` means you performed the check, even if it failed. Record the target (`対象`) and result (`結果`). Include the command (`コマンド`) for tests or the reference (`比較元`) for source comparisons.
- `未実施` means you did not run the check. Give the reason (`理由`).
- `対象外` means the check does not apply. Explain why in `理由`.

Repeat the command and result lines as needed. Commit Prep copies Builder’s targets, commands, and results in order, including duplicates and failures. It can append checks performed on the host. Before publication, dev-flow compares the PR’s Tests section with the latest Commit Prep record. Missing evidence stops publication, including when you supply a manually edited `--body`.

## Example with a user interface

The baseline test catches an empty contact form submission. The fix passes automated tests, but a device check is still pending.

```markdown
## テスト結果
### 変更前の確認
- 状態: 実施
- 対象: Contact form at baseline commit abc1234
- コマンド: python3 -m unittest tests.test_contact_form
- 結果: 1 of 5 tests failed. The error for an empty message differed from the expected text.
### 変更後の自動テスト
- 状態: 実施
- 対象: Contact form with the final diff
- コマンド: python3 -m unittest tests.test_contact_form
- 結果: All 5 tests passed.
### ソース比較
- 状態: 実施
- 比較元: Contact form at baseline commit abc1234
- 対象: Contact form CSS with the final diff
- 結果: Input and button styles match the baseline.
### ブラウザ・実機での確認
- 状態: 未実施
- 理由: No test device was available.
### 未確認事項
Error message on a physical device when the message body is empty.

## 実機確認
- [ ] Open the contact form on an iPhone and submit an empty message. Verify that an error appears.
```

## Example without a user interface

A new CLI command has no baseline equivalent and needs no device checks.

```markdown
## テスト結果
### 変更前の確認
- 状態: 対象外
- 理由: The new command does not exist in the baseline commit.
### 変更後の自動テスト
- 状態: 実施
- 対象: Argument validation for the new command
- コマンド: python3 -m unittest tests.test_cli
- 結果: All 3 tests passed.
### ソース比較
- 状態: 対象外
- 理由: No reference source was specified for comparison.
### ブラウザ・実機での確認
- 状態: 対象外
- 理由: This CLI change has no graphical interface.
### 未確認事項
なし
```

Older runs resume with their saved format. When revising a published PR, retain manual additions and checkbox states and update the Tests section with the latest evidence.
