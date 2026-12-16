import type { AuditResponse, DocumentCompareResponse } from "../types";

function slugify(value: string): string {
  return (
    value
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 48) || "claimaudit-report"
  );
}

function triggerDownload(content: string, filename: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  URL.revokeObjectURL(url);
}

function verdictBadge(verdict: string): string {
  switch (verdict) {
    case "SUPPORTED":
      return "✅ PASS (SUPPORTED)";
    case "CONTRADICTED":
      return "❌ FAIL (CONTRADICTED)";
    case "PARTIAL":
      return "⚠️ PARTIAL";
    case "UNSUPPORTED":
      return "❓ UNSUPPORTED";
    case "NEEDS_REVIEW":
      return "🔎 NEEDS REVIEW";
    case "OPINION":
      return "💬 OPINION";
    default:
      return verdict;
  }
}

export function buildMarkdownReport(
  audit: AuditResponse,
  options?: { correctedSummary?: string | null; shareUrl?: string | null }
): string {
  const lines: string[] = [
    `# ClaimAudit Verification Report`,
    ``,
    `- **Document:** ${audit.document_title}`,
    `- **Audit ID:** \`${audit.audit_id}\``,
    `- **Pages:** ${audit.page_count}${audit.source_page_range && audit.original_page_count ? ` (selected ${audit.source_page_range} of ${audit.original_page_count})` : ""}`,
    `- **Trust Score:** **${audit.trust_score} / 100**`,
    `- **Scoring Formula:** \`${audit.formula_note}\``,
    `- **Verification Mode:** ${audit.model_used?.startsWith("mock") ? "Demo Mode" : "Live AI + Deterministic Verifier"}`,
    `- **Summary Mode:** ${audit.generated_summary ? "AI Self-Generated & Audited" : "Audited Pasted Summary"}`,
  ];
  if (options?.shareUrl) {
    lines.push(`- **Read-Only Report Link:** ${options.shareUrl}`);
  }
  lines.push(
    ``,
    `## Verdict Breakdown`,
    ``,
    `| Verdict | Count |`,
    `| --- | ---: |`,
    `| ✅ Supported | ${audit.counts.supported} |`,
    `| ⚠️ Partial | ${audit.counts.partial} |`,
    `| ❌ Contradicted | ${audit.counts.contradicted} |`,
    `| ❓ Unsupported | ${audit.counts.unsupported} |`,
    `| 🔎 Needs review (Excluded) | ${audit.counts.needs_review ?? 0} |`,
    `| **Total Verifiable (Denominator)** | **${audit.counts.total_verifiable}** |`,
    `| 💬 Opinion (Excluded) | ${audit.counts.opinion} |`,
    ``
  );

  const issues = audit.claims.filter(
    (c) => c.verdict === "CONTRADICTED" || c.verdict === "PARTIAL" || c.verdict === "UNSUPPORTED"
  );
  if (issues.length > 0) {
    lines.push(
      `## Key Corrections Needed`,
      ``,
      `| ID | Status | Claimed → Source | Page | Actionable Fix |`,
      `| --- | --- | --- | ---: | --- |`
    );
    for (const c of issues) {
      const diff =
        c.claimed_value || c.source_value
          ? `\`${c.claimed_value ?? "—"}\` → \`${c.source_value ?? "—"}\``
          : "—";
      const pg = c.page_number !== null ? `p.${c.page_number}` : "—";
      const note = c.explanation.replace(/\|/g, "\\|").replace(/\n/g, " ");
      lines.push(`| ${c.id.toUpperCase()} | ${verdictBadge(c.verdict)} | ${diff} | ${pg} | ${note} |`);
    }
    lines.push(``);
  }

  if (audit.summary_text) {
    lines.push(`## Audited Summary`, ``, `> ${audit.summary_text}`, ``);
  }

  if (options?.correctedSummary && options.correctedSummary.trim()) {
    lines.push(`## Corrected Summary (Evidence-Backed)`, ``, `> ${options.correctedSummary.trim()}`, ``);
  }

  lines.push(`## Atomic Claim Audit`, ``);

  for (const claim of audit.claims) {
    const verificationLabel = claim.citation_verified
      ? `Quote Verified on Page ${claim.page_number} (${Math.round(claim.match_confidence * 100)}% match)`
      : claim.unverified_citation
        ? `Citation Unverified — Needs Review`
        : claim.verdict === "OPINION"
          ? `Non-Verifiable Opinion`
          : `No Supporting Source Quote`;

    lines.push(`### [${claim.id.toUpperCase()}] ${verdictBadge(claim.verdict)} — ${claim.claim_text}`);
    lines.push(`- **Type:** \`${claim.claim_type}\``);
    lines.push(`- **Citation Status:** ${verificationLabel}`);
    if (claim.reanchored_from_page !== null) {
      lines.push(
        `- **Re-Anchored:** Moved from Page ${claim.reanchored_from_page} to Page ${claim.page_number}`
      );
    }
    if (claim.claimed_value || claim.source_value) {
      lines.push(
        `- **Numeric Diff:** Claimed \`${claim.claimed_value ?? "—"}\` vs. Source \`${claim.source_value ?? "—"}\``
      );
    }
    lines.push(`- **Rationale & Fix:** ${claim.explanation}`);
    if (claim.evidence_quote) {
      lines.push(`- **Verified Source Quote (Page ${claim.page_number}):**`);
      lines.push(`  > "${claim.evidence_quote}"`);
    }
    lines.push(``);
  }

  if (audit.omissions && audit.omissions.length > 0) {
    lines.push(`## Material Omissions (Present in PDF, Absent from Summary)`, ``);
    for (const omission of audit.omissions) {
      lines.push(`### [${omission.id.toUpperCase()}] 🟣 OMITTED (${omission.severity}) — ${omission.title}`);
      lines.push(`- **Category:** \`${omission.category}\``);
      if (omission.key_value) {
        lines.push(`- **Omitted Key Term:** \`${omission.key_value}\``);
      }
      lines.push(`- **Detail:** ${omission.omitted_detail}`);
      lines.push(`- **Why It Matters:** ${omission.why_it_matters}`);
      lines.push(
        `- **Citation Status:** Quote Verified on Page ${omission.page_number} (${Math.round(omission.match_confidence * 100)}% match)`
      );
      if (omission.reanchored_from_page !== null) {
        lines.push(
          `- **Re-Anchored:** Moved from Page ${omission.reanchored_from_page} to Page ${omission.page_number}`
        );
      }
      lines.push(`- **Verified Source Quote (Page ${omission.page_number}):**`);
      lines.push(`  > "${omission.evidence_quote}"`);
      lines.push(``);
    }
  }

  lines.push(
    `---`,
    `_Generated by ClaimAudit. Deterministic quote matching and Trust Score computed in Python; scanned OCR-only PDFs and cross-table arithmetic may require human review._`
  );

  return lines.join("\n");
}

