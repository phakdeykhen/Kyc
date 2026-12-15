import { Fragment, type ReactNode } from "react";
import { CopyButton } from "./ui";
import { LANGUAGE_LABELS } from "../format";

// A small, dependency-free highlighter: enough to tell strings, keywords, comments and numbers
// apart in the documented languages. It never evaluates or injects HTML; tokens become spans.
const KEYWORDS = new Set([
  "const", "let", "await", "async", "function", "return", "if", "else", "throw", "new", "import", "from", "export", "for", "of",
  "def", "in", "not", "and", "or", "None", "True", "False", "true", "false", "null", "use", "foreach", "as", "curl",
]);
const TOKEN = /(\/\/[^\n]*|#(?!!)[^\n]*|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|`(?:[^`\\]|\\.)*`|\$[A-Za-z_][A-Za-z0-9_]*|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b|-{1,2}[A-Za-z][A-Za-z-]*)/g;

const COLORS = { comment: "#7d8590", string: "#a5d6ff", keyword: "#ff7b72", number: "#79c0ff", variable: "#ffa657", flag: "#d2a8ff" };

function highlight(code: string, language: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const match of code.matchAll(TOKEN)) {
    const token = match[0];
    const index = match.index ?? 0;
    if (index > last) parts.push(code.slice(last, index));
    let color: string | undefined;
    if (token.startsWith("//") || (token.startsWith("#") && language !== "php" && language !== "curl")) color = COLORS.comment;
    else if (/^["'`]/.test(token)) color = COLORS.string;
    else if (token.startsWith("$")) color = COLORS.variable;
    else if (/^\d/.test(token)) color = COLORS.number;
    else if (token.startsWith("-")) color = language === "curl" ? COLORS.flag : undefined;
    else if (KEYWORDS.has(token)) color = COLORS.keyword;
    parts.push(color ? <span key={index} style={{ color }}>{token}</span> : <Fragment key={index}>{token}</Fragment>);
    last = index + token.length;
  }
  if (last < code.length) parts.push(code.slice(last));
  return parts;
}


export default function CodeBlock({ code, language, title }: { code: string; language: string; title?: ReactNode }) {
  return (
    <div className="p-code">
      <div className="p-code-head"><span>{title ?? LANGUAGE_LABELS[language] ?? language}</span><CopyButton value={code} /></div>
      <pre><code>{highlight(code, language)}</code></pre>
    </div>
  );
}
