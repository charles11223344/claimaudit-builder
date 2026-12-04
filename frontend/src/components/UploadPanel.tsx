import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  FileUp,
  Loader2,
  Sparkles,
  FileText,
  X,
  CheckCircle2,
} from "lucide-react";
import type { RunAuditParams, SamplePackMetadata } from "../types";

interface UploadPanelProps {
  isOpen: boolean;
  onClose: () => void;
  onSubmit: (params: RunAuditParams) => Promise<void>;
  samples: SamplePackMetadata[];
  initialSample?: SamplePackMetadata | null;
  isLoading: boolean;
  maxFileMb?: number;
  maxPages?: number;
  errorMessage?: string | null;
}

export function UploadPanel({
  isOpen,
  onClose,
  onSubmit,
  samples,
  initialSample = null,
  isLoading,
  maxFileMb = 10,
  maxPages = 30,
  errorMessage = null,
}: UploadPanelProps) {
  const [mode, setMode] = useState<"paste" | "self_audit">("paste");
  const [sourceMode, setSourceMode] = useState<"upload" | "sample">(
    initialSample ? "sample" : "upload"
  );
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedSampleId, setSelectedSampleId] = useState<string>(
    initialSample?.sample_id ?? samples[0]?.sample_id ?? ""
  );
  const [summaryText, setSummaryText] = useState<string>(
    initialSample?.summary_text ?? ""
  );
  const [localError, setLocalError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (isOpen) {
      setLocalError(null);
      if (initialSample) {
        setSourceMode("sample");
        setSelectedSampleId(initialSample.sample_id);
        setSummaryText(initialSample.summary_text);
      } else {
        setSourceMode("upload");
      }
    }
  }, [isOpen, initialSample]);

  if (!isOpen) return null;

  const validateAndSetFile = (file: File | null) => {
    setLocalError(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setLocalError("Only PDF files (.pdf) are supported.");
      return;
    }
    if (file.size > maxFileMb * 1024 * 1024) {
      setLocalError(`File exceeds the ${maxFileMb} MB size limit.`);
      return;
    }
    setSelectedFile(file);
  };

  const handleSampleChange = (sampleId: string) => {
    setSelectedSampleId(sampleId);
    const match = samples.find((s) => s.sample_id === sampleId);
    if (match) {
      setSummaryText(match.summary_text);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);

    if (sourceMode === "upload" && !selectedFile) {
      setLocalError("Please choose a PDF file to audit.");
      return;
    }
    if (sourceMode === "sample" && !selectedSampleId) {
      setLocalError("Please select a sample document.");
      return;
    }
    if (mode === "paste" && !summaryText.trim()) {
      setLocalError(
        "Paste an AI summary or memo to audit, or switch to 'Generate AI Summary & Self-Audit'."
      );
      return;
    }

    await onSubmit({
      file: sourceMode === "upload" ? selectedFile : null,
      sampleId: sourceMode === "sample" ? selectedSampleId : null,
      summaryText: mode === "paste" ? summaryText.trim() : undefined,
      autoGenerateSummary: mode === "self_audit",
    });
  };

  const displayedError = localError || errorMessage;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/35 backdrop-blur-[2px]"
      role="dialog"
      aria-modal="true"
      aria-labelledby="upload-panel-title"
    >
      <div
        className="fixed inset-0"
        onClick={() => {
          if (!isLoading) onClose();
        }}
      />

      <div className="relative z-10 flex h-full w-full max-w-xl flex-col bg-white shadow-2xl border-l border-slate-200">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <div>
            <h2
              id="upload-panel-title"
              className="font-serif text-xl font-semibold text-slate-900"
            >
              Audit a PDF &amp; Summary
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">
              Stateless in-memory verification · Max {maxFileMb} MB · Max {maxPages} pages
            </p>
          </div>
          <button
            type="button"
            disabled={isLoading}
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700 cursor-pointer disabled:opacity-40"
            aria-label="Close upload drawer"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Body */}
        <form onSubmit={handleSubmit} className="flex flex-1 flex-col overflow-y-auto px-6 py-5 space-y-5">
          {/* Step 1: Source PDF Selection */}
          <div>
            <div className="flex items-center justify-between mb-2">
              <label className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                1. Source PDF Document
              </label>
              <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setSourceMode("upload")}
                  className={`rounded-md px-2.5 py-1 font-medium transition-colors cursor-pointer ${
                    sourceMode === "upload"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Upload PDF
                </button>
                <button
                  type="button"
                  onClick={() => setSourceMode("sample")}
                  className={`rounded-md px-2.5 py-1 font-medium transition-colors cursor-pointer ${
                    sourceMode === "sample"
                      ? "bg-white text-slate-900 shadow-xs"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Use Sample PDF
                </button>
              </div>
            </div>

            {sourceMode === "upload" ? (
              <div
                onDragOver={(e) => {
                  e.preventDefault();
                  setIsDragging(true);
                }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={(e) => {
                  e.preventDefault();
                  setIsDragging(false);
                  const dropped = e.dataTransfer.files?.[0] ?? null;
                  validateAndSetFile(dropped);
                }}
                onClick={() => fileInputRef.current?.click()}
                className={`flex flex-col items-center justify-center rounded-xl border-2 border-dashed px-4 py-7 text-center transition-colors cursor-pointer ${
                  isDragging
                    ? "border-slate-900 bg-slate-50"
                    : selectedFile
                      ? "border-emerald-300 bg-emerald-50/40"
                      : "border-slate-200 bg-[#fafaf8] hover:border-slate-300 hover:bg-slate-50"
                }`}
              >
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf,application/pdf"
                  className="hidden"
                  onChange={(e) => validateAndSetFile(e.target.files?.[0] ?? null)}
                />
                {selectedFile ? (
                  <>
                    <CheckCircle2 className="h-7 w-7 text-emerald-600 mb-2" />
                    <p className="text-sm font-semibold text-slate-900">
                      {selectedFile.name}
                    </p>
                    <p className="font-mono text-xs text-slate-500 mt-0.5">
                      {(selectedFile.size / (1024 * 1024)).toFixed(2)} MB · Click to replace
                    </p>
                  </>
                ) : (
                  <>
                    <FileUp className="h-7 w-7 text-slate-400 mb-2" />
                    <p className="text-sm font-medium text-slate-800">
                      Drop a PDF here or <span className="underline">browse files</span>
                    </p>
                    <p className="text-xs text-slate-500 mt-1">
                      Digital text PDFs (reports, papers, policies) up to {maxFileMb} MB &amp; {maxPages} pages
                    </p>
                  </>
                )}
              </div>
            ) : (
              <div className="space-y-2">
                <select
                  value={selectedSampleId}
                  onChange={(e) => handleSampleChange(e.target.value)}
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
                >
                  {samples.map((s) => (
                    <option key={s.sample_id} value={s.sample_id}>
                      {s.title} — {s.document_title} ({s.page_count}p)
                    </option>
                  ))}
                </select>
                <p className="text-xs text-slate-500">
                  Modify the summary below to test how ClaimAudit catches your own edits, or switch to Self-Audit mode.
                </p>
              </div>
            )}
          </div>

          {/* Step 2: Audit Mode Toggle */}
          <div>
            <label className="block text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
              2. Audit Mode
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <button
                type="button"
                onClick={() => setMode("paste")}
                className={`flex items-start gap-2.5 rounded-xl border p-3.5 text-left transition-all cursor-pointer ${
                  mode === "paste"
                    ? "border-slate-900 bg-slate-900 text-white shadow-xs"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                }`}
              >
                <FileText
                  className={`h-4 w-4 mt-0.5 shrink-0 ${
                    mode === "paste" ? "text-amber-300" : "text-slate-400"
                  }`}
                />
                <div>
                  <div className="text-xs font-semibold">Audit Pasted Summary</div>
                  <div
                    className={`text-[11px] mt-0.5 leading-snug ${
                      mode === "paste" ? "text-slate-300" : "text-slate-500"
                    }`}
                  >
                    Fact-check an AI memo, brief, or executive summary you paste below.
                  </div>
                </div>
              </button>

              <button
                type="button"
                onClick={() => setMode("self_audit")}
                className={`flex items-start gap-2.5 rounded-xl border p-3.5 text-left transition-all cursor-pointer ${
                  mode === "self_audit"
                    ? "border-slate-900 bg-slate-900 text-white shadow-xs"
                    : "border-slate-200 bg-white text-slate-700 hover:border-slate-300"
                }`}
              >
                <Sparkles
                  className={`h-4 w-4 mt-0.5 shrink-0 ${
                    mode === "self_audit" ? "text-amber-300" : "text-slate-400"
                  }`}
                />
                <div>
                  <div className="text-xs font-semibold">Generate AI Summary &amp; Self-Audit</div>
                  <div
                    className={`text-[11px] mt-0.5 leading-snug ${
                      mode === "self_audit" ? "text-slate-300" : "text-slate-500"
                    }`}
                  >
                    Generates a fresh summary of the PDF first, then audits every claim live.
                  </div>
                </div>
              </button>
            </div>
          </div>

          {/* Step 3: Summary Input */}
          {mode === "paste" ? (
            <div className="flex-1 flex flex-col">
              <div className="flex items-center justify-between mb-1.5">
                <label
                  htmlFor="summary-textarea"
                  className="text-xs font-semibold uppercase tracking-wider text-slate-500"
                >
                  3. Summary / Memo to Verify
                </label>
                <span className="font-mono text-[11px] text-slate-400">
                  {summaryText.trim().length} chars
                </span>
              </div>
              <textarea
                id="summary-textarea"
                rows={7}
                value={summaryText}
                onChange={(e) => setSummaryText(e.target.value)}
                placeholder="Paste the AI-generated summary, executive brief, or research abstract you want audited against the source PDF..."
                className="w-full flex-1 rounded-xl border border-slate-200 bg-[#fafaf8] px-3.5 py-3 text-sm leading-relaxed text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:bg-white focus:outline-none resize-y"
              />
            </div>
          ) : (
            <div className="rounded-xl border border-amber-200/80 bg-amber-50/60 p-4">
              <div className="flex items-start gap-2.5">
                <Sparkles className="h-4 w-4 text-amber-700 mt-0.5 shrink-0" />
                <div className="text-xs leading-relaxed text-amber-950">
                  <span className="font-semibold">Self-Audit Pipeline Active:</span>{" "}
                  ClaimAudit will generate a 1-paragraph summary from your PDF, decompose it into
                  atomic factual/numeric claims, deterministically verify each citation against
                  exact page text, and score its trustworthiness.
                </div>
              </div>
            </div>
          )}

          {displayedError && (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs text-rose-900"
            >
              <AlertCircle className="h-4 w-4 text-rose-600 shrink-0 mt-0.5" />
              <div>
                <div className="font-semibold">Audit Request Error</div>
                <p className="mt-0.5 leading-relaxed">{displayedError}</p>
              </div>
            </div>
          )}

          {/* Footer Submit */}
          <div className="flex items-center justify-end gap-2.5 border-t border-slate-200 pt-4 mt-auto">
            <button
              type="button"
              disabled={isLoading}
              onClick={onClose}
              className="rounded-lg border border-slate-200 bg-white px-4 py-2.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 cursor-pointer disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isLoading}
              className="inline-flex items-center gap-2 rounded-lg bg-slate-900 px-5 py-2.5 text-xs font-semibold text-white hover:bg-slate-800 cursor-pointer disabled:opacity-50"
            >
              {isLoading ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Running Verification...
                </>
              ) : mode === "self_audit" ? (
                <>
                  <Sparkles className="h-4 w-4" />
                  Generate &amp; Self-Audit
                </>
              ) : (
                "Run Verification Audit"
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
