# Research model archive manifest (2026-12-04)

**What this is.** The 62 research model files from the 5-day (fd), 10-day (td) and 15-day (wf) history tests are local-only files (git ignores them, and this repository is public, so no model file is stored here). On 2026-12-04 (IST) each file was COPIED, never moved, to a safe folder outside the repository. This page lists what was copied, so the files can be found and checked later.

- Archive folder: `D:/machine learning/trademind-research-archive/models/<family>/` (outside the repository, not on GitHub).
- Originals were left where they were. Nothing was deleted, moved or retrained.
- No run-manifest JSON files sit next to these models (the source folders hold only `.joblib` files), so none were copied.
- sha256 was computed on the archived copy and compared with the appendix of `2026-11-24-research-candidates-10d-15d.md` (both file size and hash).
- Each archived file was also loaded with joblib in a scratch script kept outside the repository; every file loaded (each holds a saved model bundle, a Python dict).

## Summary

| Family | Files | Hash and size match the 2026-11-24 appendix | Load check | Source folder |
|---|---|---|---|---|
| fd_h5 | 21 | 21 of 21 | 21 of 21 ok | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| td_h10 | 21 | 21 of 21 | 21 of 21 ok | `D:/machine learning/td-run-wt/backend/data/models` |
| wf_h15 | 20 | 20 of 20 | 20 of 20 ok | `D:/machine learning/swing-trade-bot/backend/data/models` |
| **Total** | **62** | **62 of 62** | **62 of 62 ok** | |

## fd_h5

