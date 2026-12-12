import { useState, type MouseEvent } from "react";
import { Check, ThumbsDown, ThumbsUp, X } from "lucide-react";
import { useI18n } from "../i18n";
import type {
  FeedbackItemType,
  FeedbackReason,
  FeedbackRecordState,
  FeedbackSubmission,
  Verdict,
} from "../types";

interface FeedbackBarProps {
  itemId: string;
  itemType: FeedbackItemType;
  currentVerdict?: Verdict;
  value?: FeedbackRecordState;
  onSubmit: (submission: FeedbackSubmission) => Promise<void>;
}

const CLAIM_REASONS: { key: FeedbackReason; label: string; labelZh: string }[] = [
  { key: "wrong_verdict", label: "Wrong verdict", labelZh: "判决有误" },
  { key: "numbers_misread", label: "Numbers misread", labelZh: "数字识别错" },
  { key: "wrong_page", label: "Wrong page", labelZh: "页码不对" },
  { key: "other", label: "Other", labelZh: "其他" },
];

const OMISSION_REASONS: { key: FeedbackReason; label: string; labelZh: string }[] = [
  { key: "not_omitted", label: "Already in summary", labelZh: "摘要里已有" },
  { key: "not_important", label: "Not important", labelZh: "不重要" },
  { key: "wrong_page", label: "Wrong page", labelZh: "页码不对" },
  { key: "other", label: "Other", labelZh: "其他" },
];

const VERDICT_OPTIONS: { key: Verdict; label: string; labelZh: string }[] = [
  { key: "SUPPORTED", label: "Supported", labelZh: "已证实" },
  { key: "PARTIAL", label: "Partial", labelZh: "部分一致" },
  { key: "CONTRADICTED", label: "Contradicted", labelZh: "矛盾" },
  { key: "UNSUPPORTED", label: "Unsupported", labelZh: "无依据" },
  { key: "NEEDS_REVIEW", label: "Needs review", labelZh: "待复核" },
  { key: "OPINION", label: "Opinion", labelZh: "观点" },
];

