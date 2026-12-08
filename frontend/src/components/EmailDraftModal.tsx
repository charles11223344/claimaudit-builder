import { useEffect, useMemo, useState } from "react";
import { Check, Copy, ExternalLink, Mail, X } from "lucide-react";
import { useI18n } from "../i18n";
import type { AuditResponse, DocumentCompareResponse } from "../types";
import {
  buildAuditEmailDraft,
  buildCompareEmailDraft,
  buildMailtoHref,
  type EmailLang,
  type EmailTone,
} from "../utils/emailDraft";

interface EmailDraftModalProps {
  isOpen: boolean;
  onClose: () => void;
  audit?: AuditResponse | null;
  compare?: DocumentCompareResponse | null;
}

export function EmailDraftModal({
  isOpen,
  onClose,
  audit = null,
  compare = null,
}: EmailDraftModalProps) {
  const { locale, t } = useI18n();
  const [lang, setLang] = useState<EmailLang>(locale);
  const [tone, setTone] = useState<EmailTone>("polite");
  const [includeContradictions, setIncludeContradictions] = useState(true);
  const [includeOmissions, setIncludeOmissions] = useState(true);
  const [includePartialUnsupported, setIncludePartialUnsupported] = useState(true);
  const [highRiskOnly, setHighRiskOnly] = useState(false);
  const [includeQuotes, setIncludeQuotes] = useState(true);

  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (isOpen) {
      setLang(locale);
      setCopied(false);
    }
  }, [isOpen, locale]);

  const generated = useMemo(() => {
    if (compare) {
      return buildCompareEmailDraft(compare, {
        lang,
        tone,
        highRiskOnly,
        includeQuotes,
      });
    }
    if (audit) {
      return buildAuditEmailDraft(audit, {
        lang,
        tone,
        includeContradictions,
        includePartialUnsupported,
        includeOmissions,
        includeQuotes,
      });
    }
    return { subject: "", body: "", itemCount: 0 };
  }, [
    audit,
    compare,
    lang,
    tone,
    includeContradictions,
    includePartialUnsupported,
    includeOmissions,
    highRiskOnly,
    includeQuotes,
  ]);

  useEffect(() => {
    setSubject(generated.subject);
    setBody(generated.body);
  }, [generated.subject, generated.body]);

  if (!isOpen || (!audit && !compare)) return null;

  const handleCopy = async () => {
    const subjectLabel =
      lang === "zh"
        ? "主题："
        : lang === "fr"
          ? "Objet : "
          : lang === "es"
            ? "Asunto: "
            : "Subject: ";
    const fullText = `${subjectLabel}${subject}\n\n${body}`;
    try {
      await navigator.clipboard.writeText(fullText);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Fallback for restricted clipboard environments
      const area = document.createElement("textarea");
      area.value = fullText;
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    }
  };

  const mailtoHref = buildMailtoHref(subject, body);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/30 backdrop-blur-md p-4 animate-apple-fade-in"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl max-h-[90vh] flex flex-col rounded-[24px] bg-white shadow-[0_24px_64px_-16px_rgba(0,0,0,0.28)] border border-black/[0.06] animate-apple-scale-in overflow-hidden"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="email-draft-title"
      >
        {/* Header */}
        <div className="flex items-center justify-between gap-3 px-6 py-4 border-b border-black/[0.06]">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[#0071e3]/10 text-[#0071e3] shrink-0">
              <Mail className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <h2
                id="email-draft-title"
                className="text-[15.5px] font-semibold tracking-[-0.02em] text-[#1d1d1f] truncate"
              >
                {t("Negotiation & Clarification Email", "一键生成质疑 / 协商邮件")}
              </h2>
              <p className="text-[11.5px] text-[#6e6e73] truncate">
                {t(
                  `Grounded in ${generated.itemCount} verified item${generated.itemCount === 1 ? "" : "s"} · Editable · Uses zero extra AI quota`,
                  `基于 ${generated.itemCount} 条已核验结果自动生成 · 可自由编辑 · 不消耗 AI 配额`
                )}
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-7 w-7 items-center justify-center rounded-full bg-black/[0.05] text-[#6e6e73] hover:bg-black/[0.09] hover:text-[#1d1d1f] cursor-pointer shrink-0"
            aria-label={t("Close", "关闭")}
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Controls */}
        <div className="px-6 py-3 bg-[#f5f5f7]/70 border-b border-black/[0.05] flex flex-wrap items-center justify-between gap-2.5 text-[12px]">
          <div className="flex flex-wrap items-center gap-2">
            {/* Language segmented */}
            <div className="inline-flex rounded-full bg-black/[0.06] p-0.5">
              {(
                [
                  ["en", "EN"],
                  ["zh", "中文"],
                  ["fr", "FR"],
                  ["es", "ES"],
                ] as const
              ).map(([code, label]) => (
                <button
                  key={code}
                  type="button"
                  onClick={() => setLang(code)}
                  className={`rounded-full px-2.5 py-0.5 text-[11.5px] font-medium transition-all cursor-pointer ${
                    lang === code
                      ? "bg-white text-[#1d1d1f] shadow-xs"
                      : "text-[#6e6e73] hover:text-[#1d1d1f]"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>

            {/* Tone segmented */}
            <div className="inline-flex rounded-full bg-black/[0.06] p-0.5">
              <button
                type="button"
                onClick={() => setTone("polite")}
                className={`rounded-full px-2.5 py-0.5 text-[11.5px] font-medium transition-all cursor-pointer ${
                  tone === "polite"
                    ? "bg-white text-[#1d1d1f] shadow-xs"
                    : "text-[#6e6e73] hover:text-[#1d1d1f]"
                }`}
              >
                {t("Polite", "礼貌沟通")}
              </button>
              <button
                type="button"
                onClick={() => setTone("firm")}
                className={`rounded-full px-2.5 py-0.5 text-[11.5px] font-medium transition-all cursor-pointer ${
                  tone === "firm"
                    ? "bg-white text-[#1d1d1f] shadow-xs"
                    : "text-[#6e6e73] hover:text-[#1d1d1f]"
                }`}
              >
                {t("Firm / Formal", "正式严谨")}
              </button>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3 text-[11.5px] text-[#424245]">
            {audit && (
              <>
                <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={includeContradictions}
                    onChange={(e) => setIncludeContradictions(e.target.checked)}
                    className="accent-[#1d1d1f]"
                  />
                  {t("Contradicted", "矛盾项")}
                </label>
                <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={includeOmissions}
                    onChange={(e) => setIncludeOmissions(e.target.checked)}
                    className="accent-[#1d1d1f]"
                  />
                  {t("Omitted", "漏项")}
                </label>
                <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={includePartialUnsupported}
                    onChange={(e) => setIncludePartialUnsupported(e.target.checked)}
                    className="accent-[#1d1d1f]"
                  />
                  {t("Other", "其他存疑")}
                </label>
              </>
            )}
            {compare && (
              <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
                <input
                  type="checkbox"
                  checked={highRiskOnly}
                  onChange={(e) => setHighRiskOnly(e.target.checked)}
                  className="accent-[#1d1d1f]"
                />
                {t("High risk only", "仅高风险项")}
              </label>
            )}
            <label className="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={includeQuotes}
                onChange={(e) => setIncludeQuotes(e.target.checked)}
                className="accent-[#1d1d1f]"
              />
              {t("Source quotes", "附原文摘录")}
            </label>
          </div>
        </div>

        {/* Editable Email Fields */}
        <div className="flex-1 overflow-y-auto px-6 py-4 space-y-3">
          <div>
            <label className="block text-[11px] font-medium text-[#6e6e73] mb-1">
              {t("Subject", "邮件主题")}
            </label>
            <input
              type="text"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              className="w-full rounded-xl border border-black/[0.1] bg-[#fbfbfd] px-3.5 py-2 text-[13px] font-medium text-[#1d1d1f] focus:outline-none focus:border-[#0071e3] focus:bg-white"
            />
          </div>

          <div>
            <label className="block text-[11px] font-medium text-[#6e6e73] mb-1">
              {t("Body", "邮件正文")}
            </label>
            <textarea
              rows={13}
              value={body}
              onChange={(e) => setBody(e.target.value)}
              className="w-full rounded-xl border border-black/[0.1] bg-[#fbfbfd] px-3.5 py-2.5 text-[12.5px] leading-relaxed text-[#1d1d1f] font-sans focus:outline-none focus:border-[#0071e3] focus:bg-white resize-y"
            />
          </div>
        </div>

        {/* Footer Actions */}
        <div className="flex flex-wrap items-center justify-between gap-2 px-6 py-3.5 border-t border-black/[0.06] bg-white">
          <span className="text-[11px] text-[#86868b]">
            {t(
              "Review citations and replace [Name] before sending.",
              "发送前请核对引用并将 [您的姓名] 替换为真实信息。"
            )}
          </span>
          <div className="flex items-center gap-2">
            <a
              href={mailtoHref}
              className="inline-flex items-center gap-1.5 rounded-full border border-black/[0.1] bg-white px-3.5 py-1.5 text-[12px] font-medium text-[#1d1d1f] hover:bg-[#f5f5f7] transition-colors"
            >
              <ExternalLink className="h-3.5 w-3.5 text-[#6e6e73]" />
              <span>{t("Open in Mail", "打开邮箱客户端")}</span>
            </a>
            <button
              type="button"
              onClick={() => void handleCopy()}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#1d1d1f] px-4 py-1.5 text-[12px] font-medium text-white hover:bg-[#323236] active:scale-[0.98] transition-all cursor-pointer"
            >
              {copied ? (
                <>
                  <Check className="h-3.5 w-3.5 text-[#34c759]" />
                  <span>{t("Copied", "已复制")}</span>
                </>
              ) : (
                <>
                  <Copy className="h-3.5 w-3.5" />
                  <span>{t("Copy email", "复制邮件")}</span>
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
