# OBSCURA RAIN — Bug registry (closed)

B1-B7 are all fixed. This is the record of the round-based workflow.

Status: `OPEN` → `IN_REVIEW` (coder fixed, removed marker, tests pass) → `VERIFIED` (tester checked diff + tests) · `WONTFIX` (human decision, see DECISIONS.md)

| ID | Severity | Summary | Failing test(s) | Status |
|---|---|---|---|---|
| B1 | Low (was Medium) | Narrow terminals: menu values, title, borders and footer clipped. Footer part finished as issue #2 in PR #6 | TestCompactMenu.test_footer_quit_hint_not_clipped | VERIFIED |
| B2 | Medium | Short terminals (rows<=11): bottom border/footer clipped | TestLayoutBugs.test_short_terminal_menu_keeps_bottom_border | VERIFIED |
| B3 | Low-Med | CLI empty/whitespace value silently picks first option (`--theme=`, `--speed ""` -> Slow) | TestPick.test_empty_value_is_rejected, TestPick.test_whitespace_only_value_is_rejected, TestMainCli.test_empty_equals_value_is_rejected, TestMainCli.test_whitespace_value_is_rejected | VERIFIED |
| B4 | Low | CLI ambiguous prefix silently picks first match (`c`, `b`, `a`) | TestPick.test_ambiguous_prefix_is_rejected | VERIFIED |
| B5 | Low | POSIX `read_keys`: split ESC chunks not reassembled; CSI params leak chars | TestReadKeysPosix.test_escape_sequence_split_across_reads | VERIFIED |
| B6 | Low | POSIX `Terminal.__enter__`: non-tty stdin raises uncaught exception | TestTerminalPosix.test_posix_enter_without_tty_should_not_crash | VERIFIED |
| B7 | Latent | `_grad` with one stop returns `[]` instead of n copies | TestGrad.test_single_stop_still_produces_n_colors | VERIFIED |

## After round 1
New bugs are GitHub issues, not rows in this file. All issues filed so far are closed:

| Issue | Fixed in |
|---|---|
| #1 | PR #3 |
| #2 (B1) | PR #6 |
| #4 | PR #5 |
| #8 | PR #10 |
| #9 | PR #11 |
| #13 | PR #16 |
| #14 | PR #17 |
| #15 | PR #18 |
| #19 | PR #20 |
| #23 | PR #30 |
| #24-#27 | PR #31 |
| #28 | PR #32 |
| #29 | PR #33 |
| #34 | PR #35 |
