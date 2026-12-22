import { Button } from 'antd';
import { useMemo, useState } from 'react';
import { Copy } from 'lucide-react';

function displayJson(json: string) {
  // Format lexical tokens directly, preserving number lexemes and escaped strings.
  if (json.length > 100_000) return json;
  const tokens = json.match(/"(?:[^"\\]|\\[\s\S])*"|[{}[\],:]|[^\s{}[\],:"]+/g) ?? [];
  let depth = 0;
  const line = () => '\n' + '  '.repeat(depth);
  return tokens.map((token, index) => {
    const next = tokens[index + 1];
    const previous = tokens[index - 1];
    if (token === '{' || token === '[') {
      depth++;
      return token + (next === '}' || next === ']' ? '' : line());
    }
    if (token === '}' || token === ']') {
      depth = Math.max(0, depth - 1);
      return (previous === '{' || previous === '[' ? '' : line()) + token;
    }
    if (token === ',') return token + line();
    if (token === ':') return ': ';
    const kind = token.startsWith('"') ? (next === ':' ? 'key' : 'string') :
      /^-?\d/.test(token) ? 'number' : 'literal';
    return <span key={index} className={`evidence-json-${kind}`}>{token}</span>;
  });
}

export function NormalizedEventPanel({ json }: { json: string }) {
  const [message, setMessage] = useState('');
  const formatted = useMemo(() => displayJson(json), [json]);
  return <section className="evidence-surface">
    <div className="evidence-toolbar"><h3>Normalized JSON</h3><Button size="small" icon={<Copy size={14} />} onClick={async () => {
      try {
        await navigator.clipboard.writeText(json);
        setMessage('Đã sao chép JSON.');
      } catch {
        setMessage('Không thể truy cập clipboard.');
      }
    }}>Sao chép JSON</Button></div>
    {message && <p className="evidence-muted" role="status">{message}</p>}
    <pre className="evidence-json" tabIndex={0} aria-label="JSON chuẩn hóa">{formatted}</pre>
  </section>;
}
