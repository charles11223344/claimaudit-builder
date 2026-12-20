import { useMemo, useState } from "react";
import {
  AlertCircle,
  ArrowUp,
  CheckCircle2,
  Loader2,
  MessageSquareText,
  Mic,
  MicOff,
  ShieldAlert,
} from "lucide-react";
import { ApiError, askDocument } from "../api";
import { SPEECH_LANGUAGE_OPTIONS, useVoiceInput } from "../hooks/useVoiceInput";
import { useI18n } from "../i18n";
import type { AskCitation, AskDocumentResponse, AuditResponse, ByokConfig } from "../types";

interface AskDocumentPanelProps {
  audit: AuditResponse;
  byok?: ByokConfig | null;
  selectedCitationId: string | null;
  onSelectCitation: (citation: AskCitation) => void;
  history: AskDocumentResponse[];
  onAddAnswer: (item: AskDocumentResponse) => void;
}

function getSuggestedQuestions(audit: AuditResponse): string[] {
  const titleL = audit.document_title.toLowerCase();
  const lens = (audit.lens || "general").toLowerCase();
  if (titleL.includes("lease") || titleL.includes("cedar grove") || lens === "legal") {
    return [
      "How much is the pet fee?",
      "What is the early termination buyout?",
      "When does the late fee start?",
    ];
  }
  if (titleL.includes("earnings") || titleL.includes("meridian") || lens === "financial") {
    return [
      "How much long-term debt is listed?",
      "What was GAAP vs. Non-GAAP gross margin?",
      "What FX headwinds are mentioned?",
    ];
  }
  if (titleL.includes("cardiopulse") || lens === "research") {
    return [
      "What is the Positive Predictive Value (PPV)?",
      "How many patients were enrolled?",
      "What are the study's generalizability limits?",
    ];
  }
  return [
    "Are there any penalties, fees, or deadlines?",
    "What are the main risks or limitations?",
    "Summarize the key numbers with page citations.",
  ];
}

