import { Activity, ChevronRight, FileText, Loader2, TrendingUp } from "lucide-react";
import type { SamplePackMetadata } from "../types";

interface SampleSelectorProps {
  samples: SamplePackMetadata[];
  activeSampleId: string | null;
  loadingSampleId: string | null;
  disabled?: boolean;
  variant: "bar" | "cards";
  onSelectSample: (sample: SamplePackMetadata) => void;
}

const SHORT_SUBTITLES: Record<string, string> = {
  earnings_q3: "Q3 report with subtle growth and gross margin swaps.",
  clinical_ml: "Cardiology study with overstated sample size and p-value.",
  student_lease: "Apartment lease hiding a $2,700 buyout and late-fee trap.",
};

const SAMPLE_ICON_STYLES: Record<
  string,
  { bg: string; fg: string; kind: "earnings" | "clinical" | "lease" }
> = {
  earnings_q3: {
    bg: "bg-[#34c759]/12",
    fg: "text-[#15803d]",
    kind: "earnings",
  },
  clinical_ml: {
    bg: "bg-[#0071e3]/10",
    fg: "text-[#0071e3]",
    kind: "clinical",
  },
  student_lease: {
    bg: "bg-[#af52de]/12",
    fg: "text-[#7e22ce]",
    kind: "lease",
  },
};

function renderSampleIcon(sampleId: string) {
  const style = SAMPLE_ICON_STYLES[sampleId] ?? {
    bg: "bg-black/[0.05]",
    fg: "text-[#1d1d1f]",
    kind: "lease" as const,
  };
  return (
    <span
      className={`flex h-9 w-9 items-center justify-center rounded-[11px] ${style.bg} ${style.fg}`}
      aria-hidden="true"
    >
      {style.kind === "earnings" ? (
        <TrendingUp className="h-[18px] w-[18px]" strokeWidth={1.9} />
      ) : style.kind === "clinical" ? (
        <Activity className="h-[18px] w-[18px]" strokeWidth={1.9} />
      ) : (
        <FileText className="h-[18px] w-[18px]" strokeWidth={1.9} />
      )}
    </span>
  );
}

export function SampleSelector({
  samples,
  activeSampleId,
  loadingSampleId,
  disabled = false,
  variant,
  onSelectSample,
}: SampleSelectorProps) {
  if (variant === "bar") {
    return (
      <div
        className="inline-flex items-center rounded-full bg-black/[0.048] p-0.5"
        role="group"
        aria-label="Sample documents"
      >
        {samples.map((sample) => {
          const isActive = activeSampleId === sample.sample_id;
          const isLoading = loadingSampleId === sample.sample_id;
          return (
            <button
              key={sample.sample_id}
              type="button"
              disabled={disabled}
              onClick={() => onSelectSample(sample)}
              className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1 text-[12px] font-medium tracking-[-0.01em] transition-all duration-200 cursor-pointer disabled:opacity-50 ${
                isActive
                  ? "bg-white text-[#1d1d1f] shadow-[0_1px_3px_rgba(0,0,0,0.09),0_1px_1px_rgba(0,0,0,0.04)]"
                  : "text-[#6e6e73] hover:text-[#1d1d1f]"
              }`}
            >
              {isLoading && <Loader2 className="h-3 w-3 animate-spin" />}
              <span>{sample.title}</span>
            </button>
          );
        })}
      </div>
    );
  }

  return (
    <div className="grid grid-cols-1 md:grid-cols-3 gap-4 sm:gap-5">
      {samples.map((sample) => {
        const isLoading = loadingSampleId === sample.sample_id;
        const subtitle = SHORT_SUBTITLES[sample.sample_id] ?? sample.description;

        return (
          <button
            key={sample.sample_id}
            type="button"
            disabled={disabled}
            onClick={() => onSelectSample(sample)}
            className="apple-surface-interactive group flex flex-col justify-between rounded-[22px] p-6 text-left cursor-pointer disabled:opacity-50"
          >
            <div>
              <div className="flex items-center justify-between gap-2 mb-4">
                {renderSampleIcon(sample.sample_id)}
                <span className="rounded-full bg-black/[0.04] px-2.5 py-0.5 text-[11px] font-medium text-[#6e6e73] tabular-nums">
                  {sample.page_count} pages
                </span>
              </div>

              <div className="text-[11px] font-medium tracking-[0.01em] text-[#86868b]">
                {sample.category}
              </div>
              <h3 className="mt-1 text-[17px] font-semibold tracking-[-0.022em] text-[#1d1d1f]">
                {sample.title}
              </h3>
              <p className="mt-1.5 text-[13.5px] leading-[1.48] text-[#6e6e73]">
                {subtitle}
              </p>
            </div>

            <div className="mt-6 inline-flex items-center gap-0.5 text-[13px] font-medium text-[#0071e3]">
              {isLoading ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin mr-1" />
                  <span>Auditing…</span>
                </>
              ) : (
                <>
                  <span>Try demo</span>
                  <ChevronRight className="h-3.5 w-3.5 transition-transform duration-200 group-hover:translate-x-0.5" />
                </>
              )}
            </div>
          </button>
        );
      })}
    </div>
  );
}
