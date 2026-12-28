import DOMPurify from 'dompurify'
import { marked } from 'marked'

marked.setOptions({ gfm: true, breaks: true })

export function renderMarkdown(source?: string | null): string {
  if (!source?.trim()) return ''
  const rendered = marked.parse(source, { async: false }) as string
  return DOMPurify.sanitize(rendered)
}
