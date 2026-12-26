import { Children, isValidElement, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy } from "lucide-react";

function CodeBlock({ children, language }) {
  const [copyLabel, setCopyLabel] = useState("Copy code");
  const code = String(children);
  const languageLabel = language
    ? `${language[0].toUpperCase()}${language.slice(1)}`
    : "Code";

  async function copyCode() {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard access is unavailable.");
      }
      await navigator.clipboard.writeText(code);
      setCopyLabel("Copied");
    } catch {
      setCopyLabel("Copy failed");
    }
  }

  return (
    <div className="markdown-code-block">
      <div className="markdown-code-header">
        <span>{languageLabel}</span>
        <button
          aria-label={copyLabel}
          className="markdown-code-copy"
          onClick={() => void copyCode()}
          type="button"
        >
          {copyLabel === "Copied" ? <Check size={14} /> : <Copy size={14} />}
          {copyLabel}
        </button>
      </div>
      <pre><code>{code}</code></pre>
    </div>
  );
}

function getCodeChild(children) {
  return Children.toArray(children).find(isValidElement);
}

export function MarkdownMessage({ content }) {
  return (
    <div className="markdown-message">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          code({ className, children }) {
            const isBlock = Boolean(className) || String(children).includes("\n");
            return (
              <code className={isBlock ? className : "markdown-inline-code"}>
                {children}
              </code>
            );
          },
          pre({ children }) {
            const code = getCodeChild(children);
            const language = code?.props?.className
              ?.match(/language-([\w-]+)/)?.[1];
            const value = code?.props?.children ?? "";
            return (
              <CodeBlock language={language}>
                {String(value).replace(/\n$/, "")}
              </CodeBlock>
            );
          },
          table({ children }) {
            return (
              <div className="markdown-table-wrap">
                <table>{children}</table>
              </div>
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
