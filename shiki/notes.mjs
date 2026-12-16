// Optional, offline rendering. No page scripts or external resources.
import { readFileSync } from 'node:fs'

const { blocks, bg, fg } = JSON.parse(readFileSync(0, 'utf8'))
let remaining = 320 * 1024
const rendered = []
for (const [kind, source] of blocks) {
  try {
    let output
    if (kind === 'mermaid') {
      const { renderMermaidSVG } = await import('beautiful-mermaid')
      const svg = renderMermaidSVG(source, { bg, fg })
      output = '<img alt="Diagram" src="data:image/svg+xml;base64,' + Buffer.from(svg).toString('base64') + '">'
    } else {
      const { default: katex } = await import('katex')
      output = katex.renderToString(source, {
        output: 'mathml', displayMode: kind === 'display', trust: false, maxSize: 8, maxExpand: 250
      })
    }
    if (output.length > remaining) throw new Error('Preview limit')
    remaining -= output.length
    rendered.push(output)
  } catch {
    rendered.push(null)
  }
}
process.stdout.write(JSON.stringify(rendered))
