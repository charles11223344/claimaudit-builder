/**
 * Client-side Retina (2400x1260 / 1200x630 logical) Apple-style PNG share card renderer.
 * Runs 100% in the browser — zero server RAM cost and excludes private body paragraphs.
 */
import type { AuditResponse, SummaryBattleResponse } from "../types";

const LOGICAL_W = 1200;
const LOGICAL_H = 630;
const SCALE = 2;
const FONT_SANS = '-apple-system, BlinkMacSystemFont, "SF Pro Display", "Inter", system-ui, sans-serif';
const FONT_MONO = '"IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, monospace';

function scoreColors(score: number): { stroke: string; track: string; text: string; bg: string } {
  if (score >= 80) {
    return { stroke: "#34c759", track: "rgba(52,199,89,0.16)", text: "#15803d", bg: "rgba(52,199,89,0.12)" };
  }
  if (score >= 50) {
    return { stroke: "#ff9500", track: "rgba(255,149,0,0.18)", text: "#b45309", bg: "rgba(255,149,0,0.12)" };
  }
  return { stroke: "#ff3b30", track: "rgba(255,59,48,0.16)", text: "#c81e1e", bg: "rgba(255,59,48,0.12)" };
}

function roundRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
) {
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
}

function truncateText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number
): string {
  const clean = (text || "").replace(/\s+/g, " ").trim();
  if (ctx.measureText(clean).width <= maxWidth) return clean;
  let lo = 0;
  let hi = clean.length;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (ctx.measureText(clean.slice(0, mid) + "…").width <= maxWidth) lo = mid;
    else hi = mid - 1;
  }
  return clean.slice(0, Math.max(1, lo)).trimEnd() + "…";
}

function drawScoreRing(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  radius: number,
  lineWidth: number,
  score: number,
  fontSize: number
) {
  const pal = scoreColors(score);
  ctx.save();
  ctx.beginPath();
  ctx.arc(cx, cy, radius, 0, Math.PI * 2);
  ctx.strokeStyle = pal.track;
  ctx.lineWidth = lineWidth;
  ctx.stroke();

  const clamped = Math.max(0, Math.min(100, score));
  if (clamped > 0) {
    ctx.beginPath();
    ctx.arc(
      cx,
      cy,
      radius,
      -Math.PI / 2,
      -Math.PI / 2 + (clamped / 100) * Math.PI * 2
    );
    ctx.strokeStyle = pal.stroke;
    ctx.lineWidth = lineWidth;
    ctx.lineCap = "round";
    ctx.stroke();
  }

  ctx.fillStyle = "#1d1d1f";
  ctx.font = `700 ${fontSize}px ${FONT_SANS}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(String(clamped), cx, cy - 2);

  ctx.fillStyle = "#86868b";
  ctx.font = `500 ${Math.round(fontSize * 0.27)}px ${FONT_SANS}`;
  ctx.fillText("/ 100", cx, cy + fontSize * 0.52);
  ctx.restore();
}

function drawBrandHeader(ctx: CanvasRenderingContext2D, eyebrow: string, rightPill: string) {
  // Subtle Apple backdrop gradient
  const grad = ctx.createLinearGradient(0, 0, LOGICAL_W, LOGICAL_H);
  grad.addColorStop(0, "#f5f5f7");
  grad.addColorStop(1, "#e9ebf0");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, LOGICAL_W, LOGICAL_H);

  // Soft outer floating card
  ctx.save();
  ctx.shadowColor = "rgba(0,0,0,0.08)";
  ctx.shadowBlur = 42;
  ctx.shadowOffsetY = 16;
  roundRect(ctx, 44, 38, LOGICAL_W - 88, LOGICAL_H - 76, 30);
  ctx.fillStyle = "#ffffff";
  ctx.fill();
  ctx.restore();

  roundRect(ctx, 44, 38, LOGICAL_W - 88, LOGICAL_H - 76, 30);
  ctx.strokeStyle = "rgba(0,0,0,0.06)";
  ctx.lineWidth = 1.5;
  ctx.stroke();

  // Logo icon mark
  roundRect(ctx, 84, 72, 36, 36, 10);
  ctx.fillStyle = "#1d1d1f";
  ctx.fill();
  ctx.strokeStyle = "#34c759";
  ctx.lineWidth = 2.6;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.beginPath();
  ctx.moveTo(95, 91);
  ctx.lineTo(100, 96);
  ctx.lineTo(110, 84);
  ctx.stroke();

  ctx.fillStyle = "#1d1d1f";
  ctx.font = `700 20px ${FONT_SANS}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText("ClaimAudit", 132, 84);

  ctx.fillStyle = "#86868b";
  ctx.font = `600 11px ${FONT_SANS}`;
  ctx.fillText(eyebrow.toUpperCase(), 132, 102);

  // Right status pill
  ctx.font = `600 12px ${FONT_MONO}`;
  const pillW = ctx.measureText(rightPill).width + 28;
  roundRect(ctx, LOGICAL_W - 84 - pillW, 75, pillW, 30, 15);
  ctx.fillStyle = "#f5f5f7";
  ctx.fill();
  ctx.fillStyle = "#424245";
  ctx.textAlign = "center";
  ctx.fillText(rightPill, LOGICAL_W - 84 - pillW / 2, 90);
}

