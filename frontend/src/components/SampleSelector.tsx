import {
  ArrowRight,
  FileText,
  FlaskConical,
  Home,
  Loader2,
  SlidersHorizontal,
  TrendingUp,
} from "lucide-react";
import type { SamplePackMetadata } from "../types";

interface SampleSelectorProps {
  samples: SamplePackMetadata[];
  activeSampleId: string | null;
  loadingSampleId: string | null;
  disabled?: boolean;
  variant: "bar" | "cards";
  onSelectSample: (sample: SamplePackMetadata) => void;
  onCustomizeSample?: (sample: SamplePackMetadata) => void;
}

function getSampleIcon(sampleId: string) {
  switch (sampleId) {
    case "earnings_q3":
      return TrendingUp;
    case "clinical_ml":
      return FlaskConical;
    case "student_lease":
      return Home;
    default:
      return FileText;
  }
}

function getCategoryStyle(sampleId: string): string {
  switch (sampleId) {
    case "earnings_q3":
      return "bg-blue-50 text-blue-800 border-blue-200/80";
    case "clinical_ml":
      return "bg-teal-50 text-teal-800 border-teal-200/80";
    case "student_lease":
      return "bg-amber-50 text-amber-900 border-amber-200/80";
    default:
      return "bg-slate-100 text-slate-700 border-slate-200";
  }
}

export function SampleSelector({
  samples,
  activeSampleId,
  loadingSampleId,
  disabled = false,
  variant,
  onSelectSample,
  onCustomizeSample,
}: SampleSelectorProps) {
  if (variant === "bar") {
    return (
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="One-click sample audits">
        <span className="hidden xl:inline text-[11px] font-medium uppercase tracking-wider text-slate-400 mr-1">
          1-Click Demos:
        </span>
        {samples.map((sample) => {
          const Icon = getSampleIcon(sample.sample_id);
          const isActive = activeSampleId === sample.sample_id;
          const isLoading = loadingSampleId === sample.sample_id;
          return (
            <button
              key={sample.sample_id}
              type="button"
              disabled={disabled}
              onClick={() => onSelectSample(sample)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-all cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed ${
                isActive
                  ? "border-slate-900 bg-slate-900 text-white shadow-xs"
                  : "border-slate-200/90 bg-white text-slate-700 hover:border-slate-400 hover:bg-slate-50"
              }`}
              title={`Run 1-click audit: ${sample.document_title}`}
            >
              {isLoading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Icon className="h-3.5 w-3.5 shrink-0" />
              )}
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
        const Icon = getSampleIcon(sample.sample_id);
        const isLoading = loadingSampleId === sample.sample_id;
        return (
          <div
            key={sample.sample_id}
            className="group relative flex flex-col justify-between rounded-xl border border-slate-200/90 bg-white p-5 shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-all hover:border-slate-300 hover:shadow-[0_8px_24px_rgba(15,23,42,0.06)]"
          >
            <div>
              <div className="flex items-center justify-between gap-2 mb-3">
                <span
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide ${getCategoryStyle(
                    sample.sample_id
                  )}`}
                >
                  <Icon className="h-3 w-3" />
                  {sample.category}
                </span>
                <span className="font-mono text-[11px] text-slate-400">
                  {sample.page_count} pages
                </span>
              </div>

              <h3 className="font-serif text-lg font-semibold text-slate-900 leading-snug mb-1.5">
                {sample.title}
              </h3>
              <p className="text-xs leading-relaxed text-slate-600 mb-4">
                {sample.description}
              </p>

              {sample.highlights_preview.length > 0 && (
                <div className="mb-5 space-y-1.5 border-t border-slate-100 pt-3">
                  <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    Built-in Hallucination Traps
                  </div>
                  <ul className="space-y-1">
                    {sample.highlights_preview.map((item, idx) => (
                      <li
                        key={idx}
                        className="flex items-start gap-2 text-xs text-slate-700"
                      >
                        <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-rose-500/80" />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            <div className="flex items-center gap-2 pt-1">
              <button
                type="button"
                disabled={disabled}
                onClick={() => onSelectSample(sample)}
                className="flex-1 inline-flex items-center justify-center gap-2 rounded-lg bg-slate-900 px-3.5 py-2.5 text-xs font-semibold text-white transition-colors hover:bg-slate-800 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {isLoading ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Auditing...
                  </>
                ) : (
                  <>
                    Run 1-Click Audit
                    <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
                  </>
                )}
              </button>
              {onCustomizeSample && (
                <button
                  type="button"
                  disabled={disabled}
                  onClick={() => onCustomizeSample(sample)}
                  className="inline-flex items-center justify-center rounded-lg border border-slate-200 bg-white p-2.5 text-slate-600 transition-colors hover:border-slate-300 hover:bg-slate-50 hover:text-slate-900 cursor-pointer disabled:opacity-50"
                  title="Edit summary or try AI Self-Audit with this sample PDF"
                >
                  <SlidersHorizontal className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
