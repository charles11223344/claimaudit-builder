import type { AuditResponse, DocumentCompareResponse } from "../types";

export type EmailLang = "en" | "zh";
export type EmailTone = "polite" | "firm";

export interface AuditEmailOptions {
  lang: EmailLang;
  tone: EmailTone;
  includeContradictions: boolean;
  includePartialUnsupported: boolean;
  includeOmissions: boolean;
  includeQuotes: boolean;
}

export interface CompareEmailOptions {
  lang: EmailLang;
  tone: EmailTone;
  highRiskOnly: boolean;
  includeQuotes: boolean;
}

export interface EmailDraft {
  subject: string;
  body: string;
  itemCount: number;
}

export function buildAuditEmailDraft(
  audit: AuditResponse,
  opts: AuditEmailOptions
): EmailDraft {
  const { lang, tone, includeContradictions, includePartialUnsupported, includeOmissions, includeQuotes } = opts;

  const contradictions = includeContradictions
    ? audit.claims.filter((c) => c.verdict === "CONTRADICTED")
    : [];
  const otherIssues = includePartialUnsupported
    ? audit.claims.filter((c) => c.verdict === "PARTIAL" || c.verdict === "UNSUPPORTED")
    : [];
  const omissions = includeOmissions ? audit.omissions ?? [] : [];

  const title = audit.document_title;
  const rangeNoteEn = audit.source_page_range
    ? ` (pages ${audit.source_page_range} of ${audit.original_page_count ?? audit.page_count})`
    : "";
  const rangeNoteZh = audit.source_page_range
    ? `（第 ${audit.source_page_range} 页，共 ${audit.original_page_count ?? audit.page_count} 页）`
    : "";

  const totalItems = contradictions.length + otherIssues.length + omissions.length;

  if (lang === "zh") {
    const subject =
      tone === "firm"
        ? `关于《${title}》核对差异与关键条款确认`
        : `请教与确认：《${title}》中的几处细节`;

    const lines: string[] = [
      tone === "firm" ? "您好：" : "您好，",
      "",
      tone === "firm"
        ? `我已将《${title}》${rangeNoteZh}的摘要说明与原文逐条核对。在正式确认/签署之前，有以下 ${totalItems} 项内容存在明确差异或未在摘要中披露，请协助核实并书面答复：`
        : `非常感谢您发送的《${title}》${rangeNoteZh}。我对照原文仔细核对了一遍，有 ${totalItems} 处细节想和您进一步确认一下：`,
      "",
    ];

    let idx = 1;
    if (contradictions.length > 0) {
      lines.push("【一、与原文不一致的表述】");
      for (const c of contradictions) {
        const pageTag = c.page_number ? `（第 ${c.page_number} 页）` : "";
        const diff =
          c.claimed_value && c.source_value
            ? `｜摘要表述：${c.claimed_value} → 原文实际：${c.source_value}`
            : "";
        lines.push(`${idx}. ${c.claim_text}${pageTag}${diff}`);
        if (c.explanation) lines.push(`   说明：${c.explanation}`);
        if (includeQuotes && c.citation_verified && c.evidence_quote) {
          lines.push(`   原文摘录：“${c.evidence_quote}”`);
        }
        idx += 1;
      }
      lines.push("");
    }

    if (omissions.length > 0) {
      lines.push("【二、摘要未提及的重要条款 / 费用】");
      for (const o of omissions) {
        const kv = o.key_value ? `（${o.key_value}）` : "";
        lines.push(`${idx}. ${o.title}${kv} — 第 ${o.page_number} 页`);
        lines.push(`   影响：${o.why_it_matters || o.omitted_detail}`);
        if (includeQuotes && o.evidence_quote) {
          lines.push(`   原文摘录：“${o.evidence_quote}”`);
        }
        idx += 1;
      }
      lines.push("");
    }

    if (otherIssues.length > 0) {
      lines.push("【三、原文未找到依据或表述不完整的部分】");
      for (const c of otherIssues) {
        const pageTag = c.page_number ? `（第 ${c.page_number} 页）` : "";
        const label = c.verdict === "PARTIAL" ? "部分一致" : "缺少原文依据";
        lines.push(`${idx}. [${label}] ${c.claim_text}${pageTag}`);
        if (c.explanation) lines.push(`   说明：${c.explanation}`);
        idx += 1;
      }
      lines.push("");
    }

    if (totalItems === 0) {
      lines.push("（请勾选至少一类核对项以生成具体条目。）", "");
    }

    lines.push(
      tone === "firm"
        ? "请确认上述条款应以何为准；如能提供修订后的书面版本或补充说明，我将非常感谢。待确认无误后再推进下一步。"
        : "方便的话，麻烦您帮忙确认一下这几处条款是否以原文为准，或是否有调整空间？非常感谢您的时间与协助！",
      "",
      "此致",
      "[您的姓名]"
    );

    return { subject, body: lines.join("\n"), itemCount: totalItems };
  }

  // English
  const subject =
    tone === "firm"
      ? `Discrepancies & Key Clause Clarification Required: ${title}`
      : `Quick Clarification on a Few Terms in ${title}`;

  const lines: string[] = [
    tone === "firm" ? "Hello [Name]," : "Hi [Name],",
    "",
    tone === "firm"
      ? `I carefully reviewed the summary against the source document for "${title}"${rangeNoteEn}. Before proceeding or signing, I need written clarification or revision on the following ${totalItems} item${totalItems === 1 ? "" : "s"}:`
      : `Thanks for sharing "${title}"${rangeNoteEn}. While reviewing the summary alongside the original document, I noticed ${totalItems} detail${totalItems === 1 ? "" : "s"} I'd love to clarify with you:`,
    "",
  ];

  let idx = 1;
  if (contradictions.length > 0) {
    lines.push("1. Discrepancies vs. Source Document");
    for (const c of contradictions) {
      const pageTag = c.page_number ? ` (Page ${c.page_number})` : "";
      const diff =
        c.claimed_value && c.source_value
          ? ` — Stated: "${c.claimed_value}" vs. Source: "${c.source_value}"`
          : "";
      lines.push(`   • ${idx}. ${c.claim_text}${pageTag}${diff}`);
      if (c.explanation) lines.push(`     Note: ${c.explanation}`);
      if (includeQuotes && c.citation_verified && c.evidence_quote) {
        lines.push(`     Source quote: "${c.evidence_quote}"`);
      }
      idx += 1;
    }
    lines.push("");
  }

  if (omissions.length > 0) {
    const sec = contradictions.length > 0 ? "2." : "1.";
    lines.push(`${sec} Material Clauses Not Mentioned in the Summary`);
    for (const o of omissions) {
      const kv = o.key_value ? ` (${o.key_value})` : "";
      lines.push(`   • ${idx}. ${o.title}${kv} — Page ${o.page_number}`);
      lines.push(`     Why it matters: ${o.why_it_matters || o.omitted_detail}`);
      if (includeQuotes && o.evidence_quote) {
        lines.push(`     Source quote: "${o.evidence_quote}"`);
      }
      idx += 1;
    }
    lines.push("");
  }

  if (otherIssues.length > 0) {
    const secNum =
      1 + (contradictions.length > 0 ? 1 : 0) + (omissions.length > 0 ? 1 : 0);
    lines.push(`${secNum}. Items Needing Supporting Evidence / Clarification`);
    for (const c of otherIssues) {
      const pageTag = c.page_number ? ` (Page ${c.page_number})` : "";
      const tag = c.verdict === "PARTIAL" ? "Partial" : "Unsupported";
      lines.push(`   • ${idx}. [${tag}] ${c.claim_text}${pageTag}`);
      if (c.explanation) lines.push(`     Note: ${c.explanation}`);
      idx += 1;
    }
    lines.push("");
  }

  if (totalItems === 0) {
    lines.push("(Select at least one category above to populate specific items.)", "");
  }

  lines.push(
    tone === "firm"
      ? "Please confirm which terms govern and share an updated draft reflecting any agreed corrections before we finalize."
      : "Could you let me know how these should be read, and whether there's flexibility to adjust the highlighted clauses? Really appreciate your time!",
    "",
    tone === "firm" ? "Regards," : "Best,",
    "[Your Name]"
  );

  return { subject, body: lines.join("\n"), itemCount: totalItems };
}

