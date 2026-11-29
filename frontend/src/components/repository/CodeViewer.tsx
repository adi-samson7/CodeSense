import Editor, { loader, type OnMount } from "@monaco-editor/react";
import * as monaco from "monaco-editor/editor/editor.api";
import "monaco-editor/basic-languages/monaco.contribution";
import EditorWorker from "monaco-editor/editor/editor.worker?worker";
import { useEffect, useRef } from "react";
import { monacoLanguage } from "@/lib/utils";

// Use the locally bundled Monaco (no CDN) with only the base worker: this is a read-only
// viewer, so syntax highlighting comes from the Monarch tokenizers and no language services run.
(self as any).MonacoEnvironment = { getWorker: () => new EditorWorker() };
loader.config({ monaco });

let themed = false;
function defineTheme(m: typeof monaco) {
  if (themed) return;
  themed = true;
  m.editor.defineTheme("codesense", {
    base: "vs-dark",
    inherit: true,
    rules: [],
    colors: {
      "editor.background": "#0c0c0f",
      "editor.lineHighlightBackground": "#17171b",
      "editorLineNumber.foreground": "#4b4b55",
      "editorLineNumber.activeForeground": "#a1a1aa",
      "editorGutter.background": "#0c0c0f",
      "editor.selectionBackground": "#8b93ff33",
      "scrollbarSlider.background": "#27272a88",
    },
  });
}

export function CodeViewer({ content, language, path, line, endLine, onSymbolAtLine }: {
  content: string;
  language: string | null;
  path: string;
  line?: number | null;
  endLine?: number | null;
  onSymbolAtLine?: (line: number) => void;
}) {
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const decorations = useRef<monaco.editor.IEditorDecorationsCollection | null>(null);

  const reveal = () => {
    const ed = editorRef.current;
    if (!ed || !line) return;
    const end = Math.max(line, endLine ?? line);
    ed.revealLinesInCenter(line, end);
    ed.setPosition({ lineNumber: line, column: 1 });
    decorations.current?.clear();
    decorations.current = ed.createDecorationsCollection([
      { range: new monaco.Range(line, 1, end, 1), options: { isWholeLine: true, className: "cs-cited-line", linesDecorationsClassName: "cs-cited-gutter" } },
    ]);
  };

  const onMount: OnMount = (ed) => {
    editorRef.current = ed;
    ed.onMouseDown((e) => {
      const ln = e.target.position?.lineNumber;
      if (ln && onSymbolAtLine) onSymbolAtLine(ln);
    });
    reveal();
  };

  useEffect(() => {
    reveal();
  }, [line, endLine, content]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <Editor
      height="100%"
      path={path}
      value={content}
      language={monacoLanguage(language, path)}
      theme="codesense"
      beforeMount={(m) => defineTheme(m as unknown as typeof monaco)}
      onMount={onMount}
      options={{
        readOnly: true,
        domReadOnly: true,
        minimap: { enabled: true, scale: 1 },
        fontSize: 12.5,
        fontFamily: "JetBrains Mono, Cascadia Code, Consolas, monospace",
        lineHeight: 19,
        scrollBeyondLastLine: false,
        renderLineHighlight: "line",
        smoothScrolling: true,
        automaticLayout: true,
        wordWrap: "off",
        padding: { top: 8 },
        stickyScroll: { enabled: true },
      }}
    />
  );
}
