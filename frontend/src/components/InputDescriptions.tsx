import type { InputDescription } from '../api/types'

/** Plain-English list of what a model reads (V2-M03-T04 S-C). Display only; the text comes from the backend glossary. */
export default function InputDescriptions({ items }: { items: InputDescription[] | null | undefined }) {
  if (!items || items.length === 0) {
    return <p className="muted">Input list not recorded for this model.</p>
  }
  const missing = items.filter((i) => !i.described).length
  const count = `${items.length} input${items.length === 1 ? '' : 's'}`
  return (
    <details>
      <summary>
        What the model looks at ({count}
        {missing > 0 ? `, ${missing} without a description yet` : ''})
      </summary>
      <dl>
        {items.map((i) => (
          <div key={i.name}>
            <dt>
              <code>{i.name}</code>
            </dt>
            <dd className={i.described ? undefined : 'muted'}>{i.description}</dd>
          </div>
        ))}
      </dl>
    </details>
  )
}