export function buildCompareEmailDraft(
  data: DocumentCompareResponse,
  opts: CompareEmailOptions
): EmailDraft {
  const { lang, tone, highRiskOnly, includeQuotes } = opts;
  const items = highRiskOnly
    ? data.changes.filter((c) => c.severity === "HIGH")
    : data.changes;

  if (lang === "zh") {
    const subject =
      tone === "firm"
        ? `关于《${data.v2_title}》版本变更条款的核实与协商`
        : `请教与协商：《${data.v2_title}》相对原版本的几项变更`;

    const lines: string[] = [
      tone === "firm" ? "您好：" : "您好，",
      "",
      tone === "firm"
        ? `我已将新版《${data.v2_title}》与原版《${data.v1_title}》逐条比对。在确认签署前，希望就以下 ${items.length} 项实质性变更获得说明或协商调整：`
        : `感谢发送新版《${data.v2_title}》。我对照原版《${data.v1_title}》看了一遍，注意到以下 ${items.length} 处变动，想和您确认一下：`,
      "",
    ];

    items.forEach((ch, idx) => {
      const val =
        ch.v1_value || ch.v2_value
          ? `｜原版：${ch.v1_value ?? "无"} → 新版：${ch.v2_value ?? "已删除"}`
          : "";
      const pages = [
        ch.v1_page ? `v1 第 ${ch.v1_page} 页` : null,
        ch.v2_page ? `v2 第 ${ch.v2_page} 页` : null,
      ]
        .filter(Boolean)
        .join(" / ");
      lines.push(`${idx + 1}. ${ch.title}${pages ? `（${pages}）` : ""}${val}`);
      if (ch.impact) lines.push(`   影响：${ch.impact}`);
      if (includeQuotes && ch.v1_quote) lines.push(`   原版摘录：“${ch.v1_quote}”`);
      if (includeQuotes && ch.v2_quote) lines.push(`   新版摘录：“${ch.v2_quote}”`);
    });

    lines.push(
      "",
      tone === "firm"
        ? "请针对上述变更说明原因，并确认是否可保留原版约定或提供修订稿。期待您的书面回复。"
        : "方便的话，想和您沟通一下这些变动是否有协商空间（例如维持原版宽限期或费用标准）。非常感谢！",
      "",
      "此致",
      "[您的姓名]"
    );
    return { subject, body: lines.join("\n"), itemCount: items.length };
  }

  const subject =
    tone === "firm"
      ? `Review of Material Changes: ${data.v1_title} → ${data.v2_title}`
      : `Questions on Updates in ${data.v2_title}`;

  const lines: string[] = [
    tone === "firm" ? "Hello [Name]," : "Hi [Name],",
    "",
    tone === "firm"
      ? `I compared "${data.v2_title}" against our prior version ("${data.v1_title}"). Before executing the updated version, I would like written clarification or reconsideration on the following ${items.length} change${items.length === 1 ? "" : "s"}:`
      : `Thanks for sending over "${data.v2_title}". I compared it against "${data.v1_title}" and wanted to discuss ${items.length} notable update${items.length === 1 ? "" : "s"}:`,
    "",
  ];

  items.forEach((ch, idx) => {
    const val =
      ch.v1_value || ch.v2_value
        ? ` — ${ch.v1_value ?? "None"} → ${ch.v2_value ?? "Removed"}`
        : "";
    const pages = [
      ch.v1_page ? `v1 p.${ch.v1_page}` : null,
      ch.v2_page ? `v2 p.${ch.v2_page}` : null,
    ]
      .filter(Boolean)
      .join(" / ");
    lines.push(`${idx + 1}. ${ch.title}${pages ? ` (${pages})` : ""}${val}`);
    if (ch.impact) lines.push(`   Impact: ${ch.impact}`);
    if (includeQuotes && ch.v1_quote) lines.push(`   v1 quote: "${ch.v1_quote}"`);
    if (includeQuotes && ch.v2_quote) lines.push(`   v2 quote: "${ch.v2_quote}"`);
  });

  lines.push(
    "",
    tone === "firm"
      ? "Please let me know whether we can retain the original terms on these points or share a revised draft before finalizing."
      : "Would there be room to keep the prior terms on a few of these items? Thanks so much for taking a look!",
    "",
    tone === "firm" ? "Regards," : "Best,",
    "[Your Name]"
  );
  return { subject, body: lines.join("\n"), itemCount: items.length };
}

export function buildMailtoHref(subject: string, body: string): string {
  // Trim extremely long bodies to stay safely within OS mailto URL limits
  const safeBody = body.length > 1800 ? `${body.slice(0, 1780)}\n\n[…]` : body;
  return `mailto:?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(safeBody)}`;
}
