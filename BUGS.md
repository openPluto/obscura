# OBSCURA RAIN — Bug registry

Status: `OPEN` → `IN_REVIEW` (coder fixed, removed marker, tests pass) → `VERIFIED` (tester checked diff + tests) · `WONTFIX` (human decision, see DECISIONS.md)

| ID | Severity | Summary | Failing test(s) | Status |
|---|---|---|---|---|
| B1 | Low (was Medium) | Round 1 fixed values, title and borders. Remaining: footer still clipped at 31-39 cols when the selected wall name is short (Hex Dump at 34 cols ends in `M/Esc  Q`) | TestCompactMenu.test_footer_quit_hint_not_clipped | OPEN (changes requested, round 1) |
| B2 | Medium | Short terminals (rows<=11): bottom border/footer clipped | TestLayoutBugs.test_short_terminal_menu_keeps_bottom_border | VERIFIED |
| B3 | Low-Med | CLI empty/whitespace value silently picks first option (`--theme=`, `--speed ""` -> Slow) | TestPick.test_empty_value_is_rejected, TestPick.test_whitespace_only_value_is_rejected, TestMainCli.test_empty_equals_value_is_rejected, TestMainCli.test_whitespace_value_is_rejected | VERIFIED |
| B4 | Low | CLI ambiguous prefix silently picks first match (`c`, `b`, `a`) | TestPick.test_ambiguous_prefix_is_rejected | VERIFIED |
| B5 | Low | POSIX `read_keys`: split ESC chunks not reassembled; CSI params leak chars | TestReadKeysPosix.test_escape_sequence_split_across_reads | VERIFIED |
| B6 | Low | POSIX `Terminal.__enter__`: non-tty stdin raises uncaught exception | TestTerminalPosix.test_posix_enter_without_tty_should_not_crash | VERIFIED |
| B7 | Latent | `_grad` with one stop returns `[]` instead of n copies | TestGrad.test_single_stop_still_produces_n_colors | VERIFIED |

## Notes
- Root causes, approximate lines and suggested fixes are in `CODER_PROMPT.txt`.
- Optional cleanup (no test, no bug ID): dead `_spawn(initial=False)` branch; help/docstring says "Esc quit" but Esc closes open menu; Windows `GetStdHandle` lacks restype/argtypes.
- New bugs found by tester get the next free ID (B8, B9, ...).
