import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  Camera,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  FileDiff,
  FileUp,
  Globe,
  KeyRound,
  Loader2,
  Plus,
  Sparkles,
  X,
} from "lucide-react";
import type {
  AuditLens,
  ByokConfig,
  HealthQuota,
  RunAuditParams,
  RunCompareParams,
  SamplePackMetadata,
} from "../types";
import {
  compressPhotoFile,
  isDocxFile,
  isImageFile,
  isPdfFile,
} from "../utils/imageCompress";

const MAX_PHOTO_PAGES = 12;

export type UploadSourceMode = "upload" | "url" | "compare" | "sample";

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

const LENS_OPTIONS: { value: AuditLens; label: string; hint: string }[] = [
  { value: "general", label: "General", hint: "Balanced claim & risk verification" },
  { value: "legal", label: "Legal & Lease", hint: "Deposits, fee hikes, buyouts, arbitration" },
  { value: "financial", label: "Financial", hint: "GAAP vs Non-GAAP, debt, margins, FX" },
  { value: "research", label: "Research", hint: "Sample size, p-values, PPV, limitations" },
];

interface UploadPanelProps {
  isOpen: boolean;
  initialSourceMode?: UploadSourceMode;
  onClose: () => void;
  onSubmit: (params: RunAuditParams) => Promise<void>;
  onCompare?: (params: RunCompareParams) => Promise<void>;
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
  initialSourceMode = "upload",
  onClose,
  onSubmit,
  onCompare,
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
  const [sourceMode, setSourceMode] = useState<UploadSourceMode>(initialSourceMode);
  const [lens, setLens] = useState<AuditLens>("general");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedPhotos, setSelectedPhotos] = useState<SelectedPhotoItem[]>([]);
  const [sourceUrl, setSourceUrl] = useState<string>("");
  const [compareFileV1, setCompareFileV1] = useState<File | null>(null);
  const [compareFileV2, setCompareFileV2] = useState<File | null>(null);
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
  const compareV1Ref = useRef<HTMLInputElement | null>(null);
  const compareV2Ref = useRef<HTMLInputElement | null>(null);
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
      setSourceMode(initialSourceMode);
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
  }, [isOpen, initialSourceMode, samples, selectedSampleId, autoExpandByok, quota, apiKey]);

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

  const buildCurrentByok = (): ByokConfig | null => {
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
    return nextByok;
  };

  const handleIncomingFiles = async (fileList: FileList | File[] | null, appendPhotos = false) => {
    setLocalError(null);
    if (!fileList || fileList.length === 0) return;

    const incoming = Array.from(fileList);
    const docs = incoming.filter((f) => isPdfFile(f) || isDocxFile(f));
    const images = incoming.filter(isImageFile);

    if (docs.length === 0 && images.length === 0) {
      setLocalError("Only PDF (.pdf), Word (.docx), and photo images (.jpg, .png, .webp) are supported.");
      return;
    }
    if (docs.length > 0 && images.length > 0) {
      setLocalError("Please choose either a PDF/Word file or photo images, not both together.");
      return;
    }

    if (docs.length > 0) {
      if (docs.length > 1) {
        setLocalError("Please choose one PDF or Word file at a time (or multiple photos).");
        return;
      }
      const doc = docs[0];
      if (doc.size > maxFileMb * 1024 * 1024) {
        setLocalError(`File exceeds the ${maxFileMb} MB size limit.`);
        return;
      }
      clearPhotos();
      setSelectedFile(doc);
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

  const handleCompareFilePick = async (side: "v1" | "v2", file: File | null) => {
    setLocalError(null);
    if (!file) return;
    if (!isPdfFile(file) && !isDocxFile(file) && !isImageFile(file)) {
      setLocalError("Only PDF (.pdf), Word (.docx), and photo images are supported.");
      return;
    }
    if (file.size > maxFileMb * 1024 * 1024) {
      setLocalError(`File exceeds the ${maxFileMb} MB size limit.`);
      return;
    }
    const finalFile = isImageFile(file) ? await compressPhotoFile(file) : file;
    if (side === "v1") {
      setCompareFileV1(finalFile);
    } else {
      setCompareFileV2(finalFile);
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

    const nextByok = buildCurrentByok();

    if (sourceMode === "compare") {
      if (!onCompare) return;
      if (!compareFileV1 || !compareFileV2) {
        setLocalError("Please choose both Original (v1) and Revised (v2) documents, or try the renewal demo.");
        return;
      }
      await onCompare({
        fileV1: compareFileV1,
        fileV2: compareFileV2,
        sampleCompare: false,
        byok: nextByok,
      });
      return;
    }

    if (sourceMode === "upload" && !selectedFile && selectedPhotos.length === 0) {
      setLocalError("Please choose a PDF/Word file or take a photo of your document.");
      return;
    }
    if (sourceMode === "url") {
      const trimmedUrl = sourceUrl.trim();
      if (!trimmedUrl || !/^https?:\/\//i.test(trimmedUrl)) {
        setLocalError("Enter a valid public webpage or PDF link starting with https://.");
        return;
      }
    }
    if (sourceMode === "sample" && !selectedSampleId) {
      setLocalError("Please choose a sample PDF.");
      return;
    }

    const trimmedSummary = summaryText.trim();
    const shouldAutoSummarize =
      mode === "self_audit" ||
      ((sourceMode === "upload" || sourceMode === "url") && !trimmedSummary);

    await onSubmit({
      file: sourceMode === "upload" && selectedPhotos.length === 0 ? selectedFile : null,
      files:
        sourceMode === "upload" && selectedPhotos.length > 0
          ? selectedPhotos.map((p) => p.file)
          : null,
      sourceUrl: sourceMode === "url" ? sourceUrl.trim() : null,
      sampleId: sourceMode === "sample" ? selectedSampleId : null,
      summaryText: !shouldAutoSummarize && trimmedSummary ? trimmedSummary : undefined,
      autoGenerateSummary: shouldAutoSummarize,
      lens,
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
  const activeLensHint = LENS_OPTIONS.find((item) => item.value === lens)?.hint ?? "";

  const drawerTitle =
    sourceMode === "compare"
      ? "Compare Versions"
      : sourceMode === "url"
        ? "Audit Web Page"
        : "Audit Document";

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

      <div className="relative z-10 flex h-full w-full max-w-[500px] flex-col bg-white sm:rounded-[26px] apple-sheet-shadow overflow-hidden animate-apple-slide-in pwa-safe-top pwa-safe-bottom">
        <div className="flex items-center justify-between border-b border-black/[0.06] px-6 py-4">
          <h2
            id="upload-panel-title"
            className="text-[16px] font-semibold tracking-[-0.02em] text-[#1d1d1f]"
          >
            {drawerTitle}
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
          {/* Source Mode Switcher */}
          <div className="space-y-3">
            <div className="grid grid-cols-4 rounded-full bg-black/[0.05] p-1 text-[11.5px] font-medium">
              {(
                [
                  { id: "upload", label: "File" },
                  { id: "url", label: "URL" },
                  { id: "compare", label: "Compare" },
                  { id: "sample", label: "Sample" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => {
                    setLocalError(null);
                    setSourceMode(tab.id);
                    if (tab.id === "sample") {
                      const match =
                        samples.find((s) => s.sample_id === selectedSampleId) ?? samples[0];
                      if (match && !summaryText.trim()) setSummaryText(match.summary_text);
                    }
                  }}
                  className={`rounded-full py-1.5 transition-all cursor-pointer ${
                    sourceMode === tab.id
                      ? "bg-white text-[#1d1d1f] shadow-[0_1px_2px_rgba(0,0,0,0.09)]"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            {sourceMode === "upload" && (
              <div className="space-y-2.5">
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".pdf,application/pdf,.docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document,.jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp"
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
                  <div className="rounded-[18px] border border-[#34c759]/35 bg-[#34c759]/[0.05] p-3.5 space-y-2.5">
                    <div className="flex items-center justify-between text-xs">
                      <span className="font-medium text-[#1d1d1f]">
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
                        className="text-[#6e6e73] hover:text-[#1d1d1f] underline cursor-pointer"
                      >
                        Clear all
                      </button>
                    </div>

                    <div className="grid grid-cols-4 gap-2">
                      {selectedPhotos.map((item, idx) => (
                        <div
                          key={item.id}
                          className="relative aspect-[3/4] overflow-hidden rounded-lg border border-black/10 bg-white"
                        >
                          <img
                            src={item.previewUrl}
                            alt={`Captured page ${idx + 1}`}
                            className="h-full w-full object-cover"
                          />
                          <span className="absolute bottom-1 left-1 rounded bg-[#1d1d1f]/75 px-1.5 py-0.5 text-[10px] font-medium text-white">
                            P{idx + 1}
                          </span>
                          <button
                            type="button"
                            onClick={() => removePhoto(item.id)}
                            className="absolute top-1 right-1 flex h-5 w-5 items-center justify-center rounded-full bg-[#1d1d1f]/75 text-white hover:bg-[#ff3b30] cursor-pointer"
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
                          className="flex aspect-[3/4] flex-col items-center justify-center gap-1 rounded-lg border border-dashed border-black/20 bg-white text-[10px] font-medium text-[#6e6e73] hover:border-black/40 hover:text-[#1d1d1f] cursor-pointer"
                        >
                          <Plus className="h-4 w-4" />
                          <span>Add page</span>
                        </button>
                      )}
                    </div>

                    <div className="flex items-center justify-between pt-0.5 text-[11px] text-[#6e6e73]">
                      <span>EN &amp; 中文 OCR ready · Auto-compressed</span>
                      <button
                        type="button"
                        disabled={isCompressing}
                        onClick={() => fileInputRef.current?.click()}
                        className="font-medium text-[#1d1d1f] hover:underline cursor-pointer"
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
                        <Loader2 className="h-6 w-6 animate-spin text-[#6e6e73] mb-1.5" />
                        <p className="text-xs font-medium text-[#1d1d1f]">Optimizing photo…</p>
                      </>
                    ) : selectedFile ? (
                      <>
                        <CheckCircle2 className="h-6 w-6 text-[#15803d] mb-1.5" />
                        <p className="text-[13.5px] font-medium text-[#1d1d1f] break-all px-2">
                          {selectedFile.name}
                        </p>
                        <p className="text-[11.5px] text-[#6e6e73] mt-0.5">
                          {(selectedFile.size / (1024 * 1024)).toFixed(2)} MB · Click to change
                        </p>
                      </>
                    ) : (
                      <>
                        <FileUp className="h-6 w-6 text-[#86868b] mb-1.5" />
                        <p className="text-[13.5px] text-[#1d1d1f]">
                          Drop PDF, Word, or photos, or{" "}
                          <span className="font-medium text-[#0071e3] underline underline-offset-2">
                            browse
                          </span>
                        </p>
                        <p className="text-[11.5px] text-[#86868b] mt-1">
                          .pdf, .docx, .jpg, .png, .webp · Max {maxFileMb} MB · Up to {maxPages} pages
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
            )}

            {sourceMode === "url" && (
              <div className="space-y-2">
                <div className="relative">
                  <Globe className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-[#86868b]" />
                  <input
                    type="url"
                    value={sourceUrl}
                    onChange={(e) => setSourceUrl(e.target.value)}
                    placeholder="https://example.com/terms-of-service"
                    className="w-full rounded-[16px] border border-black/[0.1] bg-[#f5f5f7]/60 pl-10 pr-4 py-3 text-[13.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/15 focus:outline-none transition-all"
                  />
                </div>
                <p className="text-[11.5px] text-[#86868b] px-1">
                  Converts public Terms of Service, Privacy Policies, articles, or direct .pdf links
                  into a highlightable PDF.
                </p>
              </div>
            )}

            {sourceMode === "compare" && (
              <div className="space-y-3">
                <input
                  ref={compareV1Ref}
                  type="file"
                  accept=".pdf,.docx,.jpg,.jpeg,.png,.webp"
                  className="hidden"
                  onChange={(e) => {
                    void handleCompareFilePick("v1", e.target.files?.[0] ?? null);
                    e.target.value = "";
                  }}
                />
                <input
                  ref={compareV2Ref}
                  type="file"
                  accept=".pdf,.docx,.jpg,.jpeg,.png,.webp"
                  className="hidden"
                  onChange={(e) => {
                    void handleCompareFilePick("v2", e.target.files?.[0] ?? null);
                    e.target.value = "";
                  }}
                />

                <div className="grid grid-cols-1 gap-2.5">
                  <button
                    type="button"
                    onClick={() => compareV1Ref.current?.click()}
                    className={`flex items-center justify-between gap-3 rounded-[16px] border border-dashed px-4 py-3.5 text-left transition-all cursor-pointer ${
                      compareFileV1
                        ? "border-[#ff3b30]/40 bg-[#ff3b30]/[0.04]"
                        : "border-black/14 bg-[#f5f5f7]/75 hover:border-black/25"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="text-[11px] font-semibold uppercase tracking-[0.04em] text-[#b91c1c]">
                        Original · v1
                      </div>
                      <div className="text-[13px] font-medium text-[#1d1d1f] truncate mt-0.5">
                        {compareFileV1 ? compareFileV1.name : "Choose PDF, .docx, or photo…"}
                      </div>
                    </div>
                    <FileUp className="h-4 w-4 text-[#86868b] shrink-0" />
                  </button>

                  <button
                    type="button"
                    onClick={() => compareV2Ref.current?.click()}
                    className={`flex items-center justify-between gap-3 rounded-[16px] border border-dashed px-4 py-3.5 text-left transition-all cursor-pointer ${
                      compareFileV2
                        ? "border-[#34c759]/50 bg-[#34c759]/[0.05]"
                        : "border-black/14 bg-[#f5f5f7]/75 hover:border-black/25"
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="text-[11px] font-semibold uppercase tracking-[0.04em] text-[#15803d]">
                        Revised · v2
                      </div>
                      <div className="text-[13px] font-medium text-[#1d1d1f] truncate mt-0.5">
                        {compareFileV2 ? compareFileV2.name : "Choose PDF, .docx, or photo…"}
                      </div>
                    </div>
                    <FileUp className="h-4 w-4 text-[#86868b] shrink-0" />
                  </button>
                </div>

                {onCompare && (
                  <button
                    type="button"
                    disabled={isLoading}
                    onClick={() =>
                      void onCompare({ sampleCompare: true, byok: buildCurrentByok() })
                    }
                    className="flex w-full items-center justify-center gap-2 rounded-full bg-[#0071e3]/[0.09] px-4 py-2.5 text-[12.5px] font-medium text-[#0071e3] hover:bg-[#0071e3]/[0.15] active:scale-[0.985] transition-all cursor-pointer disabled:opacity-50"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    <span>Try Lease 2026 → 2027 Renewal demo</span>
                  </button>
                )}

                <p className="rounded-[16px] bg-[#f5f5f7] border border-black/[0.04] px-4 py-3 text-[12px] leading-relaxed text-[#6e6e73]">
                  Spot fee hikes, shortened grace periods, removed protections, and newly added
                  clauses—with verified page highlights on both versions.
                </p>
              </div>
            )}

            {sourceMode === "sample" && (
              <select
                value={selectedSampleId}
                onChange={(e) => handleSampleChange(e.target.value)}
                className="w-full rounded-[14px] border border-black/12 bg-[#f5f5f7]/60 px-3.5 py-2.5 text-[13.5px] text-[#1d1d1f] focus:bg-white focus:border-[#0071e3] focus:outline-none"
              >
                {samples.map((s) => (
                  <option key={s.sample_id} value={s.sample_id}>
                    {s.title} ({s.page_count}p)
                  </option>
                ))}
              </select>
            )}
          </div>

          {/* Audit Lens & Summary Options (hidden in Compare mode) */}
          {sourceMode !== "compare" && (
            <>
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <label className="text-[12px] font-semibold tracking-[-0.01em] text-[#1d1d1f]">
                    Audit Lens
                  </label>
                  <span className="text-[11px] text-[#86868b] truncate">{activeLensHint}</span>
                </div>
                <div className="flex flex-wrap gap-1.5" role="group" aria-label="Audit lens">
                  {LENS_OPTIONS.map((opt) => {
                    const active = lens === opt.value;
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setLens(opt.value)}
                        className={`rounded-full px-3 py-1.5 text-[11.5px] font-medium transition-all cursor-pointer active:scale-[0.97] ${
                          active
                            ? "bg-[#1d1d1f] text-white shadow-[0_1px_2px_rgba(0,0,0,0.14)]"
                            : "bg-[#f5f5f7] text-[#424245] hover:bg-black/[0.075] hover:text-[#1d1d1f]"
                        }`}
                      >
                        {opt.label}
                      </button>
                    );
                  })}
                </div>
              </div>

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
                    rows={5}
                    value={summaryText}
                    onChange={(e) => setSummaryText(e.target.value)}
                    placeholder="Optional — paste an AI summary to verify, or leave blank to auto-summarize and audit the document…"
                    className="w-full flex-1 rounded-[18px] border border-black/[0.09] bg-[#f5f5f7]/55 px-4 py-3 text-[13.5px] leading-relaxed text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/15 focus:outline-none transition-all resize-y"
                  />
                </div>
              ) : (
                <p className="rounded-[18px] bg-[#f5f5f7] border border-black/[0.04] px-4 py-3.5 text-[12.5px] leading-relaxed text-[#424245]">
                  ClaimAudit will generate a concise summary from your document first, then verify
                  each claim and scan for omitted clauses.
                </p>
              )}
            </>
          )}

          {/* BYOK section: hidden while free quota remains; reveals at 0/N (429), when a key is active, or via ?byok=1 */}
          {showByokSection && (
            <div className="rounded-2xl border border-black/[0.08] bg-[#f5f5f7]/70 overflow-hidden">
              <button
                type="button"
                onClick={() => setByokOpen((v) => !v)}
                className="flex w-full items-center justify-between px-3.5 py-2.5 text-xs font-medium text-[#1d1d1f] hover:bg-black/[0.03] cursor-pointer"
              >
                <span className="inline-flex items-center gap-1.5">
                  <KeyRound className="h-3.5 w-3.5 text-[#6e6e73]" />
                  <span>Use your own API key (live LLM)</span>
                  {apiKey.trim() && (
                    <span className="rounded-full bg-[#34c759]/15 px-2 py-0.5 text-[10px] font-semibold text-[#15803d]">
                      Active
                    </span>
                  )}
                </span>
                {byokOpen ? (
                  <ChevronUp className="h-3.5 w-3.5 text-[#86868b]" />
                ) : (
                  <ChevronDown className="h-3.5 w-3.5 text-[#86868b]" />
                )}
              </button>

              {byokOpen && (
                <div className="border-t border-black/[0.06] bg-white px-3.5 py-3 space-y-3">
                  <div className="flex flex-wrap gap-1">
                    {PROVIDER_PRESETS.map((preset) => (
                      <button
                        key={preset.label}
                        type="button"
                        onClick={() => {
                          setBaseUrl(preset.baseUrl);
                          setModelName(preset.model);
                        }}
                        className={`rounded-full border px-2.5 py-1 text-[11px] font-medium cursor-pointer ${
                          baseUrl === preset.baseUrl
                            ? "border-[#1d1d1f] bg-[#1d1d1f] text-white"
                            : "border-black/10 text-[#424245] hover:border-black/25"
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
                      className="w-full rounded-xl border border-black/12 px-3 py-2 text-xs text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:outline-none"
                    />
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="text"
                        value={modelName}
                        onChange={(e) => setModelName(e.target.value)}
                        placeholder="Model (e.g. gpt-4o-mini)"
                        className="w-full rounded-xl border border-black/12 px-3 py-1.5 font-mono text-[11px] text-[#1d1d1f] focus:border-[#0071e3] focus:outline-none"
                      />
                      <input
                        type="url"
                        value={baseUrl}
                        onChange={(e) => setBaseUrl(e.target.value)}
                        placeholder="Base URL (https://...)"
                        className="w-full rounded-xl border border-black/12 px-3 py-1.5 font-mono text-[11px] text-[#1d1d1f] focus:border-[#0071e3] focus:outline-none"
                      />
                    </div>
                  </div>
                  <div className="flex items-center justify-between gap-2 pt-0.5">
                    <label className="inline-flex items-center gap-1.5 text-[11px] text-[#424245] cursor-pointer select-none">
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
                        className="h-3.5 w-3.5 rounded border-black/25 accent-[#1d1d1f]"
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
                        className="text-[11px] text-[#86868b] hover:text-[#1d1d1f] underline cursor-pointer"
                      >
                        Clear
                      </button>
                    )}
                  </div>
                  <p className="text-[11px] text-[#86868b]">
                    Leave blank to use the server default. Keys are sent via header only and never
                    stored on the server.
                  </p>
                </div>
              )}
            </div>
          )}

          {quota?.enabled &&
            !apiKey.trim() &&
            (isPassUnlocked ? (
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
            ))}

          {displayedError && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-2xl border border-[#ff3b30]/20 bg-[#ff3b30]/[0.07] px-3.5 py-2.5 text-xs text-[#b91c1c]"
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
              {isLoading || isCompressing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : sourceMode === "compare" ? (
                <FileDiff className="h-3.5 w-3.5" />
              ) : null}
              <span>
                {isCompressing
                  ? "Optimizing…"
                  : isLoading
                    ? sourceMode === "compare"
                      ? "Comparing…"
                      : "Auditing…"
                    : sourceMode === "compare"
                      ? "Compare Versions"
                      : "Run Audit"}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