| Archived file | Bytes | sha256 | Matches appendix | Source folder |
|---|---|---|---|---|
| `models/fd_h5/fd_h5_20230630_v1.joblib` | 1,050,794 | 5041e57ef1f43f604cb7b9ac18ea5c9ab51eebc5a0a9b7a64a2ec2f696c4c02a | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20230728_v1.joblib` | 1,075,690 | 55c51c0066ffaba3d200f817cd840bfbe13c91a8302fe3e9afa7a9054f29057f | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20230825_v1.joblib` | 1,122,554 | 2133918bcf147f6c3586ecf90bf5b23ee61110e714c0e1d0a9c0c97442ddf3f7 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20230922_v1.joblib` | 1,153,322 | f7bf4fff2cb2faffb8589a407140d82644b68821870090d4d953210ba0b050b7 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20231020_v1.joblib` | 1,151,690 | 7bd7d7e2b940d1532c98ce08318ea6f73630e0956cb63c2c981ec69955093f45 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20231117_v1.joblib` | 1,121,274 | 0d917838462c6db2d6076ee6b2c5f1cf5bc2a7d9e00abb09e18e7adcadf77459 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20231215_v1.joblib` | 1,133,114 | 641f484cf2d1b49580cf9aed9cf09804a1d4e570280ebfd4ddecc3a156b435df | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240112_v1.joblib` | 1,163,242 | 66eb8f29df9d25580291dcb2dd4c531c11cd418d3a9e92cdbba762fff1bb74ba | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240209_v1.joblib` | 1,178,394 | b9aee220bcdae1f20613f8b7673835d0b1083e61aef37c5653294c0bfd0a6b5f | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240308_v1.joblib` | 1,196,810 | cd348d1110bd502dca99c48f918ea52b7e0f427250b7df1a7888a882fe02c04e | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240405_v1.joblib` | 1,199,450 | f976c91e2e5443a6023d3aeba0922dedc4bb32adbd2afa9d2c79c609711021fc | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240503_v1.joblib` | 1,188,202 | a7d48f0d3a1bfb8c48ebed3302d26bfb85df98975d38f202395398295a324a6f | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240531_v1.joblib` | 1,185,306 | 516bd667665987d9ca0e6e94878d14127133904292f8c32839f9b0ba753e837e | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240628_v1.joblib` | 1,182,826 | 84767a035cb0f1594b8e3b17ff61b26fd4102e8c435a39334e2f6037bf48c9d6 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240726_v1.joblib` | 1,196,506 | ce34b523fe6db1482701a745c8ba39c87bc0d977f9e8a278a0d510222db1654b | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240823_v1.joblib` | 1,199,338 | 7b72946cf4f31f9e0b2d29c02e110548d02d7c26c946474213101932b6139091 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20240920_v1.joblib` | 1,193,146 | ef7c3a0cf610194c389b033973e575af538b8ab6c96e310ee7a6ed3f89e08372 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20241018_v1.joblib` | 1,219,018 | f16302a01733f0e38ef3114ad9fdcfc6ecd8c624f3187e9dd5cbdcbaf1683b02 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20241115_v1.joblib` | 1,205,402 | eb0673fd4dd392dbed2fc845cc66c93a8b1e849f91f08990d80ca7958f6aad41 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20241213_v1.joblib` | 1,246,938 | 0e93ad2c2ad460845198f6bbabeaf3410c13c620cf08cb03ad9c89b8d5cb142c | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |
| `models/fd_h5/fd_h5_20250110_v1.joblib` | 1,248,922 | 270e4c27933fb30fcb23486877fca1d0b1d62e770eb8b990bfc8ed0b74971b52 | yes | `D:/machine learning/swing-trade-bot/.claude/worktrees/fd-tag/backend/data/models` |

## td_h10

| Archived file | Bytes | sha256 | Matches appendix | Source folder |
|---|---|---|---|---|
| `models/td_h10/td_h10_20230630_v1.joblib` | 1,129,889 | 36efc858a1de979a56c77b97cf5bbfad6a020c9d67c039502767d7493194b145 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20230728_v1.joblib` | 1,117,521 | 467137d6f7118db82be8503f3ffb45d63f2c5929c71025468b169b34127f1abf | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20230825_v1.joblib` | 1,165,665 | 8ae3c8429a496009675c43667bd48fba61b60ac0e64f40d376c54ba790124b66 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20230922_v1.joblib` | 1,153,105 | d003c3da1423887f2c9704a02783786507ff917ee0c5a0f0b5a35acbcd9dc23d | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20231020_v1.joblib` | 1,147,057 | 808f5e9ca26f0a2a795a38473ae8665430c0381c1b0b23c20c71903f57575e0e | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20231117_v1.joblib` | 1,168,193 | 270d791acfa0db35c4a44392bc14684fbfdeb28ca24894e7319b04c1f4263b87 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20231215_v1.joblib` | 1,185,041 | e591bcffadb5e73a067f5600129889b2f06a920ff95102593958898ae924f0a3 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240112_v1.joblib` | 1,199,761 | 829ff578610ae389d7eebb1994553439c9e85319f3c5d2a02636d34baaf18c67 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240209_v1.joblib` | 1,208,337 | 6ddf3560f1e2a16cb747315ca8b05644cc9d7415e324ec5d0948ce3481b17fc5 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240308_v1.joblib` | 1,255,665 | b61108219256b636e69917cfea7516dd17ee076013193f24d69d3252e6f48175 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240405_v1.joblib` | 1,268,289 | 4aabc85adcd3b9f90c006a82a008ca67623058c211bf878903bfd2eaa6db2ad0 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240503_v1.joblib` | 1,277,041 | 0f7d232dd1502b932949e59e101b5b2d79a3d39e028f496637c6a147ace5c93b | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240531_v1.joblib` | 1,249,777 | 13b96c3ec50dc88955b0bc4b1c7f54a2ac08851aec8dd84f280efa89d00d7e79 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240628_v1.joblib` | 1,221,409 | bb267e5ad518895bec2607d19d57f1b49924cf7843c1212ce07fecfddfa6ac92 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240726_v1.joblib` | 1,219,825 | e9e6502b0ddcb546328d2bde96c455296d862bf60534780cd9302a6ffc9f9cfc | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240823_v1.joblib` | 1,210,721 | 965d89bb715ffcc226f821ec5e2ca841f749f7a9d44cf633a26803a32d30558a | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20240920_v1.joblib` | 1,239,793 | 9b57222e12e668b2b1da7dcaab584c01cd071c53b3772b870f94d80c85526180 | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20241018_v1.joblib` | 1,252,737 | 7e56178b999278474d7fbf04caedc85caa24d3050558f91268e0c22e7802bf9f | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20241115_v1.joblib` | 1,251,969 | ec55436329afe5267c830dc0290e2a68993ae6516c10052c8839b058b5bcdd4c | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20241213_v1.joblib` | 1,240,337 | f6c1c1b3550c530d94e328a709cc738cf6ef832a4c077e850778c7f465d6b8ae | yes | `D:/machine learning/td-run-wt/backend/data/models` |
| `models/td_h10/td_h10_20250110_v1.joblib` | 1,296,641 | 82cd4e00b3b06dcd3879a6663220eb29f216c84775fab1bf2ee4d9d016128e85 | yes | `D:/machine learning/td-run-wt/backend/data/models` |

