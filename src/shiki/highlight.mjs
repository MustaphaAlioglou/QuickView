// Only bundled grammars load. Custom themes arrive as filtered colour data.
import { readFileSync } from 'node:fs'
import { bundledLanguages, bundledThemes, codeToTokens } from 'shiki'

const { text, languages, theme } = JSON.parse(readFileSync(0, 'utf8'))
const lang = languages.find(name => Object.hasOwn(bundledLanguages, name))
const custom = theme && Array.isArray(theme.tokenColors)
if (!lang || (!custom && !Object.hasOwn(bundledThemes, theme))) process.exit(1)

const { tokens, fg } = await codeToTokens(text, { lang, theme })
const styles = []
const spans = []
for (const line of tokens) {
  for (const { content, offset, color } of line) {
    if (!color || color === fg || !content.trim()) continue
    let index = styles.indexOf(color)
    if (index < 0) index = styles.push(color) - 1
    // Shiki and QTextCursor both count UTF-16 units.
    spans.push([offset, content.length, index])
  }
}
// Settings and file previews both keep Pygments when no rule matches.
if (!spans.length) process.exit(1)
process.stdout.write(JSON.stringify({ styles, spans }))
