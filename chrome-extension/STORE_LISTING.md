# ClaimAudit Chrome Extension — Chrome Web Store Submission Guide

## 1. Local Testing (Immediate, Free)
1. Open Chrome and go to `chrome://extensions`.
2. Turn on **Developer mode** (top-right toggle).
3. Click **Load unpacked** and select `d:\claimaudit-builder\chrome-extension`.
4. Pin **ClaimAudit** to your toolbar, click it to open the Side Panel, or highlight any AI summary on ChatGPT / Claude / any webpage → right-click → **Audit selected text with ClaimAudit**.

## 2. Publish to Chrome Web Store
1. Register / sign in at the [Chrome Web Store Developer Dashboard](https://chrome.google.com/webstore/devconsole) (one-time \$5 USD Google registration fee).
2. Click **New Item** and upload `docs/claimaudit-chrome-extension.zip` (it contains `manifest.json` directly at the zip root, zero dev files, zero secrets).
3. Paste the listing metadata below into each tab, upload at least one `1280x800` screenshot (ready-made: `docs/chrome-store-screenshot-1280x800.png`; optionally add a side-panel screenshot on ChatGPT/PDF), verify your Privacy Policy URL (`https://claimaudit-builder.me/privacy`), and click **Submit for Review**.

---

## Store Listing Copy

- **Name**: `ClaimAudit — PDF Claim Auditor`
- **Short Description** (120 / 132 chars):
  `Verify AI summaries against PDFs, Word docs, photos, and webpages. Catch altered numbers and hidden contract penalties.`
- **Category**: `Productivity`
- **Language**: `English`
- **Homepage URL**: `https://claimaudit-builder.me`
- **Privacy Policy URL**: `https://claimaudit-builder.me/privacy`
- **Support Email**: `charlesdataaws@gmail.com`

### Detailed Description
```text
Stop trusting AI summaries blindly. ClaimAudit opens right beside ChatGPT, Claude, Gemini, arXiv papers, Terms of Service, and contracts to verify every claim against the source document — with zero sign-in required.

Key Features:
• Right-Click Selection Audit: Highlight any paragraph on ChatGPT, Claude, or any webpage, right-click, and choose "Audit selected text with ClaimAudit" to send it straight into the Chrome Side Panel.
• Multiple Sources: Drop a PDF, Word (.docx), or document photo — or click "Use tab" to inspect a public webpage, Terms of Service, Privacy Policy, or online PDF.
• Optional Summary Text: Leave the summary blank to auto-summarize and audit any document for key clauses and hidden risks.
• Deterministic Quote & Number Checks: Every verdict and page number is verified against verbatim source text (not AI guesswork), highlighting numeric mismatches inline.
• Silent Omission Detection: Reverse-scans leases, contracts, earnings reports, and papers for penalties, buyouts, debt, and limitations missing from the summary.
• Audit Lenses: Tailor omission scanning for General, Legal & Lease, Financial, or Research documents.
• Inline Highlight Previews & Annotated PDF Export: Inspect highlighted PDF pages right inside the side panel or download the original PDF with native highlight annotations, hover comments, and a Trust Score cover page.
• Ask & Verify: Ask follow-up questions about the audited document with clickable, verified page citations.
• Privacy-First & Stateless: No account, no database, no ads, and no tracking. Active audit sessions live only in ephemeral server RAM for up to 60 minutes.
```

---

## Privacy Practices Tab (Reviewer Answers)

### Single Purpose Statement
`ClaimAudit allows users to verify selected or pasted summaries against user-supplied PDFs, Word documents, images, or explicitly selected public webpage URLs inside Chrome's Side Panel.`

### Permission Justifications
- **`sidePanel`**: Displays the ClaimAudit audit workspace next to the page the user is reading without leaving their tab.
- **`contextMenus`**: Adds a right-click menu item ("Audit selected text with ClaimAudit") so users can send text they explicitly highlight into the side panel.
- **`activeTab`**: Reads the current tab's URL only when the user explicitly clicks the "Use tab" button (or triggers the right-click context menu) to audit that webpage or online PDF.
- **`storage`**: Stores optional user preferences locally in Chrome (optional access code, optional BYOK API key, and temporary selected text passed from the context menu to the side panel).
- **`host_permissions` (`claimaudit-builder.me`, `claimaudit-builder.onrender.com`)**: Calls ClaimAudit's HTTPS verification API (and its backup mirror) to extract document text, verify quotes, render highlighted PDF pages, and export annotated PDFs.

### Remote Code
- Select **No, I am not using remote code** (all JS/CSS/HTML is bundled directly in the extension package).

### Data Usage Disclosures
- Check **Website content** (only when user explicitly sends selected text, a file, or clicks "Use tab" to audit a webpage).
- Optional anonymous feedback labels: if a user clicks 👍/👎 on a finding, only a strictly text-free enum label and verifier score (vote, preset reason code, verdict, confidence bucket, coarse file type, lens) is sent — no document text, quotes, filenames, URLs, free-form comments, or IPs are stored. (In the Chrome Web Store console, disclose under **User activity** only if prompted for optional in-extension thumbs-up/down clicks, noting they are anonymous and text-free.)
- Check **User-provided data** is NOT used for advertising, creditworthiness, or sold to third parties (certify all three compliance checkboxes).
