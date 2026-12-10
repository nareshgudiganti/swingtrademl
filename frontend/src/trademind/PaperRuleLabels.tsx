// E-d: which time-stop rule a paper result was made under, and which production rules the simulation leaves out.
// Display only: the words come from the server (services/paper_rule_labels.py); nothing is worked out here.
// The simulation runs on the Brain's plan (a session count); the app's own v1 paper trades use calendar days. The two
// are labelled apart so results under different rules are never mixed.
import { Card } from './ui'
import type { RuleLabel, RulesBlock } from './paperForward'

/** One rule as a single line, e.g. "15 sessions (brain-plan:v1)". */
export function RuleText({ rule }: { rule: RuleLabel }) {
  return <span data-testid="paper-rule-text">{rule.text}</span>
}

/** The rule block of the Today tab: this run's time stop, the v1 time stop it is never compared with, a warning
 *  when the run holds more than one rule version, and the production rules the simulation leaves out. */
export function RuleLabels({ rules }: { rules?: RulesBlock | null }) {
  if (!rules) {
    return (
      <Card title="Rules these results used" sub="Not sent by this server">
        <p className="tm-dim" data-testid="paper-rules-missing">The time-stop rule is not recorded for this observation.</p>
      </Card>
    )
  }
  return (
    <Card title="Rules these results used" sub="Results under different rules are never mixed">
      <dl className="tm-dl" data-testid="paper-rules">
        <dt>Time stop of these results</dt>
        <dd data-testid="paper-rule-this"><RuleText rule={rules.this_run} /></dd>
        <dt>The app's own paper trades (v1)</dt>
        <dd data-testid="paper-rule-v1"><RuleText rule={rules.v1} /></dd>
      </dl>
      <p className="tm-dim">{rules.note}</p>
      {rules.mixed && (
        <p className="tm-warn" data-testid="paper-rules-mixed">
          This observation holds results under more than one rule ({rules.versions.join(', ')}). Do not add or compare them as one result.
        </p>
      )}
      <h4>App rules this simulation does not apply</h4>
      <ul data-testid="paper-rules-not-applied">
        {rules.not_applied.map((x) => <li key={x}>{x}</li>)}
      </ul>
      {!rules.not_applied_recorded && (
        <p className="tm-dim">This is the list of rules the simulation never models; the run stored no list of its own yet.</p>
      )}
    </Card>
  )
}
