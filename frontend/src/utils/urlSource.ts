import type { AuditLens } from "../types";

export interface DetectedUrlSource {
  kind:
    | "arxiv"
    | "sec_edgar"
    | "openreview"
    | "acl"
    | "github_pdf"
    | "gdrive"
    | "dropbox"
    | "pdf"
    | "web";
  label: string;
  labelZh: string;
  badgeColor: string;
  suggestedLens?: AuditLens;
  hint?: string;
  hintZh?: string;
}

const BARE_ARXIV_RE = /^arxiv:\s*(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z-]+)?\/\d{7})(?:v\d+)?$/i;

export function isValidDocumentUrlInput(raw: string): boolean {
  const trimmed = raw.trim();
  if (!trimmed) return false;
  if (BARE_ARXIV_RE.test(trimmed)) return true;
  try {
    const u = new URL(trimmed);
    return (u.protocol === "https:" || u.protocol === "http:") && Boolean(u.hostname);
  } catch {
    return false;
  }
}

export function detectDocumentUrlSource(raw: string): DetectedUrlSource | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;

  if (BARE_ARXIV_RE.test(trimmed)) {
    return {
      kind: "arxiv",
      label: "arXiv PDF",
      labelZh: "arXiv 论文 PDF",
      badgeColor: "bg-[#b91c1c]/10 text-[#b91c1c]",
      suggestedLens: "research",
      hint: "Auto-fetches full arXiv PDF",
      hintZh: "自动抓取 arXiv 论文完整 PDF",
    };
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return null;

  const host = parsed.hostname.toLowerCase();
  const path = parsed.pathname.toLowerCase();

  if (host === "arxiv.org" || host === "www.arxiv.org" || host === "export.arxiv.org") {
    return {
      kind: "arxiv",
      label: "arXiv PDF",
      labelZh: "arXiv 论文 PDF",
      badgeColor: "bg-[#b91c1c]/10 text-[#b91c1c]",
      suggestedLens: "research",
      hint: "Auto-converts /abs or /html to full paper PDF",
      hintZh: "自动将 /abs 或 /html 页面转为完整论文 PDF",
    };
  }

  if (host === "sec.gov" || host.endsWith(".sec.gov")) {
    return {
      kind: "sec_edgar",
      label: "SEC EDGAR",
      labelZh: "SEC 财报",
      badgeColor: "bg-[#0071e3]/10 text-[#0071e3]",
      suggestedLens: "financial",
      hint: "Unwraps iXBRL viewer & extracts financial tables",
      hintZh: "自动解包 iXBRL 视图并提取财报正文与表格",
    };
  }

  if (host === "openreview.net" || host === "www.openreview.net") {
    return {
      kind: "openreview",
      label: "OpenReview PDF",
      labelZh: "OpenReview 论文",
      badgeColor: "bg-[#7c3aed]/10 text-[#7c3aed]",
      suggestedLens: "research",
      hint: "Auto-fetches full OpenReview paper PDF",
      hintZh: "自动将 forum 链接转为论文 PDF",
    };
  }

  if (host === "aclanthology.org" || host === "www.aclanthology.org") {
    return {
      kind: "acl",
      label: "ACL Anthology PDF",
      labelZh: "ACL 论文 PDF",
      badgeColor: "bg-[#7c3aed]/10 text-[#7c3aed]",
      suggestedLens: "research",
      hint: "Auto-fetches paper PDF",
      hintZh: "自动拉取 ACL 论文 PDF",
    };
  }

  if (host === "github.com" && /\/blob\/.+\.pdf$/i.test(parsed.pathname)) {
    return {
      kind: "github_pdf",
      label: "GitHub PDF",
      labelZh: "GitHub PDF",
      badgeColor: "bg-black/[0.07] text-[#1d1d1f]",
      hint: "Auto-resolves blob link to raw PDF",
      hintZh: "自动解析 blob 预览页为直连 PDF",
    };
  }

  if (host === "drive.google.com" && parsed.pathname.includes("/file/d/")) {
    return {
      kind: "gdrive",
      label: "Google Drive PDF",
      labelZh: "Google Drive PDF",
      badgeColor: "bg-[#15803d]/10 text-[#15803d]",
      hint: "Requires 'Anyone with the link' access",
      hintZh: "需开启「知道链接的任何人可查看」",
    };
  }

  if (host === "dropbox.com" || host === "www.dropbox.com") {
    return {
      kind: "dropbox",
      label: "Dropbox PDF",
      labelZh: "Dropbox PDF",
      badgeColor: "bg-[#0071e3]/10 text-[#0071e3]",
      hint: "Auto-switches to direct download",
      hintZh: "自动切换为直连下载",
    };
  }

  if (path.endsWith(".pdf")) {
    return {
      kind: "pdf",
      label: "Direct PDF",
      labelZh: "公开 PDF 直链",
      badgeColor: "bg-[#15803d]/10 text-[#15803d]",
      hint: "Fetches PDF directly with page-range support",
      hintZh: "直接拉取远程 PDF（支持指定页码范围）",
    };
  }

  return {
    kind: "web",
    label: "Web Page",
    labelZh: "公开网页",
    badgeColor: "bg-black/[0.06] text-[#424245]",
    hint: "Converts article or policy page into a highlightable PDF",
    hintZh: "将文章或条款网页转换为可高亮 PDF",
  };
}
