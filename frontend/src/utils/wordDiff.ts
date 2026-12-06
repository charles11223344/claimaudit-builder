/**
 * Lightweight LCS word-level inline diff for comparing an original AI summary
 * against its verified safe-rewrite brief without external dependencies.
 */

export interface DiffToken {
  kind: "same" | "del" | "ins";
  text: string;
}

function tokenizeWords(input: string): string[] {
  const cleaned = input.replace(/\s+/g, " ").trim();
  if (!cleaned) return [];
  // Split into non-space tokens so currency/percent tokens ($1,350, 28%, p=0.018) stay atomic
  return cleaned.split(" ");
}

function normToken(token: string): string {
  return token.toLowerCase().replace(/^[,.;:()[\]"']+|[,.;:()[\]"']+$/g, "");
}

export function computeWordDiff(original: string, revised: string): DiffToken[] {
  const a = tokenizeWords(original);
  const b = tokenizeWords(revised);

  if (a.length === 0 && b.length === 0) return [];
  if (a.length === 0) return [{ kind: "ins", text: b.join(" ") }];
  if (b.length === 0) return [{ kind: "del", text: a.join(" ") }];

  // Guard against extreme token counts on unusually massive summaries
  const MAX_TOKENS = 420;
  if (a.length > MAX_TOKENS || b.length > MAX_TOKENS) {
    return [
      { kind: "del", text: original.trim() },
      { kind: "ins", text: revised.trim() },
    ];
  }

  const m = a.length;
  const n = b.length;
  const dp: Uint16Array[] = Array.from({ length: m + 1 }, () => new Uint16Array(n + 1));

  for (let i = m - 1; i >= 0; i--) {
    const ai = normToken(a[i]);
    const row = dp[i];
    const nextRow = dp[i + 1];
    for (let j = n - 1; j >= 0; j--) {
      if (ai && ai === normToken(b[j])) {
        row[j] = nextRow[j + 1] + 1;
      } else {
        row[j] = nextRow[j] >= row[j + 1] ? nextRow[j] : row[j + 1];
      }
    }
  }

  const raw: DiffToken[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (normToken(a[i]) && normToken(a[i]) === normToken(b[j])) {
      raw.push({ kind: "same", text: b[j] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      raw.push({ kind: "del", text: a[i] });
      i++;
    } else {
      raw.push({ kind: "ins", text: b[j] });
      j++;
    }
  }
  while (i < m) {
    raw.push({ kind: "del", text: a[i++] });
  }
  while (j < n) {
    raw.push({ kind: "ins", text: b[j++] });
  }

  // Merge contiguous tokens of the same kind for crisp pill rendering
  const merged: DiffToken[] = [];
  for (const tok of raw) {
    const prev = merged[merged.length - 1];
    if (prev && prev.kind === tok.kind) {
      prev.text = `${prev.text} ${tok.text}`;
    } else {
      merged.push({ ...tok });
    }
  }
  return merged;
}