export function AskDocumentPanel({
  audit,
  byok = null,
  selectedCitationId,
  onSelectCitation,
  history,
  onAddAnswer,
}: AskDocumentPanelProps) {
  const { locale, t } = useI18n();
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const voice = useVoiceInput({
    locale,
    onTranscript: (txt) => setQuestion(txt),
  });

  const suggestions = useMemo(() => {
    const base = getSuggestedQuestions(audit);
    if (locale === "en") return base;
    const titleL = audit.document_title.toLowerCase();
    const lens = (audit.lens || "general").toLowerCase();
    const bucket =
      titleL.includes("lease") || titleL.includes("cedar grove") || lens === "legal"
        ? "legal"
        : titleL.includes("earnings") || titleL.includes("meridian") || lens === "financial"
          ? "financial"
          : titleL.includes("cardiopulse") || lens === "research"
            ? "research"
            : "general";

    const byLocale = {
      zh: {
        legal: ["养宠物要交多少钱？", "提前退租违约金怎么算？", "滞纳金从第几天开始收？"],
        financial: ["长期负债是多少？", "GAAP 和 Non-GAAP 毛利率分别是多少？", "提到了哪些汇率风险？"],
        research: ["阳性预测值 (PPV) 是多少？", "一共纳入了多少名患者？", "研究有哪些局限性？"],
        general: ["有没有违约金、额外费用或截止期限？", "主要风险或限制条款有哪些？", "总结关键数字并附上页码引用。"],
      },
      fr: {
        legal: [
          "Quels sont les frais pour animaux ?",
          "Quelle est la pénalité de résiliation anticipée ?",
          "À partir de quel jour s'appliquent les frais de retard ?",
        ],
        financial: [
          "Quel est le montant de la dette à long terme ?",
          "Quelles sont les marges brutes GAAP et non-GAAP ?",
          "Quels risques de change sont mentionnés ?",
        ],
        research: [
          "Quelle est la valeur prédictive positive (VPP) ?",
          "Combien de patients ont été inclus ?",
          "Quelles sont les limites de l'étude ?",
        ],
        general: [
          "Y a-t-il des pénalités, frais ou échéances ?",
          "Quels sont les principaux risques ou limites ?",
          "Résumez les chiffres clés avec les numéros de page.",
        ],
      },
      es: {
        legal: [
          "¿Cuánto cuesta tener mascotas?",
          "¿Cuál es la penalización por rescisión anticipada?",
          "¿Desde qué día se cobran recargos por mora?",
        ],
        financial: [
          "¿A cuánto asciende la deuda a largo plazo?",
          "¿Cuáles son los márgenes brutos GAAP y no GAAP?",
          "¿Qué riesgos cambiarios se mencionan?",
        ],
        research: [
          "¿Cuál es el valor predictivo positivo (VPP)?",
          "¿Cuántos pacientes participaron?",
          "¿Cuáles son las limitaciones del estudio?",
        ],
        general: [
          "¿Hay penalizaciones, cargos o fechas límite?",
          "¿Cuáles son los principales riesgos o limitaciones?",
          "Resume las cifras clave con citas de página.",
        ],
      },
    } as const;

    return [...byLocale[locale][bucket]];
  }, [audit, locale]);

  const submitQuestion = async (rawQ: string) => {
    const cleaned = rawQ.trim();
    if (cleaned.length < 2 || loading) return;
    setLoading(true);
    setError(null);
    setQuestion("");
    try {
      const res = await askDocument(audit.audit_id, cleaned, byok);
      onAddAnswer(res);
      if (res.citations.length > 0) {
        onSelectCitation(res.citations[0]);
      }
    } catch (err: unknown) {
      setError(
        err instanceof ApiError
          ? err.detail
          : "Could not answer that question right now."
      );
      setQuestion(cleaned);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="space-y-3">
      {/* Input Card */}
      <div className="apple-surface rounded-[20px] p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div className="inline-flex items-center gap-2 text-[12.5px] font-semibold tracking-[-0.01em] text-[#1d1d1f]">
            <MessageSquareText className="h-4 w-4 text-[#0071e3]" />
            <span>{t("Ask & Verify", "追问原文并校验")}</span>
          </div>
          <span className="text-[11px] text-[#86868b]">
            {t("Every quote checked in Python", "每条引用均经 Python 核验")}
          </span>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            voice.stop();
            void submitQuestion(question);
          }}
          className="flex items-center gap-1.5 rounded-full border border-black/[0.09] bg-[#f5f5f7]/70 pl-4 pr-1.5 py-1.5 focus-within:bg-white focus-within:border-[#0071e3] focus-within:ring-3 focus-within:ring-[#0071e3]/15 transition-all"
        >
          <input
            type="text"
            value={question}
            disabled={loading}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={
              voice.listening
                ? t("Listening… finish speaking, then press Send", "正在聆听…说完后点发送")
                : t("Ask a question about this document…", "针对这份文档提问…")
            }
            className="min-w-0 flex-1 bg-transparent text-[13px] text-[#1d1d1f] placeholder:text-[#86868b] focus:outline-none"
          />
          {voice.supported && (
            <>
              <select
                value={voice.speechLang}
                disabled={loading || voice.listening}
                onChange={(e) => voice.setSpeechLang(e.target.value)}
                aria-label={t("Voice input language", "语音识别语言")}
                title={t("Voice input language", "语音识别语言")}
                className="h-7 shrink-0 rounded-full border border-black/[0.08] bg-white/80 px-2 text-[11px] font-medium text-[#424245] focus:outline-none hover:bg-white cursor-pointer disabled:opacity-50"
              >
                {SPEECH_LANGUAGE_OPTIONS.map((opt) => (
                  <option key={opt.code} value={opt.code}>
                    {opt.shortLabel}
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={loading}
                onClick={() => voice.toggle({ initialText: question })}
                title={
                  voice.listening
                    ? t("Stop recording", "停止录音")
                    : t("Speak question", "语音提问")
                }
                className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition-all cursor-pointer ${
                  voice.listening
                    ? "bg-[#ff3b30] text-white animate-pulse"
                    : "text-[#6e6e73] hover:bg-black/[0.06] hover:text-[#1d1d1f]"
                }`}
                aria-label={voice.listening ? "Stop voice input" : "Start voice input"}
              >
                {voice.listening ? (
                  <MicOff className="h-3.5 w-3.5" />
                ) : (
                  <Mic className="h-3.5 w-3.5" />
                )}
              </button>
            </>
          )}
          <button
            type="submit"
            disabled={loading || question.trim().length < 2}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-[#0071e3] text-white hover:bg-[#0077ed] active:scale-95 transition-all cursor-pointer disabled:opacity-35 disabled:cursor-not-allowed"
            aria-label="Send question"
          >
            {loading ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <ArrowUp className="h-3.5 w-3.5" strokeWidth={2.5} />
            )}
          </button>
        </form>

        {(error || voice.error) && (
          <div className="flex items-start gap-2 rounded-xl bg-[#ff3b30]/[0.07] border border-[#ff3b30]/15 px-3 py-2 text-[12px] text-[#b91c1c]">
            <AlertCircle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
            <span>{error || voice.error}</span>
          </div>
        )}

        {history.length === 0 && (
          <div className="flex flex-wrap gap-1.5 pt-0.5">
            {suggestions.map((s) => (
              <button
                key={s}
                type="button"
                disabled={loading}
                onClick={() => void submitQuestion(s)}
                className="rounded-full bg-[#f5f5f7] border border-black/[0.04] px-3 py-1 text-[11.5px] text-[#424245] hover:bg-black/[0.06] hover:text-[#1d1d1f] transition-colors cursor-pointer text-left"
              >
                {s}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Verified Answer Cards */}
      {history.map((item, idx) => (
        <article
          key={`${idx}-${item.question}`}
          className="apple-surface rounded-[20px] p-4 space-y-3 animate-apple-fade-up"
        >
          <p className="text-[12px] font-semibold tracking-[-0.01em] text-[#6e6e73]">
            {item.question}
          </p>
          <p className="text-[13.5px] leading-[1.6] text-[#1d1d1f]">
            {item.answer}
          </p>

          {item.citations.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
              {item.citations.map((cite) => {
                const isSelected = selectedCitationId === cite.id;
                return (
                  <button
                    key={cite.id}
                    type="button"
                    onClick={() => onSelectCitation(cite)}
                    className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-[11.5px] font-medium transition-all cursor-pointer active:scale-[0.97] ${
                      isSelected
                        ? "bg-[#0071e3] text-white shadow-xs"
                        : "bg-[#0071e3]/10 text-[#0071e3] hover:bg-[#0071e3]/18"
                    }`}
                  >
                    <CheckCircle2 className="h-3 w-3" />
                    <span className="tabular-nums">Page {cite.page_number}</span>
                    {cite.reanchored_from_page && (
                      <span className="opacity-75 text-[10.5px]">
                        (from p.{cite.reanchored_from_page})
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          ) : (
            <div className="inline-flex items-center gap-1.5 text-[11.5px] text-[#86868b]">
              <ShieldAlert className="h-3.5 w-3.5" />
              <span>
                {item.found_in_document
                  ? "No verbatim page quote matched this answer."
                  : "Not stated in this document."}
              </span>
            </div>
          )}

          {item.unverified_dropped > 0 && (
            <p className="text-[11px] text-[#92400e] bg-[#ff9500]/10 rounded-xl px-2.5 py-1.5">
              Filtered out {item.unverified_dropped} unverified AI citation
              {item.unverified_dropped === 1 ? "" : "s"} that didn&apos;t match exact PDF text.
            </p>
          )}
        </article>
      ))}
    </div>
  );
}