export function downloadMarkdownReport(
  audit: AuditResponse,
  options?: { correctedSummary?: string | null; shareUrl?: string | null }
): void {
  const md = buildMarkdownReport(audit, options);
  triggerDownload(md, `${slugify(audit.document_title)}-audit.md`, "text/markdown;charset=utf-8");
}

export function downloadJsonReport(audit: AuditResponse): void {
  const { model_used: _omitModel, inference: _omitInference, ...sanitized } = audit;
  const json = JSON.stringify(sanitized, null, 2);
  triggerDownload(json, `${slugify(audit.document_title)}-audit.json`, "application/json;charset=utf-8");
}

export function buildCompareMarkdownReport(data: DocumentCompareResponse): string {
  const lines: string[] = [
    `# ClaimAudit Version Diff Report`,
    ``,
    `- **Original (v1):** ${data.v1_title} (${data.v1_page_count} pages)`,
    `- **Revised (v2):** ${data.v2_title} (${data.v2_page_count} pages)`,
    `- **Compare ID:** \`${data.compare_id}\``,
    ``,
    `## Executive Summary`,
    ``,
    data.summary,
    ``,
    `## Change Breakdown`,
    ``,
    `| Metric | Count |`,
    `| --- | ---: |`,
    `| Total Changes | ${data.changes.length} |`,
    `| High Risk | ${data.high_risk_count} |`,
    `| Numeric Changes | ${data.numeric_change_count} |`,
    `| Added Clauses | ${data.added_count} |`,
    `| Removed Clauses | ${data.removed_count} |`,
    `| Modified Clauses | ${data.modified_count} |`,
    ``,
    `## Verified Material Changes`,
    ``,
  ];

  if (data.changes.length === 0) {
    lines.push(`No material differences were detected between v1 and v2.`, ``);
  } else {
    data.changes.forEach((ch, idx) => {
      lines.push(
        `### ${idx + 1}. [${ch.change_type.toUpperCase()} · ${ch.severity}] ${ch.title}`
      );
      if (ch.v1_value || ch.v2_value) {
        lines.push(
          `- **Value Change:** \`${ch.v1_value ?? "None"}\` → \`${ch.v2_value ?? "Removed"}\``
        );
      }
      lines.push(`- **Impact:** ${ch.impact}`);
      if (ch.v1_quote) {
        const tag = ch.v1_page ? `Page ${ch.v1_page}` : "v1";
        lines.push(
          `- **v1 Excerpt (${tag}${ch.v1_verified ? ", verified" : ""}):**`,
          `  > "${ch.v1_quote}"`
        );
      }
      if (ch.v2_quote) {
        const tag = ch.v2_page ? `Page ${ch.v2_page}` : "v2";
        lines.push(
          `- **v2 Excerpt (${tag}${ch.v2_verified ? ", verified" : ""}):**`,
          `  > "${ch.v2_quote}"`
        );
      }
      lines.push(``);
    });
  }

  lines.push(
    `---`,
    `_Generated by ClaimAudit. Verbatim excerpts are checked deterministically against v1 and v2 source pages._`
  );
  return lines.join("\n");
}

export function downloadCompareMarkdownReport(data: DocumentCompareResponse): void {
  const md = buildCompareMarkdownReport(data);
  const name = slugify(`${data.v1_title}-vs-${data.v2_title}`);
  triggerDownload(md, `${name}-diff.md`, "text/markdown;charset=utf-8");
}

export function downloadCompareJsonReport(data: DocumentCompareResponse): void {
  const { model_used: _omitModel, inference: _omitInference, ...sanitized } = data;
  const json = JSON.stringify(sanitized, null, 2);
  const name = slugify(`${data.v1_title}-vs-${data.v2_title}`);
  triggerDownload(json, `${name}-diff.json`, "application/json;charset=utf-8");
}
