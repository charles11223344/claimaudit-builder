import { ArrowRight, Loader2 } from "lucide-react";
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
  earnings_q3: "Q3 financial report with growth & margin errors",
  clinical_ml: "Clinical ML paper with sample size & p-value errors",
  student_lease: "Lease agreement with hidden buyout & late fees",
};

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
        className="flex flex-wrap items-center gap-1"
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
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer disabled:opacity-50 ${
                isActive
                  ? "bg-slate-900 text-white"
                  : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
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
    <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
      {samples.map((sample) => {
        const isLoading = loadingSampleId === sample.sample_id;
        const subtitle = SHORT_SUBTITLES[sample.sample_id] ?? sample.description;

        return (
          <button
            key={sample.sample_id}
            type="button"
            disabled={disabled}
            onClick={() => onSelectSample(sample)}
            className="group flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-5 text-left transition-all hover:border-slate-400 hover:shadow-sm cursor-pointer disabled:opacity-50"
          >
            <div>
              <div className="flex items-center justify-between text-xs text-slate-400 mb-2">
                <span>{sample.category}</span>
                <span>{sample.page_count} pages</span>
              </div>
              <h3 className="text-base font-semibold text-slate-900">
                {sample.title}
              </h3>
              <p className="mt-1.5 text-sm leading-relaxed text-slate-500">
                {subtitle}
              </p>
            </div>

            <div className="mt-5 inline-flex items-center gap-1.5 text-xs font-semibold text-slate-900">
              {isLoading ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>Auditing…</span>
                </>
              ) : (
                <>
                  <span>Try demo</span>
                  <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
                </>
              )}
            </div>
          </button>
        );
      })}
    </div>
  );
}
