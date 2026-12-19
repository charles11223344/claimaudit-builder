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
  Swords,
  X,
} from "lucide-react";
import { useI18n } from "../i18n";
import type {
  AuditLens,
  ByokConfig,
  HealthQuota,
  RunAuditParams,
  RunBattleParams,
  RunCompareParams,
  SamplePackMetadata,
} from "../types";
import {
  compressPhotoFile,
  isDocxFile,
  isImageFile,
  isPdfFile,
} from "../utils/imageCompress";
import {
  detectDocumentUrlSource,
  isValidDocumentUrlInput,
} from "../utils/urlSource";

const MAX_PHOTO_PAGES = 12;

export type UploadSourceMode = "upload" | "text" | "url" | "compare" | "battle" | "sample";

interface SelectedPhotoItem {
  id: string;
  file: File;
  previewUrl: string;
}

export const BYOK_STORAGE_KEY = "claimaudit_byok_v1";

export function loadSavedByok(): ByokConfig | null {
  try {
    let raw = window.sessionStorage.getItem(BYOK_STORAGE_KEY);
    if (!raw) {
      // Clear any legacy persistent localStorage entry so API keys are tab-scoped only
      const legacy = window.localStorage.getItem(BYOK_STORAGE_KEY);
      if (legacy) {
        window.sessionStorage.setItem(BYOK_STORAGE_KEY, legacy);
        window.localStorage.removeItem(BYOK_STORAGE_KEY);
        raw = legacy;
      }
    }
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

const LENS_OPTIONS: {
  value: AuditLens;
  label: string;
  labelZh: string;
  hint: string;
  hintZh: string;
}[] = [
  {
    value: "general",
    label: "General",
    labelZh: "通用",
    hint: "Balanced claim & risk verification",
    hintZh: "均衡核查事实与潜在漏项",
  },
  {
    value: "legal",
    label: "Legal & Lease",
    labelZh: "合同 / 租约",
    hint: "Deposits, fee hikes, buyouts, arbitration",
    hintZh: "重点查押金、涨租、违约金、仲裁条款",
  },
  {
    value: "financial",
    label: "Financial",
    labelZh: "财报 / 金融",
    hint: "GAAP vs Non-GAAP, debt, margins, FX",
    hintZh: "重点查非 GAAP 口径、负债、毛利率",
  },
  {
    value: "research",
    label: "Research",
    labelZh: "学术 / 论文",
    hint: "Sample size, p-values, PPV, limitations",
    hintZh: "重点查样本量、p 值、研究局限性",
  },
];

interface UploadPanelProps {
  isOpen: boolean;
  initialSourceMode?: UploadSourceMode;
  onClose: () => void;
  onSubmit: (params: RunAuditParams) => Promise<void>;
  onCompare?: (params: RunCompareParams) => Promise<void>;
  onBattle?: (params: RunBattleParams) => Promise<void>;
  urlFetchEnabled?: boolean;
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
  onBattle,
  urlFetchEnabled = true,
  samples,
  initialByok = null,
  quota = null,
  autoExpandByok = false,
  onUnlockAccessCode,
  onClearAccessCode,
  isLoading,
  maxFileMb = 30,
  maxPages = 30,
  errorMessage = null,
}: UploadPanelProps) {
  const { t } = useI18n();
  const [mode, setMode] = useState<"paste" | "self_audit">("paste");
  const [sourceMode, setSourceMode] = useState<UploadSourceMode>(initialSourceMode);
  const [lens, setLens] = useState<AuditLens>("general");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [pageRange, setPageRange] = useState<string>("");
  const [selectedPhotos, setSelectedPhotos] = useState<SelectedPhotoItem[]>([]);
  const [sourceText, setSourceText] = useState<string>("");
  const [sourceTitle, setSourceTitle] = useState<string>("");
  const [sourceUrl, setSourceUrl] = useState<string>("");
  const [compareFileV1, setCompareFileV1] = useState<File | null>(null);
  const [compareFileV2, setCompareFileV2] = useState<File | null>(null);
  const [v1PageRange, setV1PageRange] = useState<string>("");
  const [v2PageRange, setV2PageRange] = useState<string>("");
  const [battleFile, setBattleFile] = useState<File | null>(null);
  const [battleLabelA, setBattleLabelA] = useState<string>("Model A (e.g. GPT)");
  const [battleSummaryA, setBattleSummaryA] = useState<string>("");
  const [battleLabelB, setBattleLabelB] = useState<string>("Model B (e.g. Claude)");
  const [battleSummaryB, setBattleSummaryB] = useState<string>("");
  const battleFileRef = useRef<HTMLInputElement | null>(null);
  const pageRangeInputRef = useRef<HTMLInputElement | null>(null);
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
      window.localStorage.removeItem(BYOK_STORAGE_KEY);
      if (rememberKey && nextByok) {
        window.sessionStorage.setItem(BYOK_STORAGE_KEY, JSON.stringify(nextByok));
      } else {
        window.sessionStorage.removeItem(BYOK_STORAGE_KEY);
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
      setPageRange("");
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
      setV1PageRange("");
    } else {
      setCompareFileV2(finalFile);
      setV2PageRange("");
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
        v1PageRange: isPdfFile(compareFileV1) && v1PageRange.trim() ? v1PageRange.trim() : null,
        v2PageRange: isPdfFile(compareFileV2) && v2PageRange.trim() ? v2PageRange.trim() : null,
        sampleCompare: false,
        byok: nextByok,
      });
      return;
    }

    if (sourceMode === "battle") {
      if (!onBattle) return;
      if (battleSummaryA.trim().length < 10 || battleSummaryB.trim().length < 10) {
        setLocalError(
          t(
            "Paste both Summary A and Summary B (at least 10 characters each), or run the 1-click demo battle.",
            "请填写摘要 A 和摘要 B（各至少 10 个字符），或点击下方一键体验擂台示例。"
          )
        );
        return;
      }
      if (!battleFile && !selectedSampleId) {
        setLocalError(t("Choose a source PDF/DOCX or a sample document.", "请选择一份原文文件或内置示例。"));
        return;
      }
      await onBattle({
        file: battleFile,
        sampleId: battleFile ? null : selectedSampleId,
        pageRange: battleFile && isPdfFile(battleFile) && pageRange.trim() ? pageRange.trim() : null,
        lens,
        labelA: battleLabelA.trim() || "Model A",
        summaryA: battleSummaryA.trim(),
        labelB: battleLabelB.trim() || "Model B",
        summaryB: battleSummaryB.trim(),
        sampleBattle: false,
        byok: nextByok,
      });
      return;
    }

    if (sourceMode === "upload" && !selectedFile && selectedPhotos.length === 0) {
      setLocalError(
        t(
          "Please choose a PDF/Word file or take a photo of your document.",
          "请选择 PDF / Word 文件，或拍摄纸质文档照片。"
        )
      );
      return;
    }
    if (sourceMode === "text") {
      const trimmedSource = sourceText.trim();
      if (trimmedSource.length < 20) {
        setLocalError(
          t(
            "Please paste at least 20 characters of source text.",
            "请至少粘贴 20 个字符的原文内容。"
          )
        );
        return;
      }
    }
    if (sourceMode === "url") {
      const trimmedUrl = sourceUrl.trim();
      if (!isValidDocumentUrlInput(trimmedUrl)) {
        setLocalError(
          t(
            "Enter a public URL (arXiv, SEC EDGAR, PDF, or webpage) or shorthand like arXiv:1409.4842.",
            "请输入公开链接（arXiv、SEC 财报、PDF 或网页），或直接输入 arXiv:1409.4842。"
          )
        );
        return;
      }
    }
    if (sourceMode === "sample" && !selectedSampleId) {
      setLocalError(t("Please choose a sample PDF.", "请选择一个内置示例文档。"));
      return;
    }

    const trimmedSummary = summaryText.trim();
    const shouldAutoSummarize =
      mode === "self_audit" ||
      ((sourceMode === "upload" || sourceMode === "url" || sourceMode === "text") && !trimmedSummary);

    await onSubmit({
      file: sourceMode === "upload" && selectedPhotos.length === 0 ? selectedFile : null,
      files:
        sourceMode === "upload" && selectedPhotos.length > 0
          ? selectedPhotos.map((p) => p.file)
          : null,
      sourceUrl: sourceMode === "url" ? sourceUrl.trim() : null,
      sourceText: sourceMode === "text" ? sourceText.trim() : null,
      sourceTitle: sourceMode === "text" && sourceTitle.trim() ? sourceTitle.trim() : null,
      pageRange:
        sourceMode === "upload" && selectedFile && isPdfFile(selectedFile) && pageRange.trim()
          ? pageRange.trim()
          : sourceMode === "url" && pageRange.trim()
            ? pageRange.trim()
            : null,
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
  const pageCountMatch = displayedError?.match(/PDF has (\d+) pages/i);
  const detectedTotalPages = pageCountMatch ? Number(pageCountMatch[1]) : null;
  const pageRangePresets: string[] = [];
  if (detectedTotalPages && detectedTotalPages > maxPages) {
    pageRangePresets.push(`1-${maxPages}`);
    if (detectedTotalPages > maxPages * 2) {
      pageRangePresets.push(`${maxPages + 1}-${maxPages * 2}`);
    }
    const tailStart = Math.max(1, detectedTotalPages - maxPages + 1);
    const tailLabel = `${tailStart}-${detectedTotalPages}`;
    if (!pageRangePresets.includes(tailLabel)) {
      pageRangePresets.push(tailLabel);
    }
  }

  const activeLensObj = LENS_OPTIONS.find((item) => item.value === lens);
  const activeLensHint = activeLensObj ? t(activeLensObj.hint, activeLensObj.hintZh) : "";
  const detectedUrlSource = detectDocumentUrlSource(sourceUrl);

  const drawerTitle =
    sourceMode === "compare"
      ? t("Compare Versions", "对比两个版本")
      : sourceMode === "battle"
        ? t("AI Summary Battle", "AI 摘要幻觉擂台")
        : sourceMode === "url"
          ? t("Audit Public Link", "核对公开链接")
          : sourceMode === "text"
            ? t("Audit Pasted Text", "核对粘贴原文")
            : t("Audit Document", "核对文档");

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
            <div className="grid grid-cols-3 sm:grid-cols-6 gap-0.5 rounded-2xl sm:rounded-full bg-black/[0.05] p-1 text-[11px] font-medium">
              {(
                [
                  { id: "upload", label: t("File", "文件") },
                  { id: "text", label: t("Text", "纯文本") },
                  { id: "url", label: t("URL", "链接") },
                  { id: "compare", label: t("Compare", "对比") },
                  { id: "battle", label: t("Battle", "擂台") },
                  { id: "sample", label: t("Sample", "示例") },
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
                          {(selectedFile.size / (1024 * 1024)).toFixed(2)} MB ·{" "}
                          {t("Click to change", "点击更换")}
                        </p>
                      </>
                    ) : (
                      <>
                        <FileUp className="h-6 w-6 text-[#86868b] mb-1.5" />
                        <p className="text-[13.5px] text-[#1d1d1f]">
                          {t("Drop PDF, Word, or photos, or ", "拖入 PDF、Word 或照片，或")}
                          <span className="font-medium text-[#0071e3] underline underline-offset-2">
                            {t("browse", "点击选择")}
                          </span>
                        </p>
                        <p className="text-[11.5px] text-[#86868b] mt-1">
                          {t(
                            `.pdf, .docx, .jpg, .png, .webp · Max ${maxFileMb} MB · Up to ${maxPages} pages (range supported)`,
                            `.pdf / .docx / .jpg / .png / .webp · 最大 ${maxFileMb} MB · 单次最多 ${maxPages} 页（支持选页码）`
                          )}
                        </p>
                      </>
                    )}
                  </div>
                )}

                {selectedFile && isPdfFile(selectedFile) && selectedPhotos.length === 0 && (
                  <div
                    className={`rounded-[14px] border px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-[12px] ${
                      detectedTotalPages
                        ? "border-[#0071e3]/50 bg-[#0071e3]/[0.05]"
                        : "border-black/[0.07] bg-[#f5f5f7]/65"
                    }`}
                  >
                    <label
                      htmlFor="pdf-page-range"
                      className="text-[11.5px] font-medium text-[#424245] shrink-0"
                    >
                      {t("Pages (optional)", "页码范围（可选）")}
                    </label>
                    <input
                      ref={pageRangeInputRef}
                      id="pdf-page-range"
                      type="text"
                      value={pageRange}
                      onChange={(e) => setPageRange(e.target.value)}
                      placeholder={t(`e.g. 1-${maxPages} or 5-12, 18`, `如 1-${maxPages} 或 5-12, 18`)}
                      className="min-w-0 flex-1 rounded-lg border border-black/10 bg-white px-2.5 py-1 font-mono text-[11.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:outline-none"
                    />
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
                    <span>{t("Take photo of paper document", "拍照上传纸质文档")}</span>
                  </button>
                )}
              </div>
            )}

            {sourceMode === "text" && (
              <div className="space-y-2.5">
                <input
                  type="text"
                  value={sourceTitle}
                  onChange={(e) => setSourceTitle(e.target.value)}
                  maxLength={120}
                  placeholder={t("Document title (optional)", "文档标题（可选，默认取首行）")}
                  className="w-full rounded-[14px] border border-black/[0.1] bg-[#f5f5f7]/60 px-3.5 py-2 text-[13px] text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:outline-none transition-all"
                />
                <textarea
                  rows={6}
                  value={sourceText}
                  onChange={(e) => setSourceText(e.target.value)}
                  maxLength={200000}
                  placeholder={t(
                    "Paste the original email, contract clause, policy, or article text here…",
                    "把邮件正文、合同条款、隐私政策或文章原文直接粘贴到这里…"
                  )}
                  className="w-full rounded-[16px] border border-black/[0.1] bg-[#f5f5f7]/60 px-3.5 py-2.5 text-[13px] leading-relaxed text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/15 focus:outline-none transition-all resize-y"
                />
                <div className="flex items-center justify-between text-[11px] text-[#86868b] px-1">
                  <span>
                    {t(
                      "Rendered into a searchable PDF with highlights & annotations.",
                      "自动排版为可高亮、可导出批注的 PDF。"
                    )}
                  </span>
                  <span className="font-mono tabular-nums">
                    {sourceText.length.toLocaleString()} / 200,000
                  </span>
                </div>
              </div>
            )}

            {sourceMode === "url" && (
              <div className="space-y-2">
                {!urlFetchEnabled && (
                  <div className="rounded-2xl border border-[#34c759]/30 bg-[#34c759]/[0.08] px-3.5 py-2.5 text-[12px] text-[#14532d]">
                    {t(
                      "Local Privacy / Offline mode is active — outbound URL fetching is disabled so no network requests leave your machine.",
                      "当前处于 100% 本地断网隐私模式——已禁用外网链接抓取，数据绝不离开本机。"
                    )}
                  </div>
                )}
                <div className="relative">
                  <Globe className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-[#86868b]" />
                  <input
                    type="text"
                    inputMode="url"
                    value={sourceUrl}
                    onChange={(e) => {
                      const next = e.target.value;
                      setSourceUrl(next);
                      const detected = detectDocumentUrlSource(next);
                      if (detected?.suggestedLens && lens === "general") {
                        setLens(detected.suggestedLens);
                      }
                    }}
                    placeholder="https://arxiv.org/abs/1409.4842 · sec.gov/ix?doc=... · .pdf"
                    className="w-full rounded-[16px] border border-black/[0.1] bg-[#f5f5f7]/60 pl-10 pr-4 py-3 text-[13.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/15 focus:outline-none transition-all"
                  />
                </div>
                {detectedUrlSource && (
                  <div className="flex flex-wrap items-center gap-2 px-1">
                    <span
                      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${detectedUrlSource.badgeColor}`}
                    >
                      {t(detectedUrlSource.label, detectedUrlSource.labelZh)}
                    </span>
                    {detectedUrlSource.hint && (
                      <span className="text-[11.5px] text-[#6e6e73]">
                        {t(detectedUrlSource.hint, detectedUrlSource.hintZh ?? detectedUrlSource.hint)}
                      </span>
                    )}
                  </div>
                )}
                <p className="text-[11.5px] text-[#86868b] px-1">
                  {t(
                    "Directly paste arXiv papers (/abs or /pdf), SEC EDGAR filings (/ix?doc=...), OpenReview, GitHub PDFs, or any public .pdf / webpage.",
                    "支持直接粘贴 arXiv 论文（/abs 或 /pdf）、SEC 财报（/ix?doc=...）、OpenReview、GitHub PDF 或任意公开 .pdf / 网页链接。"
                  )}
                </p>
                <div className="rounded-[14px] border border-black/[0.07] bg-[#f5f5f7]/65 px-3.5 py-2 flex items-center gap-2 text-[12px]">
                  <label htmlFor="url-page-range" className="text-[11.5px] text-[#6e6e73] shrink-0">
                    {t("Pages (optional)", "页码（可选）")}
                  </label>
                  <input
                    id="url-page-range"
                    type="text"
                    value={pageRange}
                    onChange={(e) => setPageRange(e.target.value)}
                    placeholder={t(`e.g. 1-${maxPages}`, `如 1-${maxPages}`)}
                    className="min-w-0 flex-1 rounded-lg border border-black/10 bg-white px-2.5 py-1 font-mono text-[11.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:border-[#0071e3] focus:outline-none"
                  />
                </div>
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
                        {t("Original · v1", "原版本 · v1")}
                      </div>
                      <div className="text-[13px] font-medium text-[#1d1d1f] truncate mt-0.5">
                        {compareFileV1
                          ? compareFileV1.name
                          : t("Choose PDF, .docx, or photo…", "选择 PDF、.docx 或照片…")}
                      </div>
                    </div>
                    <FileUp className="h-4 w-4 text-[#86868b] shrink-0" />
                  </button>
                  {compareFileV1 && isPdfFile(compareFileV1) && (
                    <input
                      type="text"
                      value={v1PageRange}
                      onChange={(e) => setV1PageRange(e.target.value)}
                      placeholder={t(`v1 pages (optional, e.g. 1-${maxPages})`, `v1 页码范围（可选，如 1-${maxPages}）`)}
                      className="w-full rounded-xl border border-black/10 bg-[#f5f5f7]/60 px-3 py-1.5 font-mono text-[11.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:outline-none"
                    />
                  )}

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
                        {t("Revised · v2", "新版本 · v2")}
                      </div>
                      <div className="text-[13px] font-medium text-[#1d1d1f] truncate mt-0.5">
                        {compareFileV2
                          ? compareFileV2.name
                          : t("Choose PDF, .docx, or photo…", "选择 PDF、.docx 或照片…")}
                      </div>
                    </div>
                    <FileUp className="h-4 w-4 text-[#86868b] shrink-0" />
                  </button>
                  {compareFileV2 && isPdfFile(compareFileV2) && (
                    <input
                      type="text"
                      value={v2PageRange}
                      onChange={(e) => setV2PageRange(e.target.value)}
                      placeholder={t(`v2 pages (optional, e.g. 1-${maxPages})`, `v2 页码范围（可选，如 1-${maxPages}）`)}
                      className="w-full rounded-xl border border-black/10 bg-[#f5f5f7]/60 px-3 py-1.5 font-mono text-[11.5px] text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:outline-none"
                    />
                  )}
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
                    <span>{t("Try Lease 2026 → 2027 Renewal demo", "一键试用：租约 2026 → 2027 续签对比")}</span>
                  </button>
                )}

                <p className="rounded-[16px] bg-[#f5f5f7] border border-black/[0.04] px-4 py-3 text-[12px] leading-relaxed text-[#6e6e73]">
                  {t(
                    "Spot fee hikes, shortened grace periods, removed protections, and newly added clauses—with verified page highlights on both versions.",
                    "快速揪出涨价数字、缩短的宽限期、被删权益与新增条款，并在新旧两版原文上高亮定位。"
                  )}
                </p>
              </div>
            )}

            {sourceMode === "battle" && (
              <div className="space-y-3">
                <input
                  ref={battleFileRef}
                  type="file"
                  accept=".pdf,.docx,.jpg,.jpeg,.png,.webp"
                  className="hidden"
                  onChange={(e) => {
                    const picked = e.target.files?.[0] ?? null;
                    setLocalError(null);
                    if (picked && picked.size > maxFileMb * 1024 * 1024) {
                      setLocalError(`File exceeds the ${maxFileMb} MB size limit.`);
                    } else if (picked) {
                      setBattleFile(picked);
                    }
                    e.target.value = "";
                  }}
                />
                <div className="flex items-center justify-between gap-2">
                  <button
                    type="button"
                    onClick={() => battleFileRef.current?.click()}
                    className={`flex-1 flex items-center justify-between gap-2 rounded-[14px] border border-dashed px-3.5 py-2.5 text-left text-[12.5px] cursor-pointer transition-all ${
                      battleFile
                        ? "border-[#34c759]/50 bg-[#34c759]/[0.05] text-[#1d1d1f]"
                        : "border-black/14 bg-[#f5f5f7]/75 text-[#6e6e73] hover:border-black/25"
                    }`}
                  >
                    <span className="truncate font-medium">
                      {battleFile
                        ? battleFile.name
                        : t("Upload source PDF / .docx (or use sample below)", "上传同一份原文 PDF/.docx（或选内置示例）")}
                    </span>
                    <FileUp className="h-4 w-4 shrink-0" />
                  </button>
                  {battleFile && (
                    <button
                      type="button"
                      onClick={() => setBattleFile(null)}
                      className="text-[11px] text-[#6e6e73] hover:text-[#1d1d1f] underline cursor-pointer shrink-0"
                    >
                      {t("Clear", "清除")}
                    </button>
                  )}
                </div>

                {!battleFile && (
                  <select
                    value={selectedSampleId}
                    onChange={(e) => setSelectedSampleId(e.target.value)}
                    className="w-full rounded-[12px] border border-black/10 bg-[#f5f5f7]/60 px-3 py-2 text-[12.5px] text-[#1d1d1f]"
                  >
                    {samples.map((s) => (
                      <option key={s.sample_id} value={s.sample_id}>
                        {t("Sample:", "示例：")} {s.title} ({s.page_count}p)
                      </option>
                    ))}
                  </select>
                )}

                <div className="space-y-2 rounded-[16px] bg-[#f5f5f7]/70 border border-black/[0.06] p-3">
                  <input
                    type="text"
                    value={battleLabelA}
                    onChange={(e) => setBattleLabelA(e.target.value)}
                    maxLength={48}
                    placeholder="Model A"
                    className="w-full rounded-lg border border-black/10 bg-white px-2.5 py-1 text-[12px] font-semibold text-[#1d1d1f]"
                  />
                  <textarea
                    rows={3}
                    value={battleSummaryA}
                    onChange={(e) => setBattleSummaryA(e.target.value)}
                    placeholder={t("Paste AI Summary A here…", "粘贴第一个 AI 生成的摘要…")}
                    className="w-full rounded-xl border border-black/10 bg-white px-3 py-2 text-[12.5px] leading-relaxed text-[#1d1d1f] focus:border-[#0071e3] focus:outline-none resize-y"
                  />
                </div>

                <div className="space-y-2 rounded-[16px] bg-[#f5f5f7]/70 border border-black/[0.06] p-3">
                  <input
                    type="text"
                    value={battleLabelB}
                    onChange={(e) => setBattleLabelB(e.target.value)}
                    maxLength={48}
                    placeholder="Model B"
                    className="w-full rounded-lg border border-black/10 bg-white px-2.5 py-1 text-[12px] font-semibold text-[#1d1d1f]"
                  />
                  <textarea
                    rows={3}
                    value={battleSummaryB}
                    onChange={(e) => setBattleSummaryB(e.target.value)}
                    placeholder={t("Paste AI Summary B here…", "粘贴第二个 AI 生成的摘要…")}
                    className="w-full rounded-xl border border-black/10 bg-white px-3 py-2 text-[12.5px] leading-relaxed text-[#1d1d1f] focus:border-[#0071e3] focus:outline-none resize-y"
                  />
                </div>

                {onBattle && (
                  <button
                    type="button"
                    disabled={isLoading}
                    onClick={() =>
                      void onBattle({ sampleBattle: true, byok: buildCurrentByok() })
                    }
                    className="flex w-full items-center justify-center gap-2 rounded-full bg-[#0071e3]/[0.09] px-4 py-2.5 text-[12.5px] font-medium text-[#0071e3] hover:bg-[#0071e3]/[0.15] active:scale-[0.985] transition-all cursor-pointer disabled:opacity-50"
                  >
                    <Swords className="h-3.5 w-3.5" />
                    <span>
                      {t(
                        "Try Loose AI (25) vs. Grounded AI (100) demo",
                        "一键体验：宽松 AI (25) vs 严谨 AI (100) 擂台"
                      )}
                    </span>
                  </button>
                )}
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

          {/* Audit Lens & Summary Options (hidden in Compare/Battle mode) */}
          {sourceMode !== "compare" && sourceMode !== "battle" && (
            <>
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <label className="text-[12px] font-semibold tracking-[-0.01em] text-[#1d1d1f]">
                    {t("Audit Lens", "审查视角")}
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
                        {t(opt.label, opt.labelZh)}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="space-y-2">
                <label className="block text-[12px] font-semibold tracking-[-0.01em] text-[#1d1d1f]">
                  {t("Summary Source", "摘要来源")}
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
                    {t("Audit Pasted Summary", "核对粘贴的摘要")}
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
                    {t("Auto-Summarize & Audit", "自动生成摘要并自审")}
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
                      {t("Summary Text", "待核对摘要")}
                    </label>
                    <span className="text-[11px] text-[#86868b]">{t("Optional", "可选")}</span>
                  </div>
                  <textarea
                    id="summary-textarea"
                    rows={5}
                    value={summaryText}
                    onChange={(e) => setSummaryText(e.target.value)}
                    placeholder={t(
                      "Optional — paste an AI summary to verify, or leave blank to auto-summarize and audit the document…",
                      "可选——粘贴 AI 总结进行逐条核对；留空则自动生成摘要并扫描漏项…"
                    )}
                    className="w-full flex-1 rounded-[18px] border border-black/[0.09] bg-[#f5f5f7]/55 px-4 py-3 text-[13.5px] leading-relaxed text-[#1d1d1f] placeholder:text-[#86868b] focus:bg-white focus:border-[#0071e3] focus:ring-3 focus:ring-[#0071e3]/15 focus:outline-none transition-all resize-y"
                  />
                </div>
              ) : (
                <p className="rounded-[18px] bg-[#f5f5f7] border border-black/[0.04] px-4 py-3.5 text-[12.5px] leading-relaxed text-[#424245]">
                  {t(
                    "ClaimAudit will generate a concise summary from your document first, then verify each claim and scan for omitted clauses.",
                    "ClaimAudit 会先为你的文档生成一份精简摘要，再逐条核验每条陈述并反向扫描遗漏条款。"
                  )}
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
                              window.sessionStorage.removeItem(BYOK_STORAGE_KEY);
                              window.localStorage.removeItem(BYOK_STORAGE_KEY);
                            } catch {
                              // ignore
                            }
                          }
                        }}
                        className="h-3.5 w-3.5 rounded border-black/25 accent-[#1d1d1f]"
                      />
                      <span>Remember key for this browser tab</span>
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
                            window.sessionStorage.removeItem(BYOK_STORAGE_KEY);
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
              className="rounded-2xl border border-[#ff3b30]/20 bg-[#ff3b30]/[0.07] px-3.5 py-2.5 text-xs text-[#b91c1c] space-y-2"
            >
              <div className="flex items-start gap-2">
                <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                <span>{displayedError}</span>
              </div>
              {pageRangePresets.length > 0 && (sourceMode === "upload" || sourceMode === "url") && (
                <div className="flex flex-wrap items-center gap-1.5 pl-6">
                  <span className="text-[11px] text-[#7f1d1d]">
                    {t("Quick pick:", "快速选页：")}
                  </span>
                  {pageRangePresets.map((preset) => (
                    <button
                      key={preset}
                      type="button"
                      onClick={() => {
                        setPageRange(preset);
                        setLocalError(null);
                        pageRangeInputRef.current?.focus();
                      }}
                      className="rounded-full bg-white border border-[#ff3b30]/25 px-2.5 py-0.5 font-mono text-[11px] font-medium text-[#1d1d1f] hover:border-[#0071e3] hover:text-[#0071e3] cursor-pointer"
                    >
                      {t(`Pages ${preset}`, `第 ${preset} 页`)}
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Clear pre-upload data handling & retention disclosure (aligned with actual backend implementation) */}
          <div className="rounded-2xl border border-[#34c759]/20 bg-[#34c759]/[0.055] px-3.5 py-2.5 text-[11.5px] leading-relaxed text-[#14532d]">
            <span className="font-semibold text-[#14532d]">
              {t("Where your data goes:", "数据流向与保留说明：")}
            </span>{" "}
            {urlFetchEnabled
              ? t(
                  "Extracted document text and summary are sent to our server-side verification model solely to check your claims (or to your own endpoint if BYOK is set). No login or permanent document database — session files stay in temporary cache for up to 60 minutes (for follow-ups & annotated PDF export), then expire automatically.",
                  "提取出的文档文本与摘要仅用于本次核验并发送至后端推理接口（若填了 BYOK 则仅发往你的接口）。无需登录、不存永久文档库，会话与文件仅在临时缓存中保留最长 60 分钟（用于追问与导出批注 PDF），到期自动清除。"
                )
              : t(
                  "Offline privacy mode is enabled: document text stays on this machine, outbound URL fetching is disabled, and session cache expires automatically after 60 minutes.",
                  "当前已开启本地离线隐私模式：文档内容不出本机、已禁用外网链接抓取，临时会话缓存 60 分钟后自动清除。"
                )}
          </div>

          <div className="flex items-center justify-end gap-2 border-t border-black/[0.06] pt-4 mt-auto">
            <button
              type="button"
              disabled={isLoading}
              onClick={onClose}
              className="rounded-full px-4 py-2 text-[12.5px] font-medium text-[#6e6e73] hover:bg-black/[0.05] hover:text-[#1d1d1f] transition-colors cursor-pointer"
            >
              {t("Cancel", "取消")}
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
              ) : sourceMode === "battle" ? (
                <Swords className="h-3.5 w-3.5" />
              ) : null}
              <span>
                {isCompressing
                  ? t("Optimizing…", "优化照片中…")
                  : isLoading
                    ? sourceMode === "compare"
                      ? t("Comparing…", "对比中…")
                      : sourceMode === "battle"
                        ? t("Scoring both…", "双模型评分中…")
                        : t("Auditing…", "核对中…")
                    : sourceMode === "compare"
                      ? t("Compare Versions", "开始对比")
                      : sourceMode === "battle"
                        ? t("Start AI Battle", "开始打分对决")
                        : t("Run Audit", "开始核对")}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
