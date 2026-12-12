import { useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  ExternalLink,
  ImageDown,
  Swords,
  Trophy,
} from "lucide-react";
import { useI18n } from "../i18n";
import type { AuditResponse, SummaryBattleEntry, SummaryBattleResponse } from "../types";
import { downloadBattleShareCard } from "../utils/shareCard";

interface BattleViewProps {
  data: SummaryBattleResponse;
  onBack: () => void;
  onOpenNewBattle: () => void;
  onInspectAudit: (audit: AuditResponse) => void;
}

function scoreColor(score: number): { stroke: string; track: string } {
  if (score >= 80) return { stroke: "#34c759", track: "rgba(52,199,89,0.16)" };
  if (score >= 50) return { stroke: "#ff9500", track: "rgba(255,149,0,0.18)" };
  return { stroke: "#ff3b30", track: "rgba(255,59,48,0.16)" };
}

function ContestantCard({
  entry,
  isWinner,
  isTie,
  onInspect,
}: {
  entry: SummaryBattleEntry;
  isWinner: boolean;
  isTie: boolean;
  onInspect: (audit: AuditResponse) => void;
}) {
  const { t } = useI18n();
  const { audit } = entry;
  const pal = scoreColor(audit.trust_score);
  const r = 34;
  const circ = 2 * Math.PI * r;
  const offset = circ - (audit.trust_score / 100) * circ;

  const contradictions = audit.claims.filter((c) => c.verdict === "CONTRADICTED");
  const unsupported = audit.claims.filter(
    (c) => c.verdict === "UNSUPPORTED" || c.verdict === "PARTIAL"
  );
  const needsReview = audit.claims.filter((c) => c.verdict === "NEEDS_REVIEW");
  const omissions = audit.omissions ?? [];

  return (
    <section
      className={`rounded-[24px] p-5 sm:p-6 space-y-5 transition-all border ${
        isWinner
          ? "bg-white border-[#34c759]/45 ring-2 ring-[#34c759]/15 shadow-[0_12px_36px_-16px_rgba(52,199,89,0.28)]"
          : "apple-surface border-black/[0.06]"
      }`}
    >
      {/* Header + Ring */}
      <div className="flex items-center justify-between gap-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-[18px] font-semibold tracking-[-0.025em] text-[#1d1d1f] truncate">
              {entry.label}
            </h2>
            {isWinner && (
              <span className="inline-flex items-center gap-1 rounded-full bg-[#34c759] px-2.5 py-0.5 text-[10.5px] font-semibold text-white">
                <Trophy className="h-3 w-3" />
                {t("Winner", "胜出")}
              </span>
            )}
            {isTie && (
              <span className="rounded-full bg-black/[0.07] px-2.5 py-0.5 text-[10.5px] font-semibold text-[#424245]">
                {t("Tie", "平局")}
              </span>
            )}
          </div>
          <p className="text-[12px] text-[#6e6e73] tabular-nums">
            {t(
              `${audit.claims.length} claims · ${omissions.length} omitted risk${omissions.length === 1 ? "" : "s"}`,
              `${audit.claims.length} 条陈述 · ${omissions.length} 项遗漏风险`
            )}
          </p>
        </div>

        <div className="relative h-[82px] w-[82px] shrink-0">
          <svg className="h-[82px] w-[82px] -rotate-90" viewBox="0 0 82 82" aria-hidden="true">
            <circle cx="41" cy="41" r={r} fill="none" stroke={pal.track} strokeWidth="7" />
            <circle
              cx="41"
              cy="41"
              r={r}
              fill="none"
              stroke={pal.stroke}
              strokeWidth="7"
              strokeLinecap="round"
              strokeDasharray={circ}
              strokeDashoffset={offset}
              className="transition-all duration-700"
            />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-[22px] font-bold tracking-[-0.03em] text-[#1d1d1f] leading-none tabular-nums">
              {audit.trust_score}
            </span>
            <span className="text-[9.5px] text-[#86868b] mt-0.5">/100</span>
          </div>
        </div>
      </div>

      {/* Stat Grid */}
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-center">
        <div className="rounded-2xl bg-[#34c759]/[0.1] py-2.5 px-2">
          <div className="font-mono text-[19px] font-bold text-[#15803d] tabular-nums">
            {audit.counts.supported}
          </div>
          <div className="text-[10.5px] font-medium text-[#15803d]">
            {t("Supported", "已证实")}
          </div>
        </div>
        <div className="rounded-2xl bg-[#ff3b30]/[0.09] py-2.5 px-2">
          <div className="font-mono text-[19px] font-bold text-[#c81e1e] tabular-nums">
            {audit.counts.contradicted}
          </div>
          <div className="text-[10.5px] font-medium text-[#c81e1e]">
            {t("Contradicted", "矛盾")}
          </div>
        </div>
        <div className="rounded-2xl bg-[#af52de]/[0.1] py-2.5 px-2">
          <div className="font-mono text-[19px] font-bold text-[#7e22ce] tabular-nums">
            {omissions.length}
          </div>
          <div className="text-[10.5px] font-medium text-[#7e22ce]">
            {t("Omitted", "漏项")}
          </div>
        </div>
        <div className="rounded-2xl bg-[#ff9500]/[0.1] py-2.5 px-2">
          <div className="font-mono text-[19px] font-bold text-[#b45309] tabular-nums">
            {unsupported.length}
          </div>
          <div className="text-[10.5px] font-medium text-[#b45309]">
            {t("Unsupported", "存疑")}
          </div>
        </div>
        <div className="rounded-2xl bg-[#ff9500]/[0.1] py-2.5 px-2">
          <div className="font-mono text-[19px] font-bold text-[#b45309] tabular-nums">
            {needsReview.length}
          </div>
          <div className="text-[10.5px] font-medium text-[#b45309]">
            {t("Needs review", "待复核")}
          </div>
        </div>
      </div>

      {/* Flagged Issues */}
      <div className="space-y-2">
        {contradictions.length === 0 && omissions.length === 0 && unsupported.length === 0 && needsReview.length === 0 ? (
          <div className="rounded-2xl bg-[#34c759]/[0.07] border border-[#34c759]/20 px-3.5 py-3 text-[12.5px] text-[#15803d]">
            {t(
              "All verifiable claims grounded with zero omissions.",
              "所有可核验陈述均已锚定原文，未发现遗漏高风险条款。"
            )}
          </div>
        ) : (
          <>
            {contradictions.map((c) => (
              <div
                key={c.id}
                className="rounded-2xl bg-[#f5f5f7] border border-[#ff3b30]/15 px-3.5 py-2.5 space-y-1 text-[12px]"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-[#c81e1e] text-[10.5px] uppercase">
                    {t("Contradicted", "矛盾")}
                  </span>
                  {c.page_number && (
                    <span className="font-mono text-[10.5px] text-[#86868b]">p.{c.page_number}</span>
                  )}
                </div>
                <p className="text-[#1d1d1f] font-medium leading-snug">{c.claim_text}</p>
                {c.claimed_value && c.source_value && (
                  <div className="inline-flex flex-wrap items-center gap-1 font-mono text-[11px] pt-0.5">
                    <span className="text-[#c81e1e] line-through">{c.claimed_value}</span>
                    <ArrowRight className="h-3 w-3 text-[#86868b]" />
                    <span className="font-semibold text-[#15803d]">{c.source_value}</span>
                  </div>
                )}
              </div>
            ))}
            {omissions.map((o) => (
              <div
                key={o.id}
                className="rounded-2xl bg-[#af52de]/[0.06] border border-[#af52de]/20 px-3.5 py-2.5 space-y-0.5 text-[12px]"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-[#7e22ce] text-[10.5px] uppercase">
                    {t("Omitted", "遗漏")} · {o.severity}
                  </span>
                  <span className="font-mono text-[10.5px] text-[#86868b]">p.{o.page_number}</span>
                </div>
                <p className="text-[#1d1d1f] font-medium leading-snug">
                  {o.title}
                  {o.key_value ? ` (${o.key_value})` : ""}
                </p>
              </div>
            ))}
            {unsupported.map((c) => (
              <div
                key={c.id}
                className="rounded-2xl bg-[#f5f5f7] border border-black/[0.06] px-3.5 py-2.5 space-y-0.5 text-[12px]"
              >
                <span className="font-semibold text-[#6e6e73] text-[10.5px] uppercase">
                  {c.verdict === "PARTIAL"
                    ? t("Partial", "部分一致")
                    : t("Unsupported", "无依据")}
                </span>
                <p className="text-[#1d1d1f] leading-snug">{c.claim_text}</p>
              </div>
            ))}
            {needsReview.map((c) => (
              <div
                key={c.id}
                className="rounded-2xl bg-[#ff9500]/[0.06] border border-[#ff9500]/20 px-3.5 py-2.5 space-y-0.5 text-[12px]"
              >
                <span className="font-semibold text-[#b45309] text-[10.5px] uppercase">
                  {t("Citation unverified · Needs review", "引用未核实 · 待复核")}
                </span>
                <p className="text-[#1d1d1f] leading-snug">{c.claim_text}</p>
              </div>
            ))}
          </>
        )}
      </div>

      {/* Inspect Full PDF Highlights CTA */}
      <button
        type="button"
        onClick={() => onInspect(audit)}
        className="w-full inline-flex items-center justify-center gap-1.5 rounded-full border border-black/[0.1] bg-white px-4 py-2 text-[12.5px] font-medium text-[#1d1d1f] hover:bg-[#f5f5f7] active:scale-[0.985] transition-all cursor-pointer"
      >
        <ExternalLink className="h-3.5 w-3.5 text-[#0071e3]" />
        <span>{t("Open full PDF highlight audit", "打开完整原文高亮报告")}</span>
      </button>
    </section>
  );
}

export function BattleView({
  data,
  onBack,
  onOpenNewBattle,
  onInspectAudit,
}: BattleViewProps) {
  const { t } = useI18n();
  const [hideTitle, setHideTitle] = useState(false);

  return (
    <div className="space-y-5 animate-apple-fade-up">
      <section className="apple-surface rounded-[22px] px-5 sm:px-6 py-4 sm:py-5">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2 text-[12px] text-[#6e6e73]">
              <button
                type="button"
                onClick={onBack}
                className="inline-flex items-center gap-1 font-medium text-[#0071e3] hover:underline cursor-pointer"
              >
                <ArrowLeft className="h-3.5 w-3.5" />
                <span>{t("Home", "首页")}</span>
              </button>
              <span className="text-black/15">·</span>
              <span className="inline-flex items-center gap-1 font-medium text-[#1d1d1f]">
                <Swords className="h-3.5 w-3.5 text-[#0071e3]" />
                {t("AI Summary Battle", "AI 摘要幻觉擂台")}
              </span>
              <span className="text-black/15">·</span>
              <button
                type="button"
                onClick={onOpenNewBattle}
                className="text-[#6e6e73] hover:text-[#1d1d1f] underline underline-offset-2 cursor-pointer"
              >
                {t("Run another battle", "发起新对决")}
              </button>
            </div>

            <h1 className="text-[18px] sm:text-[21px] font-semibold tracking-[-0.025em] text-[#1d1d1f] truncate">
              {data.document_title}
            </h1>
            <p className="text-[13px] text-[#424245]">
              {data.verdict_reason}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <label className="inline-flex items-center gap-1.5 text-[11.5px] text-[#6e6e73] cursor-pointer select-none">
              <input
                type="checkbox"
                checked={hideTitle}
                onChange={(e) => setHideTitle(e.target.checked)}
                className="accent-[#1d1d1f]"
              />
              {t("Hide doc title", "隐藏文档标题")}
            </label>
            <button
              type="button"
              onClick={() => downloadBattleShareCard(data, { anonymizeTitle: hideTitle })}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-4 py-2 text-[12px] font-medium text-white hover:bg-[#2c2c2e] active:scale-[0.975] transition-all cursor-pointer shadow-xs"
            >
              <ImageDown className="h-3.5 w-3.5" />
              <span>{t("Download Battle Card (.png)", "下载分享战报图 (.png)")}</span>
            </button>
          </div>
        </div>
      </section>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5 items-start">
        <ContestantCard
          entry={data.entry_a}
          isWinner={data.winner === "A"}
          isTie={data.winner === "TIE"}
          onInspect={onInspectAudit}
        />
        <ContestantCard
          entry={data.entry_b}
          isWinner={data.winner === "B"}
          isTie={data.winner === "TIE"}
          onInspect={onInspectAudit}
        />
      </div>
    </div>
  );
}
