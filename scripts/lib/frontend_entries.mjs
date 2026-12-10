const rawTextTags = new Set(['script', 'style', 'title', 'textarea', 'xmp', 'iframe', 'noembed', 'noframes', 'noscript']);

function htmlAttributes(source) {
  const attributes = new Map();
  for (const [, name, doubleQuoted, singleQuoted, unquoted] of source.matchAll(
    /([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g,
  )) {
    const key = name.toLowerCase();
    if (!attributes.has(key)) attributes.set(key, doubleQuoted ?? singleQuoted ?? unquoted);
  }
  return attributes;
}

// Walk the Vite document's tags without interpreting examples inside comments, text, or templates.
export function localModuleScriptPaths(html, { skipViteIgnored = false } = {}) {
  const tags = /<!--[\s\S]*?(?:-->|$)|<(\/?)([a-z][\w:-]*)(?=[\s/>])((?:"[^"]*"|'[^']*'|[^"'<>])*)>/gi;
  const documentUrl = new URL('http://frontend.invalid/');
  const entries = [];
  let baseUrl = documentUrl;
  let foundBase = false;
  let templateDepth = 0;
  for (let match; (match = tags.exec(html));) {
    const [, closing, name, openingAttributes] = match;
    if (!name) continue;
    const tag = name.toLowerCase();
    if (tag === 'template') {
      templateDepth = Math.max(0, templateDepth + (closing ? -1 : 1));
      continue;
    }
    if (closing) continue;
    if (tag === 'plaintext') break;
    if (rawTextTags.has(tag)) {
      const endTag = new RegExp(`</${tag}(?=[\\s/>])[^>]*>`, 'gi');
      endTag.lastIndex = tags.lastIndex;
      if (!endTag.exec(html)) break;
      tags.lastIndex = endTag.lastIndex;
    }
    if (templateDepth || (tag !== 'script' && tag !== 'base')) continue;
    const attributes = htmlAttributes(openingAttributes);
    if (tag === 'base') {
      if (!foundBase && attributes.has('href')) {
        foundBase = true;
        const href = attributes.get('href') ?? '';
        if (URL.canParse(href, documentUrl)) {
          const candidate = new URL(href, documentUrl);
          if (candidate.protocol !== 'data:' && candidate.protocol !== 'javascript:') baseUrl = candidate;
        }
      }
      continue;
    }
    const src = attributes.get('src');
    if (attributes.get('type')?.toLowerCase() !== 'module' || !src
        || (skipViteIgnored && attributes.has('vite-ignore')) || !URL.canParse(src, baseUrl)) continue;
    const url = new URL(src, baseUrl);
    if (url.origin === documentUrl.origin) entries.push(decodeURIComponent(url.pathname));
  }
  return entries;
}