export function FeedbackBar({
  itemId,
  itemType,
  currentVerdict,
  value,
  onSubmit,
}: FeedbackBarProps) {
  const { t } = useI18n();
  const [pickerOpen, setPickerOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [errorNote, setErrorNote] = useState<string | null>(null);

  const stop = (e: MouseEvent) => {
    e.stopPropagation();
  };

  const send = async (
    vote: "up" | "down",
    reason?: FeedbackReason,
    expectedVerdict?: Verdict
  ) => {
    setBusy(true);
    setErrorNote(null);
    try {
      await onSubmit({
        itemId,
        itemType,
        vote,
        reason,
        expectedVerdict,
      });
    } catch (err: unknown) {
      const msg =
        err && typeof err === "object" && "status" in err && (err as { status?: number }).status === 404
          ? t("Session expired", "会话已过期")
          : t("Couldn't save", "保存失败");
      setErrorNote(msg);
    } finally {
      setBusy(false);
    }
  };

  const handleThumbUp = (e: MouseEvent) => {
    stop(e);
    if (busy) return;
    setPickerOpen(false);
    void send("up", "correct");
  };

  const handleThumbDown = (e: MouseEvent) => {
    stop(e);
    if (busy) return;
    setErrorNote(null);
    setPickerOpen((prev) => !prev);
  };

  const handlePickReason = (e: MouseEvent, reason: FeedbackReason) => {
    stop(e);
    if (busy) return;
    void send("down", reason, reason === "wrong_verdict" ? value?.expectedVerdict : undefined);
    if (reason !== "wrong_verdict") {
      setPickerOpen(false);
    }
  };

  const handlePickExpected = (e: MouseEvent, expected: Verdict) => {
    stop(e);
    if (busy) return;
    void send("down", "wrong_verdict", expected);
    setPickerOpen(false);
  };

  const reasons = itemType === "claim" ? CLAIM_REASONS : OMISSION_REASONS;
  const activeUp = value?.vote === "up";
  const activeDown = value?.vote === "down";

  return (
    <div
      onClick={stop}
      onKeyDown={(e) => e.stopPropagation()}
      className="pt-1.5 border-t border-black/[0.04]"
    >
      <div className="flex items-center justify-between gap-2 text-[11px] text-[#86868b]">
        <span className="truncate">
          {errorNote ? (
            <span className="text-[#b45309]">{errorNote}</span>
          ) : activeUp ? (
            <span className="inline-flex items-center gap-1 text-[#15803d]">
              <Check className="h-3 w-3" strokeWidth={2.5} />
              {t("Label saved · no text stored", "已记录匿名标签 · 不存正文")}
            </span>
          ) : activeDown ? (
            <span className="inline-flex items-center gap-1 text-[#c81e1e]">
              <Check className="h-3 w-3" strokeWidth={2.5} />
              {t("Flagged", "已反馈")} (
              {(() => {
                const match = reasons.find((r) => r.key === value?.reason);
                return match ? t(match.label, match.labelZh) : t("Issue", "有误");
              })()}
              {value?.expectedVerdict
                ? ` → ${(() => {
                    const vm = VERDICT_OPTIONS.find((v) => v.key === value.expectedVerdict);
                    return vm ? t(vm.label, vm.labelZh) : value.expectedVerdict;
                  })()}`
                : ""}
              )
            </span>
          ) : (
            <span className="opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
              {t("Accurate?", "准确吗？")}
            </span>
          )}
        </span>

        <div
          className={`inline-flex items-center gap-1 shrink-0 transition-opacity ${
            activeUp || activeDown || pickerOpen
              ? "opacity-100"
              : "opacity-60 group-hover:opacity-100 focus-within:opacity-100"
          }`}
        >
          <button
            type="button"
            disabled={busy}
            onClick={handleThumbUp}
            title="Helpful — accurate finding (sends anonymous label only, no text)"
            aria-label="Mark finding accurate"
            aria-pressed={activeUp}
            className={`inline-flex items-center justify-center h-6 w-6 rounded-full transition-colors cursor-pointer disabled:opacity-40 ${
              activeUp
                ? "bg-[#34c759]/15 text-[#15803d]"
                : "text-[#86868b] hover:bg-black/[0.05] hover:text-[#1d1d1f]"
            }`}
          >
            <ThumbsUp className="h-3 w-3" strokeWidth={2} />
          </button>

          <button
            type="button"
            disabled={busy}
            onClick={handleThumbDown}
            title="Flag wrong verdict, page, or numbers (anonymous label only, no text)"
            aria-label="Flag incorrect finding"
            aria-expanded={pickerOpen}
            aria-pressed={activeDown}
            className={`inline-flex items-center gap-1 h-6 rounded-full px-2 text-[11px] font-medium transition-colors cursor-pointer disabled:opacity-40 ${
              activeDown || pickerOpen
                ? "bg-[#ff3b30]/12 text-[#c81e1e]"
                : "text-[#86868b] hover:bg-black/[0.05] hover:text-[#1d1d1f]"
            }`}
          >
            <ThumbsDown className="h-3 w-3" strokeWidth={2} />
            <span className="hidden sm:inline">{t("Flag", "判错了")}</span>
          </button>
        </div>
      </div>

      {pickerOpen && (
        <div className="mt-2 rounded-[12px] bg-[#f5f5f7] border border-black/[0.05] p-2.5 space-y-2">
          <div className="flex items-center justify-between gap-2 text-[10.5px] text-[#6e6e73]">
            <span>
              {t(
                "What was wrong? (Anonymous label · no text saved)",
                "哪里有问题？（仅匿名标签 · 不存任何文本）"
              )}
            </span>
            <button
              type="button"
              onClick={(e) => {
                stop(e);
                setPickerOpen(false);
              }}
              aria-label="Close feedback options"
              className="text-[#86868b] hover:text-[#1d1d1f] cursor-pointer"
            >
              <X className="h-3 w-3" />
            </button>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {reasons.map((r) => {
              const selected = activeDown && value?.reason === r.key;
              return (
                <button
                  key={r.key}
                  type="button"
                  disabled={busy}
                  onClick={(e) => handlePickReason(e, r.key)}
                  className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer disabled:opacity-40 ${
                    selected
                      ? "bg-[#1d1d1f] text-white"
                      : "bg-white text-[#1d1d1f] border border-black/[0.08] hover:border-black/25"
                  }`}
                >
                  {t(r.label, r.labelZh)}
                </button>
              );
            })}
          </div>

          {itemType === "claim" && activeDown && value?.reason === "wrong_verdict" && (
            <div className="pt-1 border-t border-black/[0.05] flex flex-wrap items-center gap-1.5">
              <span className="text-[10.5px] text-[#6e6e73] mr-0.5">
                {t("Should be:", "应判为：")}
              </span>
              {VERDICT_OPTIONS.filter((v) => v.key !== currentVerdict).map((v) => {
                const selected = value?.expectedVerdict === v.key;
                return (
                  <button
                    key={v.key}
                    type="button"
                    disabled={busy}
                    onClick={(e) => handlePickExpected(e, v.key)}
                    className={`rounded-full px-2 py-0.5 text-[10.5px] font-medium transition-colors cursor-pointer disabled:opacity-40 ${
                      selected
                        ? "bg-[#0071e3] text-white"
                        : "bg-white text-[#424245] border border-black/[0.08] hover:border-[#0071e3]/50"
                    }`}
                  >
                    {t(v.label, v.labelZh)}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
