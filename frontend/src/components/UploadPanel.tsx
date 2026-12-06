import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Camera,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileUp,
  KeyRound,
  Loader2,
  Plus,
  X,
} from "lucide-react";
import type { ByokConfig, HealthQuota, RunAuditParams, SamplePackMetadata } from "../types";
import { compressPhotoFile, isImageFile, isPdfFile } from "../utils/imageCompress";

const MAX_PHOTO_PAGES = 12;

interface SelectedPhotoItem {
  id: string;
  file: File;
  previewUrl: string;
}

export const BYOK_STORAGE_KEY = "claimaudit_byok_v1";

export function loadSavedByok(): ByokConfig | null {
  try {
    const raw = window.localStorage.getItem(BYOK_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ByokConfig>;
    if (typeof parsed.apiKey === "string" && parsed.apiKey.trim()) {
      return {
        apiKey: parsed.apiKey.trim(),
        baseUrl: typeof parsed.baseUrl === "string" ? parsed.baseUrl.trim() : undefined,
        model: typeof parsed.model === "string" ? parsed.model.trim() : undefined,
      };
    }
  } catch {
    // Ignore storage access errors in private browsing contexts
  }
  return null;
}

const PROVIDER_PRESETS = [
  { label: "Groq", baseUrl: "https://api.groq.com/openai/v1", model: "llama-3.3-70b-versatile" },
  { label: "OpenRouter", baseUrl: "https://openrouter.ai/api/v1", model: "openai/gpt-4o-mini" },
  { label: "OpenAI", baseUrl: "https://api.openai.com/v1", model: "gpt-4o-mini" },
  { label: "Gemini", baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai/", model: "gemini-2.5-flash" },
  { label: "DeepSeek", baseUrl: "https://api.deepseek.com/v1", model: "deepseek-chat" },
] as const;

interface UploadPanelProps {
  isOpen: boolean;
  onClose: () => void;
  onSubmit: (params: RunAuditParams) => Promise<void>;
  samples: SamplePackMetadata[];
  initialByok?: ByokConfig | null;
  quota?: HealthQuota | null;
  autoExpandByok?: boolean;
  onUnlockAccessCode?: (code: string) => Promise<boolean>;
  onClearAccessCode?: () => Promise<void>;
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
  initialByok = null,
  quota = null,
  autoExpandByok = false,
  onUnlockAccessCode,
  onClearAccessCode,
  isLoading,
  maxFileMb = 10,
  maxPages = 30,
  errorMessage = null,
}: UploadPanelProps) {
  const [mode, setMode] = useState<"paste" | "self_audit">("paste");
  const [sourceMode, setSourceMode] = useState<"upload" | "sample">("upload");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedPhotos, setSelectedPhotos] = useState<SelectedPhotoItem[]>([]);
  const [isCompressing, setIsCompressing] = useState<boolean>(false);
  const [selectedSampleId, setSelectedSampleId] = useState<string>(
    samples[0]?.sample_id ?? ""
  );
  const [summaryText, setSummaryText] = useState<string>("");
  const [byokParamUnlocked] = useState<boolean>(() => {
    if (typeof window === "undefined") return false;
    return new URLSearchParams(window.location.search).get("byok") === "1";
  });
  const [byokOpen, setByokOpen] = useState<boolean>(
    autoExpandByok ||
      (typeof window !== "undefined" &&
        new URLSearchParams(window.location.search).get("byok") === "1")
  );
  const [apiKey, setApiKey] = useState<string>(initialByok?.apiKey ?? "");
  const [baseUrl, setBaseUrl] = useState<string>(
    initialByok?.baseUrl ?? PROVIDER_PRESETS[0].baseUrl
  );
  const [modelName, setModelName] = useState<string>(
    initialByok?.model ?? PROVIDER_PRESETS[0].model
  );
  const [rememberKey, setRememberKey] = useState<boolean>(() => Boolean(loadSavedByok()));
  const [accessCodeInput, setAccessCodeInput] = useState<string>("");
  const [unlockingCode, setUnlockingCode] = useState<boolean>(false);
  const [accessCodeMsg, setAccessCodeMsg] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const cameraInputRef = useRef<HTMLInputElement | null>(null);
  const photosRef = useRef<SelectedPhotoItem[]>([]);
  photosRef.current = selectedPhotos;

  useEffect(() => {
    return () => {
      for (const item of photosRef.current) {
        URL.revokeObjectURL(item.previewUrl);
      }
    };
  }, []);

  useEffect(() => {
    if (isOpen) {
      setLocalError(null);
      if (!selectedSampleId && samples[0]) {
        setSelectedSampleId(samples[0].sample_id);
      }
      if (
        autoExpandByok ||
        (quota?.enabled && quota.remaining_today === 0 && !apiKey.trim())
      ) {
        setByokOpen(true);
      }
    }
  }, [isOpen, samples, selectedSampleId, autoExpandByok, quota, apiKey]);

  if (!isOpen) return null;

  const clearPhotos = () => {
    setSelectedPhotos((prev) => {
      for (const item of prev) URL.revokeObjectURL(item.previewUrl);
      return [];
    });
  };

  const removePhoto = (id: string) => {
    setSelectedPhotos((prev) => {
      const target = prev.find((p) => p.id === id);
      if (target) URL.revokeObjectURL(target.previewUrl);
      return prev.filter((p) => p.id !== id);
    });
  };

  const handleIncomingFiles = async (fileList: FileList | File[] | null, appendPhotos = false) => {
    setLocalError(null);
    if (!fileList || fileList.length === 0) return;

    const incoming = Array.from(fileList);
    const pdfs = incoming.filter(isPdfFile);
    const images = incoming.filter(isImageFile);

    if (pdfs.length === 0 && images.length === 0) {
      setLocalError("Only PDF (.pdf) and photo images (.jpg, .png, .webp) are supported.");
      return;
    }
    if (pdfs.length > 0 && images.length > 0) {
      setLocalError("Please choose either a PDF file or photo images, not both together.");
      return;
    }

    if (pdfs.length > 0) {
      if (pdfs.length > 1) {
        setLocalError("Please choose one PDF file at a time (or multiple photos).");
        return;
      }
      const pdf = pdfs[0];
      if (pdf.size > maxFileMb * 1024 * 1024) {
        setLocalError(`File exceeds the ${maxFileMb} MB size limit.`);
        return;
      }
      clearPhotos();
      setSelectedFile(pdf);
      return;
    }

    // Handle 1+ camera/gallery photos with lightweight client-side compression
    const baseCount = appendPhotos ? selectedPhotos.length : 0;
    if (baseCount + images.length > MAX_PHOTO_PAGES) {
      setLocalError(`Maximum ${MAX_PHOTO_PAGES} photo pages per audit.`);
      return;
    }

    setIsCompressing(true);
    try {
      const compressed = await Promise.all(images.map((img) => compressPhotoFile(img)));
      const existingBytes = appendPhotos
        ? selectedPhotos.reduce((acc, p) => acc + p.file.size, 0)
        : 0;
      const addedBytes = compressed.reduce((acc, f) => acc + f.size, 0);
      if (existingBytes + addedBytes > maxFileMb * 1024 * 1024) {
        setLocalError(`Total photo size exceeds the ${maxFileMb} MB limit. Remove a page or retake.`);
        return;
      }

      const newItems: SelectedPhotoItem[] = compressed.map((f, idx) => ({
        id: `${Date.now()}-${idx}-${Math.random().toString(36).slice(2, 7)}`,
        file: f,
        previewUrl: URL.createObjectURL(f),
      }));

      setSelectedFile(null);
      if (appendPhotos) {
        setSelectedPhotos((prev) => [...prev, ...newItems]);
      } else {
        setSelectedPhotos((prev) => {
          for (const item of prev) URL.revokeObjectURL(item.previewUrl);
          return newItems;
        });
      }
    } finally {
      setIsCompressing(false);
    }
  };

  const handleSampleChange = (sampleId: string) => {
    setSelectedSampleId(sampleId);
    const match = samples.find((s) => s.sample_id === sampleId);
    if (match) setSummaryText(match.summary_text);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalError(null);

    if (sourceMode === "upload" && !selectedFile && selectedPhotos.length === 0) {
      setLocalError("Please choose a PDF file or take a photo of your document.");
      return;
    }
    if (sourceMode === "sample" && !selectedSampleId) {
      setLocalError("Please choose a sample PDF.");
      return;
    }

    const trimmedSummary = summaryText.trim();
    const shouldAutoSummarize =
      mode === "self_audit" || (sourceMode === "upload" && !trimmedSummary);

    const nextByok: ByokConfig | null = apiKey.trim()
      ? {
          apiKey: apiKey.trim(),
          baseUrl: baseUrl.trim() || undefined,
          model: modelName.trim() || undefined,
        }
      : null;

    try {
      if (rememberKey && nextByok) {
        window.localStorage.setItem(BYOK_STORAGE_KEY, JSON.stringify(nextByok));
      } else {
        window.localStorage.removeItem(BYOK_STORAGE_KEY);
      }
    } catch {
      // Ignore storage access errors in private browsing contexts
    }

    await onSubmit({
      file: sourceMode === "upload" && selectedPhotos.length === 0 ? selectedFile : null,
      files:
        sourceMode === "upload" && selectedPhotos.length > 0
          ? selectedPhotos.map((p) => p.file)
          : null,
      sampleId: sourceMode === "sample" ? selectedSampleId : null,
      summaryText: !shouldAutoSummarize && trimmedSummary ? trimmedSummary : undefined,
      autoGenerateSummary: shouldAutoSummarize,
      byok: nextByok,
    });
  };

  const handleUnlockCode = async () => {
    if (!onUnlockAccessCode) return;
    const trimmed = accessCodeInput.trim();
    if (!trimmed) return;
    setUnlockingCode(true);
    setAccessCodeMsg(null);
    setLocalError(null);
    try {
      const ok = await onUnlockAccessCode(trimmed);
      if (ok) {
        setAccessCodeInput("");
        setByokOpen(false);
        setAccessCodeMsg("Unlimited access unlocked.");
      } else {
        setAccessCodeMsg("Invalid or expired access code.");
      }
    } finally {
      setUnlockingCode(false);
    }
  };

  const isPassUnlocked = Boolean(quota?.owner_unlocked);
  const quotaExhausted = Boolean(
    quota?.enabled && !isPassUnlocked && quota.remaining_today === 0
  );
  const showByokSection =
    quotaExhausted ||
    autoExpandByok ||
    byokOpen ||
    Boolean(apiKey.trim()) ||
    byokParamUnlocked;

  const displayedError = localError || errorMessage;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end apple-backdrop sm:p-3"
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

      <div className="relative z-10 flex h-full w-full max-w-[490px] flex-col bg-white sm:rounded-[26px] apple-sheet-shadow overflow-hidden animate-apple-slide-in pwa-safe-top pwa-safe-bottom">
        <div className="flex items-center justify-between border-b border-black/[0.06] px-6 py-4">
          <h2
            id="upload-panel-title"
            className="text-[16px] font-semibold tracking-[-0.02em] text-[#1d1d1f]"
          >
            Audit PDF or Photo
          </h2>
          <button
            type="button"
            disabled={isLoading}
            onClick={onClose}
            className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.09] hover:text-[#1d1d1f] transition-colors cursor-pointer disabled:opacity-40"
            aria-label="Close"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="flex flex-1 flex-col overflow-y-auto px-6 py-5 space-y-5">
          {/* Source PDF */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <label className="text-[12px] font-semibold tracking-[-0.01em] text-[#1d1d1f]">
                Source Document
              </label>
              <div className="inline-flex rounded-full bg-black/[0.05] p-0.5 text-[11.5px]">
                <button
                  type="button"
                  onClick={() => setSourceMode("upload")}
                  className={`rounded-full px-3 py-1 font-medium transition-all cursor-pointer ${
                    sourceMode === "upload"
                      ? "bg-white text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  Upload
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setSourceMode("sample");
                    const match = samples.find((s) => s.sample_id === selectedSampleId) ?? samples[0];
                    if (match && !summaryText.trim()) setSummaryText(match.summary_text);
                  }}
                  className={`rounded-full px-3 py-1 font-medium transition-all cursor-pointer ${
                    sourceMode === "sample"
                      ? "bg-white text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.08)]"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  Sample
                </button>
              </div>
            </div>

            {sourceMode === "upload" ? (
              <div className="space-y-2.5">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf,application/pdf,.jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
                  multiple
                  className="hidden"
                  onChange={(e) => {
                    void handleIncomingFiles(e.target.files, selectedPhotos.length > 0);
                    e.target.value = "";
                  }}
                />
                <input
                  ref={cameraInputRef}
                  type="file"
                  accept="image/*"
                  capture="environment"
                  className="hidden"
                  onChange={(e) => {
                    void handleIncomingFiles(e.target.files, true);
                    e.target.value = "";
                  }}
                />

                {selectedPhotos.length > 0 ? (
                  <div className="rounded-xl border border-emerald-200 bg-emerald-50/35 p-3 space-y-2.5">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium text-slate-800">
                        {selectedPhotos.length} photo page{selectedPhotos.length > 1 ? "s" : ""} ·{" "}
                        {(
                          selectedPhotos.reduce((acc, p) => acc + p.file.size, 0) /
                          (1024 * 1024)
                        ).toFixed(2)}{" "}
                        MB
                      </span>
                      <button
                        type="button"
                        onClick={clearPhotos}
                        className="text-slate-500 hover:text-slate-900 underline cursor-pointer"
                      >
                        Clear all
                      </button>
                    </div>

                    <div className="grid grid-cols-4 gap-2">
                      {selectedPhotos.map((item, idx) => (
                        <div
                          key={item.id}
                          className="relative aspect-[3/4] overflow-hidden rounded-lg border border-slate-200 bg-white"
                        >
                          <img
                            src={item.previewUrl}
                            alt={`Captured page ${idx + 1}`}
                            className="h-full w-full object-cover"
                          />
                          <span className="absolute bottom-1 left-1 rounded bg-slate-900/75 px-1.5 py-0.5 text-[10px] font-medium text-white">
                            P{idx + 1}
                          </span>
                          <button
                            type="button"
                            onClick={() => removePhoto(item.id)}
                            className="absolute top-1 right-1 flex h-5 w-5 items-center justify-center rounded-full bg-slate-900/75 text-white hover:bg-rose-600 cursor-pointer"
                            aria-label={`Remove page ${idx + 1}`}
                          >
                            <X className="h-3 w-3" />
                          </button>
                        </div>
                      ))}

                      {selectedPhotos.length < MAX_PHOTO_PAGES && (
                        <button
                          type="button"
                          disabled={isCompressing}
                          onClick={() => cameraInputRef.current?.click()}
                          className="flex aspect-[3/4] flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-slate-300 bg-white text-[10px] font-medium text-slate-600 hover:border-slate-500 hover:text-slate-900 cursor-pointer"
                        >
                          <Plus className="h-4 w-4" />
                          <span>Add page</span>
                        </button>
                      )}
                    </div>

                    <div className="flex items-center justify-between pt-0.5 text-[11px] text-slate-500">
                      <span>Auto-compressed · Vision + OCR ready</span>
                      <button
                        type="button"
                        disabled={isCompressing}
                        onClick={() => fileInputRef.current?.click()}
                        className="font-medium text-slate-700 hover:text-slate-900 underline cursor-pointer"
                      >
                        Add from gallery
                      </button>
                    </div>
                  </div>
                ) : (
                  <div
                    onDragOver={(e) => {
                      e.preventDefault();
                      setIsDragging(true);
                    }}
                    onDragLeave={() => setIsDragging(false)}
                    onDrop={(e) => {
                      e.preventDefault();
                      setIsDragging(false);
                      void handleIncomingFiles(e.dataTransfer.files, false);
                    }}
                    onClick={() => fileInputRef.current?.click()}
                    className={`flex flex-col items-center justify-center rounded-[18px] border border-dashed px-4 py-6 text-center transition-all cursor-pointer ${
                      isDragging
                        ? "border-[#0071e3] bg-[#0071e3]/[0.04]"
                        : selectedFile
                          ? "border-[#34c759]/50 bg-[#34c759]/[0.05]"
                          : "border-black/14 bg-[#f5f5f7]/75 hover:border-black/25 hover:bg-[#f5f5f7]"
                    }`}
                  >
                    {isCompressing ? (
                      <>
                        <Loader2 className="h-6 w-6 animate-spin text-slate-500 mb-1.5" />
                        <p className="text-xs font-medium text-slate-700">Optimizing photo…</p>
                      </>
                    ) : selectedFile ? (
                      <>
                        <CheckCircle2 className="h-6 w-6 text-emerald-600 mb-1.5" />
                        <p className="text-sm font-medium text-slate-900">{selectedFile.name}</p>
                        <p className="text-xs text-slate-500 mt-0.5">
                          {(selectedFile.size / (1024 * 1024)).toFixed(2)} MB · Click to change
                        </p>
                      </>
                    ) : (
                      <>
                        <FileUp className="h-6 w-6 text-slate-400 mb-1.5" />
                        <p className="text-sm text-slate-700">
                          Drop PDF or photos here, or <span className="font-medium underline">browse</span>
                        </p>
                        <p className="text-xs text-slate-400 mt-1">
                          PDF, JPG, PNG, WebP · Max {maxFileMb} MB · Up to {maxPages} PDF pages / {MAX_PHOTO_PAGES} photos
                        </p>
                      </>
                    )}
                  </div>
                )}

                {selectedPhotos.length === 0 && (
                  <button
                    type="button"
                    disabled={isLoading || isCompressing}
                    onClick={() => cameraInputRef.current?.click()}
                    className="flex w-full items-center justify-center gap-2 rounded-full bg-[#f5f5f7] border border-black/[0.06] px-4 py-2.5 text-[12.5px] font-medium text-[#1d1d1f] hover:bg-black/[0.07] active:scale-[0.985] transition-all cursor-pointer disabled:opacity-50"
                  >
                    <Camera className="h-4 w-4 text-[#0071e3]" />
                    <span>Take photo of paper document</span>
                  </button>
                )}
              </div>
            ) : (
              <select
                value={selectedSampleId}
                onChange={(e) => handleSampleChange(e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
              >
                {samples.map((s) => (
                  <option key={s.sample_id} value={s.sample_id}>
                    {s.title} ({s.page_count}p)
                  </option>
                ))}
              </select>
            )}
          </div>

          {/* Audit Mode */}
          <div className="space-y-2">
            <label className="block text-[12px] font-semibold tracking-[-0.01em] text-[#1d1d1f]">
              Summary Source
            </label>
            <div className="grid grid-cols-2 rounded-full bg-black/[0.05] p-1 text-[12px] font-medium">
              <button
                type="button"
                onClick={() => setMode("paste")}
                className={`rounded-full py-1.5 transition-all cursor-pointer ${
                  mode === "paste"
                    ? "bg-white text-[#1d1d1f] shadow-[0_1px_3px_rgba(0,0,0,0.09)]"
                    : "text-[#6e6e73] hover:text-[#1d1d1f]"
                }`}
              >
                Audit Pasted Summary
              </button>
              <button
                type="button"
                onClick={() => setMode("self_audit")}
                className={`rounded-full py-1.5 transition-all cursor-pointer ${
                  mode === "self_audit"
                    ? "bg-white text-[#1d1d1f] shadow-[0_1px_3px_rgba(0,0,0,0.09)]"
                    : "text-[#6e6e73] hover:text-[#1d1d1f]"
                }`}
              >
                Auto-Summarize &amp; Audit
              </button>
            </div>
          </div>

          {/* Summary Textarea (Optional — blank automatically runs Auto-Summarize & Audit) */}
          {mode === "paste" ? (
            <div className="flex-1 flex flex-col">
              <div className="flex items-center justify-between mb-1.5">
                <label
                  htmlFor="summary-textarea"
                  className="text-[12px] font-semibold tracking-[-0.01em] text-[#1d1d1f]"
                >
                  Summary Text
                </label>
                <span className="text-[11px] text-[#86868b]">Optional</span>
              </div>
              <textarea
                id="summary-textarea"
                rows={7}
                value={summaryText}
                onChange={(e) => setSummaryText(e.target.value)}
                placeholder="Optional — paste an AI summary to verify, or leave blank to auto-summarize and audit the document…"
                className="w-full flex-1 rounded-[18px] border border-black/[0.09] bg-[#f5f5f7]/55 px-4 py-3 text-[13.5px] leading-relaxed text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/15 focus:outline-none transition-all resize-y"
              />
            </div>
          ) : (
            <p className="rounded-[18px] bg-[#f5f5f7] border border-black/[0.04] px-4 py-3.5 text-[12.5px] leading-relaxed text-[#424245]">
              ClaimAudit will generate a concise summary from your document first, then verify each
              claim and scan for omitted clauses.
            </p>
          )}

          {/* BYOK section: hidden by default while free quota remains; reveals automatically at 0/3 (429), when a key is active, or via ?byok=1 */}
          {showByokSection && (
          <div className="rounded-xl border border-slate-200 bg-slate-50/60 overflow-hidden">
            <button
              type="button"
              onClick={() => setByokOpen((v) => !v)}
              className="flex w-full items-center justify-between px-3.5 py-2.5 text-xs font-medium text-slate-700 hover:bg-slate-100/70 cursor-pointer"
            >
              <span className="inline-flex items-center gap-1.5">
                <KeyRound className="h-3.5 w-3.5 text-slate-400" />
                <span>Use your own API key (live LLM)</span>
                {apiKey.trim() && (
                  <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-800">
                    Active
                  </span>
                )}
              </span>
              {byokOpen ? (
                <ChevronUp className="h-3.5 w-3.5 text-slate-400" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5 text-slate-400" />
              )}
            </button>

            {byokOpen && (
              <div className="border-t border-slate-200 bg-white px-3.5 py-3 space-y-3">
                <div className="flex flex-wrap gap-1">
                  {PROVIDER_PRESETS.map((preset) => (
                    <button
                      key={preset.label}
                      type="button"
                      onClick={() => {
                        setBaseUrl(preset.baseUrl);
                        setModelName(preset.model);
                      }}
                      className={`rounded-md border px-2 py-1 text-[11px] font-medium cursor-pointer ${
                        baseUrl === preset.baseUrl
                          ? "border-slate-900 bg-slate-900 text-white"
                          : "border-slate-200 text-slate-600 hover:border-slate-300"
                      }`}
                    >
                      {preset.label}
                    </button>
                  ))}
                </div>

                <div className="space-y-2">
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder="API Key (sent in header only, never stored)"
                    autoComplete="off"
                    className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
                  />
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                    <input
                      type="text"
                      value={modelName}
                      onChange={(e) => setModelName(e.target.value)}
                      placeholder="Model (e.g. gpt-4o-mini)"
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 font-mono text-[11px] text-slate-800 focus:border-slate-900 focus:outline-none"
                    />
                    <input
                      type="url"
                      value={baseUrl}
                      onChange={(e) => setBaseUrl(e.target.value)}
                      placeholder="Base URL (https://...)"
                      className="w-full rounded-lg border border-slate-200 px-3 py-1.5 font-mono text-[11px] text-slate-800 focus:border-slate-900 focus:outline-none"
                    />
                  </div>
                </div>
                <div className="flex items-center justify-between gap-2 pt-0.5">
                  <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer select-none">
                    <input
                      type="checkbox"
                      checked={rememberKey}
                      onChange={(e) => {
                        const checked = e.target.checked;
                        setRememberKey(checked);
                        if (!checked) {
                          try {
                            window.localStorage.removeItem(BYOK_STORAGE_KEY);
                          } catch {
                            // ignore
                          }
                        }
                      }}
                      className="h-3.5 w-3.5 rounded border-slate-300 accent-slate-900"
                    />
                    <span>Remember key on this device</span>
                  </label>
                  {apiKey.trim() && (
                    <button
                      type="button"
                      onClick={() => {
                        setApiKey("");
                        setRememberKey(false);
                        if (!quotaExhausted && !byokParamUnlocked) {
                          setByokOpen(false);
                        }
                        try {
                          window.localStorage.removeItem(BYOK_STORAGE_KEY);
                        } catch {
                          // ignore
                        }
                      }}
                      className="text-[11px] text-slate-400 hover:text-slate-700 underline cursor-pointer"
                    >
                      Clear
                    </button>
                  )}
                </div>
                <p className="text-[11px] text-slate-400">
                  Leave blank to use the server default. Keys are sent via header only and never stored on the server.
                </p>
              </div>
            )}
          </div>
          )}

          {quota?.enabled && !apiKey.trim() && (
            isPassUnlocked ? (
              <div className="flex items-center justify-between gap-2 rounded-2xl border border-[#34c759]/25 bg-[#34c759]/[0.07] px-3.5 py-2.5 text-[11.5px] text-[#15803d]">
                <span className="inline-flex items-center gap-1.5 font-medium">
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                  <span>Unlimited access pass active</span>
                </span>
                {onClearAccessCode && (
                  <button
                    type="button"
                    onClick={() => void onClearAccessCode()}
                    className="text-[11px] text-[#15803d]/80 hover:text-[#15803d] underline underline-offset-2 cursor-pointer"
                  >
                    Remove
                  </button>
                )}
              </div>
            ) : (
            <div
              className={`rounded-2xl border px-3.5 py-3 text-[11.5px] space-y-2.5 ${
                quota.remaining_today === 0
                  ? "border-[#ff9500]/30 bg-[#ff9500]/[0.08] text-[#92400e]"
                  : "border-black/[0.06] bg-[#f5f5f7] text-[#6e6e73]"
              }`}
            >
              {quota.remaining_today === 0 ? (
                <>
                  <p className="leading-relaxed">
                    {quota.global_exhausted
                      ? "Today's shared free AI quota is full. Add your own API key above for unlimited audits"
                      : `All ${quota.per_visitor_limit} free live AI audits used today. Add your own API key above for unlimited audits`}
                    . No API key? Email{" "}
                    <a
                      href="mailto:charlesdataaws@gmail.com?subject=ClaimAudit%20Access%20Code%20Request"
                      className="font-semibold underline underline-offset-2 hover:text-[#1d1d1f]"
                    >
                      charlesdataaws@gmail.com
                    </a>{" "}
                    for a personal access code.
                  </p>

                  {quota.access_code_configured && onUnlockAccessCode && (
                    <div className="space-y-1.5 pt-0.5">
                      <div className="flex items-center gap-1.5">
                        <input
                          type="password"
                          value={accessCodeInput}
                          onChange={(e) => {
                            setAccessCodeInput(e.target.value);
                            if (accessCodeMsg) setAccessCodeMsg(null);
                          }}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") {
                              e.preventDefault();
                              void handleUnlockCode();
                            }
                          }}
                          placeholder="Have an access code?"
                          autoComplete="off"
                          className="min-w-0 flex-1 rounded-full border border-black/12 bg-white px-3 py-1.5 text-[11.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:outline-none"
                        />
                        <button
                          type="button"
                          disabled={unlockingCode || !accessCodeInput.trim()}
                          onClick={() => void handleUnlockCode()}
                          className="rounded-full bg-[#1d1d1f] px-3.5 py-1.5 text-[11.5px] font-medium text-white hover:bg-[#2c2c2e] disabled:opacity-45 cursor-pointer shrink-0"
                        >
                          {unlockingCode ? "Checking…" : "Unlock"}
                        </button>
                      </div>
                      {accessCodeMsg && (
                        <p className="text-[11px] font-medium text-[#b91c1c] px-1">
                          {accessCodeMsg}
                        </p>
                      )}
                    </div>
                  )}

                  {quota.upgrade_url && (
                    <div className="pt-0.5">
                      <a
                        href={quota.upgrade_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1.5 rounded-full bg-[#0071e3] px-3.5 py-1.5 text-[11.5px] font-medium text-white hover:bg-[#0077ed] transition-colors"
                      >
                        <span>Get access pass</span>
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    </div>
                  )}
                </>
              ) : (
                <span>
                  Free live AI audits today:{" "}
                  <strong className="font-semibold text-[#1d1d1f] tabular-nums">
                    {quota.remaining_today} / {quota.per_visitor_limit}
                  </strong>{" "}
                  remaining (built-in demos are always free).
                </span>
              )}
            </div>
            )
          )}

          {displayedError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-800"
            >
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{displayedError}</span>
            </div>
          )}

          <div className="flex items-center justify-end gap-2 border-t border-black/[0.06] pt-4 mt-auto">
            <button
              type="button"
              disabled={isLoading}
              onClick={onClose}
              className="rounded-full px-4 py-2 text-[12.5px] font-medium text-[#6e6e73] hover:bg-black/[0.05] hover:text-[#1d1d1f] transition-colors cursor-pointer"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isLoading || isCompressing}
              className="inline-flex items-center gap-2 rounded-full bg-[#1d1d1f] px-6 py-2 text-[12.5px] font-medium text-white shadow-[0_1px_2px_rgba(0,0,0,0.16)] hover:bg-[#2c2c2e] active:scale-[0.975] transition-all cursor-pointer disabled:opacity-45"
            >
              {(isLoading || isCompressing) && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              <span>
                {isCompressing ? "Optimizing…" : isLoading ? "Auditing…" : "Run Audit"}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