## wf_h15

| Archived file | Bytes | sha256 | Matches appendix | Source folder |
|---|---|---|---|---|
| `models/wf_h15/wf_h15_20250131_v2.joblib` | 1,281,857 | ecf4e1b8445f3e9b6784fc77ac1b75ff839444c30b1a316eadbe65a3097898e4 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250228_v2.joblib` | 1,294,321 | 8667a4239984ffb7f6b8ee9787aada07368aab6dde66b903137258b68c9d1be8 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250328_v2.joblib` | 1,293,617 | 33226182135a81b1969e5e111f78d0c66776e95a4c0df3ecd00e224c69fb8ab9 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250425_v2.joblib` | 1,318,769 | 34bbb6ce26c5ed3452a09ea29b1363e91be37231c97500ed167d478be11faed5 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250523_v2.joblib` | 1,307,329 | 4a2884bf086b9efd0f19dfe9511b4004f5ea72cd4bbe4f84e7c86f13883968ad | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250620_v2.joblib` | 1,302,113 | ad28e28b08a6b29960b314ca907988e45206ba676c323e3b04a7e99070194561 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250718_v2.joblib` | 1,314,913 | 5de92fdda57a7325b03cbac170e4dabd0b8a608c91071158ce69fdff4fd087b8 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250815_v2.joblib` | 1,324,673 | 4d6a55187ce683ad1de45ab33ba8b9aafa24d6069a23824cf858ad756928a099 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20250912_v2.joblib` | 1,326,977 | fa381bb58ce3ce7c22277d0cc0b45075de869bed1154884b635f062f80de8368 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20251010_v2.joblib` | 1,334,433 | fbb199618f49545e289f9ebe503f43ed2cc9dce7eb6bc8b21217062283d38fce | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20251107_v2.joblib` | 1,329,073 | 7af8880c4b165dbae5f64af70b970c0540420c9802a1e746c8edd6f2ab44b967 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20251205_v2.joblib` | 1,330,993 | 5f78b017bdaaf30a97c213b8eca30b078aeb339410b3229d3de808c934746bf8 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260102_v2.joblib` | 1,333,793 | 616e0b3523ef3988e62ad2fd9fe30ebfe40f4fb7b9a2a141ca368107cfc56a60 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260130_v2.joblib` | 1,335,009 | 1b514f3ddec54be9e1e55e9dc01b63f49e31171c0a850f6ca73c7b8865be2481 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260227_v2.joblib` | 1,339,041 | e376b78a8d6ead1b51091a9530d3ce2494f051601f9f54ea2e3d9dff247a1064 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260327_v2.joblib` | 1,344,433 | 576f4cc2c3a722ed202aa1efec49654cc59cce7dfd845f868fbe53c90fe2ef44 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260424_v2.joblib` | 1,340,305 | 734bf716cc50890f298322cf1b9fab4e4b2a4c2440da9b38f5157840c5b6ac9d | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260522_v2.joblib` | 1,346,529 | f24564442a4827d4cb4588830e888a4c5fd98b2ff19b079630cd3eb5f7fad2d8 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260619_v2.joblib` | 1,341,153 | 54de4e59987fd6b7fb4d6dc784187dac467000134c578a01c5f10615a4a6dd44 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
| `models/wf_h15/wf_h15_20260717_v2.joblib` | 1,338,817 | 8b8c2c5055bed61f869b5a6ea34bf663e35c2e6cbc976911f7e94c9962d2afc2 | yes | `D:/machine learning/swing-trade-bot/backend/data/models` |
