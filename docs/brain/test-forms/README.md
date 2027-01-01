# Test forms: the rules, signed before the test

A new research test writes its rules here before it runs. One file per test, `<test id>.json`, checked by
`backend/src/swing_trade_ml/ml/signed_forms.py`.

1. Write the form on a branch. Every field is required; an unknown or repeated field is refused.
2. Show it to the owner. After a yes, `propose_signature(...)` adds one line to `SIGNED-FORMS.jsonl` with the form's
   fingerprint and the owner's words.
3. **The owner's merge is the signature.** Until the line is on `main`, `require_signed(...)` refuses the test.

Never edit a signed form or the record. Changed rules are a new form with a new test id.
Today this is a check that a test can ask for; no test tool is forced to ask yet.

| Field | What to write |
|---|---|
| `form` | `"form-v1"` |
| `test_id` | The file name without `.json` |
| `question` | One question the test answers |
| `pass_mark` | List of `{measure, rule, value}`; `rule` is `above`, `at_least`, `below` or `at_most`. All must hold |
| `data` | Which data and where it comes from |
| `first_day`, `last_day` | First and last decision day. Results run up to `horizon_days` trading days longer |
| `stocks` | Which stocks |
| `horizon_days` | Trading days, 1 to 15 |
| `costs` | Every cost by name with its number |
| `comparisons` | From `every_stock`, `random_five`, `strongest_risers`, `nifty50`, `cash` |
| `minimum_cases` | Fewer finished cases than this is inconclusive, never a pass |
| `inconclusive_when` | Any other reason for no verdict |
| `one_run` | `true` |

Rules signed before 2027 stay valid as they are and need no form; `backend/tests/test_signed_forms.py` pins them.