function drawFooter(ctx: CanvasRenderingContext2D, leftText: string) {
  ctx.beginPath();
  ctx.moveTo(84, LOGICAL_H - 96);
  ctx.lineTo(LOGICAL_W - 84, LOGICAL_H - 96);
  ctx.strokeStyle = "rgba(0,0,0,0.06)";
  ctx.lineWidth = 1;
  ctx.stroke();

  ctx.fillStyle = "#86868b";
  ctx.font = `500 13px ${FONT_SANS}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "middle";
  ctx.fillText(leftText, 84, LOGICAL_H - 68);

  ctx.fillStyle = "#1d1d1f";
  ctx.font = `600 13.5px ${FONT_MONO}`;
  ctx.textAlign = "right";
  ctx.fillText("claimaudit-builder.me", LOGICAL_W - 84, LOGICAL_H - 68);
}

function triggerCanvasDownload(canvas: HTMLCanvasElement, filename: string) {
  canvas.toBlob((blob) => {
    if (!blob) return;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }, "image/png");
}

function slug(value: string, fallback: string): string {
  return (
    value
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 48) || fallback
  );
}

export function downloadAuditShareCard(
  audit: AuditResponse,
  options: { anonymizeTitle?: boolean } = {}
): void {
  const canvas = document.createElement("canvas");
  canvas.width = LOGICAL_W * SCALE;
  canvas.height = LOGICAL_H * SCALE;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(SCALE, SCALE);

  drawBrandHeader(
    ctx,
    "Deterministic Verification Receipt",
    `${audit.page_count}p · ${audit.claims.length} claims · ${audit.omissions.length} omitted`
  );

  // Document title
  const displayTitle = options.anonymizeTitle
    ? "Confidential Document (Title Hidden)"
    : audit.document_title;
  ctx.fillStyle = "#1d1d1f";
  ctx.font = `700 30px ${FONT_SANS}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  ctx.fillText(truncateText(ctx, displayTitle, 740), 84, 134);

  const subMeta = audit.source_page_range && audit.original_page_count
    ? `Pages ${audit.source_page_range} of ${audit.original_page_count} · Verified in Python · Zero document text exported`
    : "Deterministic quote & numeric integrity check · Zero raw text stored";
  ctx.fillStyle = "#6e6e73";
  ctx.font = `400 14.5px ${FONT_SANS}`;
  ctx.fillText(subMeta, 84, 174);

  // Left: large Trust Score Ring
  roundRect(ctx, 84, 218, 286, 286, 24);
  ctx.fillStyle = "#fbfbfd";
  ctx.fill();
  ctx.strokeStyle = "rgba(0,0,0,0.06)";
  ctx.lineWidth = 1;
  ctx.stroke();

  drawScoreRing(ctx, 227, 344, 86, 15, audit.trust_score, 54);
  ctx.fillStyle = "#6e6e73";
  ctx.font = `600 13px ${FONT_SANS}`;
  ctx.textAlign = "center";
  ctx.fillText("TRUST SCORE", 227, 468);

  // Right: five outcome counters
  const stats = [
    { label: "SUPPORTED", val: audit.counts.supported, color: "#15803d", bg: "rgba(52,199,89,0.11)" },
    { label: "CONTRADICTED", val: audit.counts.contradicted, color: "#c81e1e", bg: "rgba(255,59,48,0.10)" },
    { label: "OMITTED RISKS", val: audit.omissions.length, color: "#7e22ce", bg: "rgba(175,82,222,0.11)" },
    { label: "UNSUPPORTED", val: audit.counts.unsupported + audit.counts.partial, color: "#b45309", bg: "rgba(255,149,0,0.11)" },
    { label: "NEEDS REVIEW", val: audit.counts.needs_review ?? 0, color: "#b45309", bg: "rgba(255,149,0,0.11)" },
  ];
  const boxW = 137;
  const gap = 9;
  stats.forEach((st, i) => {
    const x = 398 + i * (boxW + gap);
    roundRect(ctx, x, 218, boxW, 92, 18);
    ctx.fillStyle = st.bg;
    ctx.fill();
    ctx.fillStyle = st.color;
    ctx.font = `700 34px ${FONT_SANS}`;
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText(String(st.val), x + 18, 236);
    ctx.font = `600 10.5px ${FONT_SANS}`;
    ctx.fillText(st.label, x + 18, 282);
  });

  // Top key catches (compact chips — numeric diffs & omission key values)
  ctx.fillStyle = "#6e6e73";
  ctx.font = `600 11.5px ${FONT_SANS}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  ctx.fillText("KEY VERIFIED FINDINGS", 398, 330);

  const catches: { tag: string; color: string; bg: string; text: string; page: string }[] = [];
  for (const c of audit.claims) {
    if (catches.length >= 3) break;
    if (c.verdict === "CONTRADICTED") {
      const diff =
        c.claimed_value && c.source_value
          ? `${c.claimed_value}  →  ${c.source_value}`
          : c.claim_text;
      catches.push({
        tag: "CONTRADICTED",
        color: "#c81e1e",
        bg: "rgba(255,59,48,0.11)",
        text: diff,
        page: c.page_number ? `p.${c.page_number}` : "",
      });
    }
  }
  for (const o of audit.omissions) {
    if (catches.length >= 3) break;
    catches.push({
      tag: "OMITTED",
      color: "#7e22ce",
      bg: "rgba(175,82,222,0.11)",
      text: o.key_value ? `${o.title} (${o.key_value})` : o.title,
      page: `p.${o.page_number}`,
    });
  }
  if (catches.length === 0) {
    catches.push({
      tag: "CLEAN",
      color: "#15803d",
      bg: "rgba(52,199,89,0.12)",
      text: "Zero numeric contradictions or material omissions detected.",
      page: `${audit.page_count}p`,
    });
  }

  catches.forEach((item, idx) => {
    const y = 354 + idx * 50;
    roundRect(ctx, 398, y, 718, 42, 12);
    ctx.fillStyle = "#f5f5f7";
    ctx.fill();

    ctx.font = `700 10px ${FONT_SANS}`;
    const tagW = ctx.measureText(item.tag).width + 18;
    roundRect(ctx, 410, y + 9, tagW, 24, 12);
    ctx.fillStyle = item.bg;
    ctx.fill();
    ctx.fillStyle = item.color;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(item.tag, 410 + tagW / 2, y + 21);

    ctx.fillStyle = "#1d1d1f";
    ctx.font = `500 14px ${FONT_MONO}`;
    ctx.textAlign = "left";
    ctx.fillText(
      truncateText(ctx, item.text, 640 - tagW),
      422 + tagW,
      y + 21
    );

    if (item.page) {
      ctx.fillStyle = "#86868b";
      ctx.font = `500 12px ${FONT_MONO}`;
      ctx.textAlign = "right";
      ctx.fillText(item.page, 1100, y + 21);
    }
  });

  drawFooter(ctx, "Verified via deterministic Python quote & numeric anchoring · Stateless & zero-login");
  triggerCanvasDownload(canvas, `${slug(audit.document_title, "claimaudit")}-card.png`);
}

export function downloadBattleShareCard(
  battle: SummaryBattleResponse,
  options: { anonymizeTitle?: boolean } = {}
): void {
  const canvas = document.createElement("canvas");
  canvas.width = LOGICAL_W * SCALE;
  canvas.height = LOGICAL_H * SCALE;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(SCALE, SCALE);

  drawBrandHeader(
    ctx,
    "AI Summary Hallucination Battle",
    battle.winner === "TIE"
      ? "EXACT TIE"
      : `${battle.winner === "A" ? battle.entry_a.label : battle.entry_b.label} WINS${battle.score_gap > 0 ? ` +${battle.score_gap}` : ""}`
  );

  const displayTitle = options.anonymizeTitle
    ? "Confidential Source Document (Title Hidden)"
    : battle.document_title;
  ctx.fillStyle = "#1d1d1f";
  ctx.font = `700 26px ${FONT_SANS}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "top";
  ctx.fillText(truncateText(ctx, displayTitle, 1020), 84, 130);

  ctx.fillStyle = "#6e6e73";
  ctx.font = `400 14px ${FONT_SANS}`;
  ctx.fillText(
    truncateText(ctx, `${battle.page_count} pages · ${battle.verdict_reason}`, 1020),
    84,
    166
  );

  const sides = [
    { side: "A" as const, entry: battle.entry_a, x: 84 },
    { side: "B" as const, entry: battle.entry_b, x: 626 },
  ];

  for (const s of sides) {
    const isWin = battle.winner === s.side;
    const cardW = 490;
    const cardY = 208;
    const cardH = 300;

    roundRect(ctx, s.x, cardY, cardW, cardH, 24);
    ctx.fillStyle = isWin ? "#f2fbf4" : "#fbfbfd";
    ctx.fill();
    ctx.strokeStyle = isWin ? "rgba(52,199,89,0.55)" : "rgba(0,0,0,0.08)";
    ctx.lineWidth = isWin ? 2 : 1;
    ctx.stroke();

    // Label + winner pill
    ctx.fillStyle = "#1d1d1f";
    ctx.font = `700 21px ${FONT_SANS}`;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(truncateText(ctx, s.entry.label, isWin ? 310 : 420), s.x + 26, cardY + 38);

    if (isWin) {
      roundRect(ctx, s.x + cardW - 118, cardY + 24, 92, 28, 14);
      ctx.fillStyle = "#34c759";
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      ctx.font = `700 11px ${FONT_SANS}`;
      ctx.textAlign = "center";
      ctx.fillText("WINNER", s.x + cardW - 72, cardY + 38);
    }

    // Score Ring
    drawScoreRing(ctx, s.x + 110, cardY + 172, 68, 13, s.entry.audit.trust_score, 44);

    // Compact verdict rows on right side of ring
    const a = s.entry.audit;
    const rows = [
      { k: "Supported", v: a.counts.supported, c: "#15803d" },
      { k: "Contradicted", v: a.counts.contradicted, c: "#c81e1e" },
      { k: "Omitted risks", v: a.omissions.length, c: "#7e22ce" },
      { k: "Unsupported", v: a.counts.unsupported + a.counts.partial, c: "#b45309" },
      { k: "Needs review", v: a.counts.needs_review ?? 0, c: "#b45309" },
    ];
    rows.forEach((r, i) => {
      const ry = cardY + 100 + i * 36;
      roundRect(ctx, s.x + 204, ry, 258, 34, 10);
      ctx.fillStyle = "rgba(255,255,255,0.9)";
      ctx.fill();
      ctx.strokeStyle = "rgba(0,0,0,0.05)";
      ctx.lineWidth = 1;
      ctx.stroke();

      ctx.fillStyle = "#424245";
      ctx.font = `500 13.5px ${FONT_SANS}`;
      ctx.textAlign = "left";
      ctx.fillText(r.k, s.x + 218, ry + 17);

      ctx.fillStyle = r.v > 0 ? r.c : "#86868b";
      ctx.font = `700 16px ${FONT_MONO}`;
      ctx.textAlign = "right";
      ctx.fillText(String(r.v), s.x + 448, ry + 17);
    });
  }

  // Center VS badge
  ctx.save();
  ctx.beginPath();
  ctx.arc(LOGICAL_W / 2, 358, 25, 0, Math.PI * 2);
  ctx.fillStyle = "#1d1d1f";
  ctx.fill();
  ctx.fillStyle = "#ffffff";
  ctx.font = `700 14px ${FONT_SANS}`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("VS", LOGICAL_W / 2, 358);
  ctx.restore();

  drawFooter(ctx, "Same source document · Both summaries verified deterministically in Python");
  triggerCanvasDownload(canvas, `${slug(battle.document_title, "claimaudit")}-battle.png`);
}
