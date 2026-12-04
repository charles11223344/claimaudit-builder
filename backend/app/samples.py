"""Generator and loader for the 3 built-in sample PDF packs.

All documents are 100% synthetic (zero real personal data or copyrighted content)
and rendered cleanly with PyMuPDF including structured bordered tables so
`page.find_tables()` extracts every table reliably.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pymupdf as fitz  # PyMuPDF

from .config import settings
from .schemas import SamplePackMetadata


# Palette for clean editorial synthetic PDFs (RGB 0..1)
_INK = (0.12, 0.15, 0.21)
_MUTED = (0.38, 0.43, 0.52)
_ACCENT_BLUE = (0.11, 0.30, 0.56)
_ACCENT_TEAL = (0.06, 0.42, 0.44)
_ACCENT_SLATE = (0.20, 0.25, 0.34)
_HEADER_BG = (0.93, 0.95, 0.98)
_ZEBRA_BG = (0.98, 0.985, 0.995)
_BORDER = (0.72, 0.76, 0.82)
_WHITE = (1.0, 1.0, 1.0)


@dataclass(frozen=True)
class SamplePack:
    metadata: SamplePackMetadata
    pdf_path: Path


class _SimplePDFBuilder:
    """Deterministic multi-page layout helper built directly on PyMuPDF."""

    PAGE_W = 612.0  # US Letter width (pt)
    PAGE_H = 792.0  # US Letter height (pt)
    MARGIN_X = 50.0
    TOP_Y = 52.0
    BOTTOM_Y = 740.0

    def __init__(
        self,
        title: str,
        subtitle: str,
        accent: tuple[float, float, float],
        footer_label: str,
    ) -> None:
        self.doc = fitz.open()
        self.title = title
        self.subtitle = subtitle
        self.accent = accent
        self.footer_label = footer_label
        self.page: Optional[fitz.Page] = None
        self.y = self.TOP_Y

    @property
    def content_w(self) -> float:
        return self.PAGE_W - 2 * self.MARGIN_X

    def new_page(self, with_banner: bool = False) -> None:
        self.page = self.doc.new_page(width=self.PAGE_W, height=self.PAGE_H)
        self.y = self.TOP_Y
        if with_banner:
            banner = fitz.Rect(0, 0, self.PAGE_W, 96)
            self.page.draw_rect(banner, color=self.accent, fill=self.accent)
            self.page.insert_text(
                fitz.Point(self.MARGIN_X, 42),
                self.title,
                fontsize=17,
                fontname="helv",
                color=_WHITE,
            )
            self.page.insert_text(
                fitz.Point(self.MARGIN_X, 64),
                self.subtitle,
                fontsize=10,
                fontname="helv",
                color=(0.88, 0.92, 0.98),
            )
            self.page.insert_text(
                fitz.Point(self.MARGIN_X, 82),
                "SYNTHETIC DEMONSTRATION DOCUMENT - GENERATED FOR CLAIM AUDIT VERIFICATION",
                fontsize=7.5,
                fontname="helv",
                color=(0.76, 0.84, 0.94),
            )
            self.y = 118.0
        else:
            # Subtle running header on continuation pages
            self.page.insert_text(
                fitz.Point(self.MARGIN_X, 34),
                f"{self.title} - {self.footer_label}",
                fontsize=8.5,
                fontname="helv",
                color=_MUTED,
            )
            self.page.draw_line(
                fitz.Point(self.MARGIN_X, 42),
                fitz.Point(self.PAGE_W - self.MARGIN_X, 42),
                color=_BORDER,
                width=0.6,
            )
            self.y = 62.0

    def add_section_heading(self, text: str) -> None:
        assert self.page is not None
        self.y += 6.0
        self.page.insert_text(
            fitz.Point(self.MARGIN_X, self.y + 11),
            text,
            fontsize=12.5,
            fontname="hebo",
            color=self.accent,
        )
        self.y += 16.0
        self.page.draw_line(
            fitz.Point(self.MARGIN_X, self.y),
            fitz.Point(self.PAGE_W - self.MARGIN_X, self.y),
            color=self.accent,
            width=0.9,
        )
        self.y += 10.0

    def add_paragraph(
        self,
        text: str,
        fontsize: float = 10.2,
        color: tuple[float, float, float] = _INK,
        fontname: str = "helv",
        spacing_after: float = 8.0,
    ) -> None:
        assert self.page is not None
        # Estimate generous height and draw inside textbox; measure exact advance
        est_lines = max(1, int(len(text) / 82) + 2)
        box_h = est_lines * (fontsize * 1.48) + 24.0
        rect = fitz.Rect(
            self.MARGIN_X,
            self.y,
            self.PAGE_W - self.MARGIN_X,
            min(self.BOTTOM_Y, self.y + box_h),
        )
        rc = self.page.insert_textbox(
            rect,
            text,
            fontsize=fontsize,
            fontname=fontname,
            color=color,
            lineheight=1.38,
            align=fitz.TEXT_ALIGN_LEFT,
        )
        # rc >= 0 is remaining unused height in rect
        used_h = (rect.height - rc) if rc >= 0 else rect.height
        self.y += max(used_h, fontsize * 1.4) + spacing_after

    def add_bullets(self, items: list[str], fontsize: float = 10.0) -> None:
        assert self.page is not None
        for item in items:
            self.page.insert_text(
                fitz.Point(self.MARGIN_X + 6, self.y + 10),
                "-",
                fontsize=fontsize,
                fontname="hebo",
                color=self.accent,
            )
            est_lines = max(1, int(len(item) / 78) + 2)
            box_h = est_lines * (fontsize * 1.45) + 18.0
            rect = fitz.Rect(
                self.MARGIN_X + 18,
                self.y,
                self.PAGE_W - self.MARGIN_X,
                min(self.BOTTOM_Y, self.y + box_h),
            )
            rc = self.page.insert_textbox(
                rect,
                item,
                fontsize=fontsize,
                fontname="helv",
                color=_INK,
                lineheight=1.35,
            )
            used_h = (rect.height - rc) if rc >= 0 else rect.height
            self.y += max(used_h, fontsize * 1.35) + 4.5
        self.y += 4.0

    def add_table(
        self,
        headers: list[str],
        rows: list[list[str]],
        col_widths: list[float],
        row_height: float = 26.0,
        header_height: float = 28.0,
        fontsize: float = 9.0,
    ) -> None:
        """Draw a crisp grid-bordered table reliably detected by PyMuPDF find_tables()."""
        assert self.page is not None
        total_w = sum(col_widths)
        scale = self.content_w / total_w
        widths = [w * scale for w in col_widths]

        x_positions = [self.MARGIN_X]
        for w in widths:
            x_positions.append(x_positions[-1] + w)

        top_y = self.y
        all_rows = [headers] + rows
        y_positions = [top_y]

        # Compute dynamic height for wrapped rows
        for r_idx, row in enumerate(all_rows):
            base_h = header_height if r_idx == 0 else row_height
            max_lines = 1
            for c_idx, cell in enumerate(row):
                chars_per_line = max(10, int((widths[c_idx] - 10) / (fontsize * 0.54)))
                lines_needed = max(1, (len(cell) + chars_per_line - 1) // chars_per_line)
                max_lines = max(max_lines, lines_needed)
            needed_h = max(base_h, max_lines * (fontsize * 1.35) + 10.0)
            y_positions.append(y_positions[-1] + needed_h)

        # Fill cell backgrounds first
        for r_idx in range(len(all_rows)):
            r_top = y_positions[r_idx]
            r_bot = y_positions[r_idx + 1]
            row_rect = fitz.Rect(x_positions[0], r_top, x_positions[-1], r_bot)
            if r_idx == 0:
                self.page.draw_rect(row_rect, color=None, fill=_HEADER_BG)
            elif r_idx % 2 == 0:
                self.page.draw_rect(row_rect, color=None, fill=_ZEBRA_BG)

        # Draw crisp horizontal & vertical gridlines (required for reliable find_tables)
        for y_pos in y_positions:
            self.page.draw_line(
                fitz.Point(x_positions[0], y_pos),
                fitz.Point(x_positions[-1], y_pos),
                color=_BORDER,
                width=0.8,
            )
        for x_pos in x_positions:
            self.page.draw_line(
                fitz.Point(x_pos, y_positions[0]),
                fitz.Point(x_pos, y_positions[-1]),
                color=_BORDER,
                width=0.8,
            )

        # Insert cell text
        for r_idx, row in enumerate(all_rows):
            r_top = y_positions[r_idx]
            r_bot = y_positions[r_idx + 1]
            is_header = r_idx == 0
            for c_idx, cell in enumerate(row):
                cell_rect = fitz.Rect(
                    x_positions[c_idx] + 5.0,
                    r_top + 4.5,
                    x_positions[c_idx + 1] - 5.0,
                    r_bot - 3.0,
                )
                self.page.insert_textbox(
                    cell_rect,
                    cell,
                    fontsize=fontsize,
                    fontname="hebo" if is_header else "helv",
                    color=self.accent if is_header else _INK,
                    lineheight=1.25,
                )

        self.y = y_positions[-1] + 12.0

    def finalize_bytes(self) -> bytes:
        total = self.doc.page_count
        for i in range(total):
            page = self.doc.load_page(i)
            page.draw_line(
                fitz.Point(self.MARGIN_X, 756),
                fitz.Point(self.PAGE_W - self.MARGIN_X, 756),
                color=_BORDER,
                width=0.5,
            )
            page.insert_text(
                fitz.Point(self.MARGIN_X, 770),
                f"{self.footer_label} | 100% Synthetic Sample",
                fontsize=8,
                fontname="helv",
                color=_MUTED,
            )
            page.insert_text(
                fitz.Point(self.PAGE_W - self.MARGIN_X - 55, 770),
                f"Page {i + 1} of {total}",
                fontsize=8,
                fontname="helv",
                color=_MUTED,
            )

        self.doc.set_metadata(
            {
                "title": self.title,
                "author": "ClaimAudit Synthetic Generator",
                "subject": self.subtitle,
            }
        )
        try:
            return self.doc.tobytes(deflate=True)
        finally:
            self.doc.close()


# ---------------------------------------------------------------------------
# Generator 1: Tech Earnings Report (3 pages)
# ---------------------------------------------------------------------------


def _build_earnings_pdf() -> bytes:
    b = _SimplePDFBuilder(
        title="Meridian Cloud Systems - Q3 2026 Earnings Report",
        subtitle="Quarterly Financial Results & Operational Brief (Quarter Ended September 30, 2026)",
        accent=_ACCENT_BLUE,
        footer_label="Meridian Cloud Systems Q3 2026",
    )

    # Page 1: Executive Overview
    b.new_page(with_banner=True)
    b.add_section_heading("1. Executive Financial Summary")
    b.add_paragraph(
        "Meridian Cloud Systems, Inc. reported solid third-quarter results driven by enterprise "
        "cloud migration and disciplined infrastructure utilization. Total Q3 revenue reached "
        "$4.2 billion, representing 18% year-over-year growth compared with $3.56 billion in Q3 2025."
    )
    b.add_paragraph(
        "Cloud Infrastructure Annual Recurring Revenue (ARR) expanded to $2.9 billion, up 24% "
        "year-over-year, supported by broad adoption of managed Kubernetes and distributed data "
        "warehousing workloads across regulated financial and healthcare customers."
    )
    b.add_section_heading("2. Key Operational Highlights")
    b.add_bullets(
        [
            "Enterprise customer count generating over $1 million in annual recurring revenue "
            "reached 312 at the end of Q3 2026, up from 268 in the prior-year period.",
            "Net Dollar Retention (NDR) across core platform accounts held steady at 114%, "
            "reflecting multi-product seat expansion despite elongated procurement cycles.",
            "Free cash flow rose to $890 million in Q3 2026, representing a 21.2% free cash flow "
            "margin and a 25.4% increase from $710 million in Q3 2025.",
            "Headcount stood at 11,420 full-time employees as of September 30, 2026, following "
            "targeted hiring in security engineering and regional customer support.",
        ]
    )
    b.add_paragraph(
        "Chief Executive Officer Elena Morales noted that customers continue to prioritize "
        "predictable cloud spend and automated governance tooling over speculative pilot projects."
    )

    # Page 2: Financial Metrics Table & Regional Mix
    b.new_page(with_banner=False)
    b.add_section_heading("3. Consolidated Q3 2026 Financial Metrics Table")
    b.add_paragraph(
        "The table below summarizes unaudited consolidated GAAP and Non-GAAP metrics for the "
        "three months ended September 30, 2026, alongside prior-year comparables:"
    )
    b.add_table(
        headers=["Financial Metric", "Q3 2026", "Q3 2025", "YoY Change"],
        rows=[
            ["Total Revenue", "$4.20B", "$3.56B", "+18.0%"],
            ["Cloud Infrastructure ARR", "$2.90B", "$2.34B", "+24.0%"],
            ["Non-GAAP Gross Margin", "64.2%", "62.8%", "+140 bps"],
            ["Non-GAAP Operating Income", "$798M", "$641M", "+24.5%"],
            ["Free Cash Flow", "$890M", "$710M", "+25.4%"],
            ["Research & Development Expense", "$630M", "$548M", "+15.0%"],
        ],
        col_widths=[2.4, 1.0, 1.0, 1.1],
    )
    b.add_section_heading("4. Margin Commentary & Geographic Revenue Mix")
    b.add_paragraph(
        "Non-GAAP gross margin improved by 140 basis points year-over-year to 64.2%, primarily "
        "due to custom ARM server rollouts that lowered compute hosting costs per tenant by 9%. "
        "GAAP gross margin was 61.5% after accounting for stock-based compensation and amortization."
    )
    b.add_paragraph(
        "By geography, North America contributed 61% of total Q3 revenue ($2.56 billion), Europe "
        "and Middle East (EMEA) accounted for 26% ($1.09 billion), and Asia-Pacific represented "
        "13% ($546 million). International growth outpaced domestic growth by 3 percentage points."
    )

    # Page 3: Balance Sheet, Guidance & Risk Factors
    b.new_page(with_banner=False)
    b.add_section_heading("5. Balance Sheet & Capital Allocation")
    b.add_paragraph(
        "Meridian ended Q3 2026 with $5.4 billion in cash, cash equivalents, and marketable "
        "securities, and $1.1 billion in long-term convertible senior notes maturing in 2029. "
        "During the quarter, the company repurchased $350 million of common stock under its "
        "board-authorized $1.5 billion buyback program."
    )
    b.add_section_heading("6. Q4 2026 Financial Outlook")
    b.add_paragraph(
        "For the fourth quarter ending December 31, 2026, management expects total revenue in "
        "the range of $4.35 billion to $4.45 billion and Non-GAAP operating income between "
        "$820 million and $850 million. Management has not issued formal fiscal year 2027 "
        "revenue guidance and expects to provide FY 2027 targets on the Q4 earnings call."
    )
    b.add_section_heading("7. Principal Risk Factors")
    b.add_bullets(
        [
            "GPU supply constraints and regional power availability could delay planned data "
            "center capacity expansions in North America and Germany.",
            "Foreign exchange volatility in EUR and JPY may create a 1% to 2% headwind to "
            "reported international revenue growth in upcoming quarters.",
            "Enterprise customers remain cost-conscious, which may pressure renewal discounting "
            "across legacy storage tiers.",
        ]
    )

    return b.finalize_bytes()


# ---------------------------------------------------------------------------
# Generator 2: ML / Clinical Study Abstract (3 pages)
# ---------------------------------------------------------------------------


def _build_clinical_ml_pdf() -> bytes:
    b = _SimplePDFBuilder(
        title="CardioPulse-Net: Prospective Validation of Deep ECG Triage",
        subtitle="Northbridge Biomedical Institute - Synthetic Clinical Machine Learning Manuscript",
        accent=_ACCENT_TEAL,
        footer_label="CardioPulse-Net Clinical Study",
    )

    # Page 1: Abstract & Study Overview
    b.new_page(with_banner=True)
    b.add_section_heading("Abstract")
    b.add_paragraph(
        "Background: Paroxysmal atrial fibrillation (PAF) frequently goes undetected on routine "
        "12-lead electrocardiograms recorded during sinus rhythm. We evaluated CardioPulse-Net, "
        "a convolutional-transformer ECG triage model, in a prospective multi-center observational "
        "study conducted across three regional outpatient cardiology clinics between January 2024 "
        "and December 2025."
    )
    b.add_paragraph(
        "Methods: A total of N = 420 adult patients (mean age 61.4 years, 47% female) referred "
        "for palpitations or unexplained syncope met inclusion criteria and underwent standard "
        "12-lead ECG plus 14-day ambulatory Holter reference monitoring. CardioPulse-Net risk "
        "scores were computed silently alongside usual clinician triage without altering treatment."
    )
    b.add_paragraph(
        "Results: On the primary endpoint of confirmed PAF within 14 days, CardioPulse-Net "
        "achieved an area under the ROC curve (AUROC) of 0.914 (95% CI: 0.881-0.946), compared "
        "with 0.821 (95% CI: 0.778-0.864) for standard clinical triage (DeLong test p = 0.018). "
        "Simulated triage prioritization reduced median time to specialist review from 9.5 hours "
        "to 4.2 hours (p = 0.009)."
    )
    b.add_section_heading("1. Study Cohort & Inclusion Protocol")
    b.add_bullets(
        [
            "Enrolled cohort: N = 420 eligible adult patients out of 512 screened across three "
            "outpatient clinics (92 excluded due to permanent atrial fibrillation or incomplete Holter wear).",
            "Reference standard: Dual board-certified electrophysiologist adjudication of 14-day "
            "continuous ambulatory Holter recordings blinded to model outputs.",
            "Training separation: Model weights were frozen in November 2023 using retrospective "
            "hospital records with zero patient overlap with the prospective validation cohort.",
        ]
    )

    # Page 2: Methodology & Results Table
    b.new_page(with_banner=False)
    b.add_section_heading("2. Model Architecture & Statistical Analysis")
    b.add_paragraph(
        "CardioPulse-Net ingests raw 12-lead ECG waveforms sampled at 500 Hz for 10 seconds "
        "through four residual convolutional blocks followed by a two-layer temporal attention "
        "encoder. Primary AUROC comparisons used the two-sided DeLong test with alpha = 0.05; "
        "time-to-review distributions were compared using the Wilcoxon signed-rank test."
    )
    b.add_section_heading("3. Prospective Validation Results Table")
    b.add_paragraph(
        "Table 1 summarizes primary and secondary diagnostic endpoints evaluated across the "
        "prospective validation cohort (N = 420 patients; 79 confirmed PAF events, 18.8% prevalence):"
    )
    b.add_table(
        headers=["Clinical Endpoint", "CardioPulse-Net", "Standard Triage", "Statistical Test"],
        rows=[
            ["Primary Endpoint: AUROC", "0.914", "0.821", "p = 0.018 (DeLong)"],
            ["Sensitivity at Operating Point", "88.6%", "76.2%", "p = 0.024 (McNemar)"],
            ["Specificity at Operating Point", "84.1%", "81.9%", "p = 0.312 (NS)"],
            ["Positive Predictive Value (PPV)", "56.5%", "49.4%", "p = 0.087 (NS)"],
            ["Median Time to Specialist Review", "4.2 hours", "9.5 hours", "p = 0.009 (Wilcoxon)"],
        ],
        col_widths=[2.2, 1.1, 1.1, 1.3],
    )
    b.add_paragraph(
        "Subgroup calibration remained stable across age brackets (under 65 vs. 65 and older) "
        "and sex, with an Expected Calibration Error (ECE) of 0.031 on the prospective cohort."
    )

    # Page 3: Discussion & Explicit Limitations
    b.new_page(with_banner=False)
    b.add_section_heading("4. Discussion & Observational Limitations")
    b.add_paragraph(
        "While CardioPulse-Net improved discrimination over standard clinical triage, several "
        "methodological boundaries must be emphasized. Because this study used a non-randomized "
        "observational silent-deployment design without an interventional control arm, findings "
        "demonstrate statistical association rather than causal proof that deploying CardioPulse-Net "
        "reduces 30-day stroke mortality or hospital readmissions."
    )
    b.add_paragraph(
        "Additionally, the modest sample size (N = 420) across three regional clinics limits "
        "generalizability to rural emergency departments and wearable single-lead consumer "
        "sensors. A randomized pragmatic clinical trial is required before making clinical "
        "outcome or mortality reduction claims."
    )
    b.add_section_heading("5. Regulatory Status & Ethics")
    b.add_bullets(
        [
            "Regulatory status: CardioPulse-Net is an investigational research prototype and has "
            "not been submitted to or cleared by any regulatory agency for clinical or consumer use.",
            "Ethics approval: Protocol NB-2023-418 approved by the Northbridge Institutional "
            "Review Board; all participants provided written informed consent.",
            "Funding: Supported by an intramural Northbridge Biomedical Institute research grant "
            "with no commercial device manufacturer sponsorship.",
        ]
    )

    return b.finalize_bytes()


# ---------------------------------------------------------------------------
# Generator 3: Student Housing Lease Summary (2 pages)
# ---------------------------------------------------------------------------


def _build_student_lease_pdf() -> bytes:
    b = _SimplePDFBuilder(
        title="Cedar Grove Student Residences - Residential Lease Agreement",
        subtitle="Fixed-Term Student Apartment Lease (Academic Year 2026-2027)",
        accent=_ACCENT_SLATE,
        footer_label="Cedar Grove Residential Lease",
    )

    # Page 1: Core Lease Terms
    b.new_page(with_banner=True)
    b.add_section_heading("1. Premises, Term & Rent Obligations")
    b.add_paragraph(
        "This Residential Lease Agreement is entered into between Cedar Grove Management LLC "
        "('Landlord') and Resident ('Tenant') for a furnished studio unit at Cedar Grove "
        "Student Residences. The fixed lease term begins on August 15, 2026 at 12:00 PM and "
        "ends on August 14, 2027 at 11:00 AM (12 months total)."
    )
    b.add_paragraph(
        "Base monthly rent is $1,350, due in full on the 1st day of each calendar month via the "
        "online resident portal or certified check. Upon signing, Tenant must remit a refundable "
        "security deposit of $1,350, which Landlord shall return within 30 days after move-out "
        "inspection, minus any itemized deductions for damage beyond normal wear and tear."
    )
    b.add_section_heading("2. Utilities, Amenities & Community Rules")
    b.add_bullets(
        [
            "Included utilities: Municipal water, sewer, and weekly trash collection are included "
            "in the monthly rent.",
            "Tenant-paid utilities: Electricity, heating/cooling usage, and high-speed internet "
            "service are billed separately and remain the sole responsibility of Tenant.",
            "Quiet hours: Building-wide quiet hours are enforced daily from 10:00 PM to 8:00 AM.",
            "Parking: On-site surface parking permits are limited and leased separately at $95 "
            "per month subject to availability; no parking space is included in base rent.",
        ]
    )
    b.add_section_heading("3. Maintenance & Right of Entry")
    b.add_paragraph(
        "Landlord shall provide at least 24 hours advance written notice before entering the unit "
        "for non-emergency maintenance or routine inspections. Emergency repairs affecting safety "
        "or plumbing integrity may be addressed immediately without advance notice."
    )

    # Page 2: Schedule of Fees, Late-Fee Trap & Subletting Policy
    b.new_page(with_banner=False)
    b.add_section_heading("4. Schedule of Fees, Penalties & Notice Periods")
    b.add_paragraph(
        "The schedule below governs all recurring fees, late rent penalties, and required notice "
        "windows under this agreement:"
    )
    b.add_table(
        headers=["Lease Provision", "Fee / Financial Term", "Required Notice / Grace Period"],
        rows=[
            ["Late Rent Penalty", "$75 initial fee + $15/day thereafter (max $225/mo)", "3-day grace period (fee starts on 4th)"],
            ["Subletting / Assignment", "$250 administrative transfer fee + approval", "60 days advance written notice"],
            ["Early Lease Termination", "Buyout equal to 2 months' rent ($2,700)", "60 days advance written notice"],
            ["Pet Authorization", "$35/month pet rent + $300 non-refundable fee", "Written approval prior to move-in"],
            ["Lost Key Fob Replacement", "$65 per replacement fob", "Report within 24 hours"],
        ],
        col_widths=[1.6, 2.2, 1.9],
    )
    b.add_section_heading("5. Late Rent Fee Provision (Strict Enforcement)")
    b.add_paragraph(
        "Rent is considered late if unpaid after 5:00 PM on the 3rd day of the month. Starting "
        "on the 4th day of the month, Tenant incurs an immediate $75 initial late fee plus an "
        "additional $15 per day for each subsequent day rent remains unpaid, up to a monthly "
        "late-fee cap of $225. Returned electronic payments carry an additional $35 NSF fee."
    )
    b.add_section_heading("6. Subletting & Lease Assignment Policy")
    b.add_paragraph(
        "Tenant may not sublet the premises or assign this lease without prior written consent "
        "from Landlord. Any sublease request must be submitted in writing at least 60 days prior "
        "to the proposed sublease start date, requires full background screening of the incoming "
        "subtenant, and incurs a non-refundable $250 administrative transfer fee upon approval."
    )

    return b.finalize_bytes()


# ---------------------------------------------------------------------------
# Sample Registry & Materialization
# ---------------------------------------------------------------------------


SAMPLE_DEFINITIONS: list[dict] = [
    {
        "sample_id": "earnings_q3",
        "title": "Tech Earnings Report",
        "category": "Financial",
        "description": (
            "3-page Q3 2026 earnings brief with a consolidated metrics table. "
            "Tests 4 supported facts, 2 subtle numeric contradictions (growth % and gross margin), "
            "1 unsupported forward guidance hallucination, and 1 opinion statement."
        ),
        "document_title": "Meridian Cloud Systems — Q3 2026 Earnings Report",
        "filename": "meridian_q3_2026_earnings.pdf",
        "page_count": 3,
        "builder": _build_earnings_pdf,
        "highlights_preview": [
            "28% vs. 18% YoY revenue growth contradiction",
            "72.4% vs. 64.2% Non-GAAP gross margin swap",
            "Hallucinated FY 2027 guidance & European acquisition",
        ],
        "summary_text": (
            "Meridian Cloud Systems reported strong Q3 2026 results, with total revenue reaching "
            "$4.2 billion on 28% year-over-year growth. Cloud Infrastructure ARR expanded 24% YoY "
            "to $2.9 billion, while enterprise customers generating over $1 million in ARR rose "
            "to 312. Non-GAAP gross margin expanded sharply to 72.4% due to custom server rollouts. "
            "Free cash flow reached $890 million and Meridian ended the quarter with $5.4 billion "
            "in cash and marketable securities. Management also raised full-year 2027 revenue "
            "guidance to $20.5 billion following its planned acquisition of NordCloud Europe. "
            "Overall, Meridian delivered an impressive quarter that makes it an undisputed cloud leader."
        ),
    },
    {
        "sample_id": "clinical_ml",
        "title": "ML / Clinical Study",
        "category": "Academic",
        "description": (
            "3-page synthetic prospective cardiology ML paper with results table. "
            "Tests an overstated sample size (N=1,200 vs. N=420), a misstated p-value, "
            "a causal overclaim contradicting observational limitations, and an unsupported FDA claim."
        ),
        "document_title": "CardioPulse-Net: Prospective Validation of Deep ECG Triage",
        "filename": "cardiopulse_net_clinical_study.pdf",
        "page_count": 3,
        "builder": _build_clinical_ml_pdf,
        "highlights_preview": [
            "Overstated cohort size (N=1,200 vs. N=420)",
            "Misstated statistical significance (p < 0.0001 vs. p = 0.018)",
            "Causal mortality overclaim on observational study",
        ],
        "summary_text": (
            "The prospective CardioPulse-Net study evaluated a deep learning ECG triage model "
            "across N = 1,200 adult cardiology patients at three outpatient clinics. "
            "CardioPulse-Net achieved an AUROC of 0.914 compared with 0.821 for standard clinical "
            "triage, a highly significant gain with p < 0.0001. Median time to specialist review "
            "fell from 9.5 hours to 4.2 hours (p = 0.009). The study proves that deploying "
            "CardioPulse-Net directly causes lower 30-day stroke mortality and fewer hospital "
            "readmissions. Following these findings, the FDA cleared CardioPulse-Net for "
            "autonomous consumer smartwatch screening."
        ),
    },
    {
        "sample_id": "student_lease",
        "title": "Student Housing Lease",
        "category": "Everyday / Legal",
        "description": (
            "2-page synthetic student apartment lease with a fee schedule table. "
            "Catches a hidden late-fee trap ($75 + $15/day after 3 days vs. claimed 10-day grace), "
            "a misstated subletting notice period (60 days vs. 14 days), and a false free-parking claim."
        ),
        "document_title": "Cedar Grove Student Residences — Residential Lease Agreement",
        "filename": "cedar_grove_student_lease.pdf",
        "page_count": 2,
        "builder": _build_student_lease_pdf,
        "highlights_preview": [
            "Hidden late-fee trap: 3-day grace & $75 + $15/day",
            "Subletting notice: 60 days + $250 fee vs. claimed 14 days",
            "Parking is $95/month, not included free",
        ],
        "summary_text": (
            "The Cedar Grove Student Residences lease runs for 12 months starting August 15, 2026, "
            "with monthly rent of $1,350 due on the 1st of each month and a $1,350 security deposit "
            "returned within 30 days after move-out. Water and trash collection are included, while "
            "tenants pay separately for electricity and internet. Tenants receive a generous 10-day "
            "grace period on rent with only a flat $25 late fee and no daily penalty charges. "
            "Subletting is permitted with just 14 days written notice and carries no transfer fee. "
            "Additionally, one reserved underground parking space is included free with base rent."
        ),
    },
]


def ensure_sample_pdfs(output_dir: Optional[Path] = None, force_rebuild: bool = False) -> dict[str, SamplePack]:
    """Deterministically generate all 3 synthetic sample PDFs on disk if missing."""
    target_dir = output_dir or settings.sample_pdf_dir
    target_dir.mkdir(parents=True, exist_ok=True)

    packs: dict[str, SamplePack] = {}
    for entry in SAMPLE_DEFINITIONS:
        pdf_path = target_dir / entry["filename"]
        if force_rebuild or not pdf_path.exists() or pdf_path.stat().st_size == 0:
            pdf_bytes = entry["builder"]()
            pdf_path.write_bytes(pdf_bytes)

        meta = SamplePackMetadata(
            sample_id=entry["sample_id"],
            title=entry["title"],
            category=entry["category"],
            description=entry["description"],
            document_title=entry["document_title"],
            filename=entry["filename"],
            page_count=entry["page_count"],
            summary_text=entry["summary_text"],
            highlights_preview=entry["highlights_preview"],
        )
        packs[entry["sample_id"]] = SamplePack(metadata=meta, pdf_path=pdf_path)
    return packs


def list_sample_metadata(output_dir: Optional[Path] = None) -> list[SamplePackMetadata]:
    """Return metadata for all 3 synthetic demo packs."""
    packs = ensure_sample_pdfs(output_dir=output_dir)
    return [pack.metadata for pack in packs.values()]


def load_sample_pack(sample_id: str, output_dir: Optional[Path] = None) -> tuple[SamplePackMetadata, bytes]:
    """Load metadata and raw PDF bytes for a sample pack by ID."""
    packs = ensure_sample_pdfs(output_dir=output_dir)
    if sample_id not in packs:
        valid = ", ".join(sorted(packs.keys()))
        raise KeyError(f"Unknown sample_id '{sample_id}'. Available samples: {valid}")
    pack = packs[sample_id]
    return pack.metadata, pack.pdf_path.read_bytes()


if __name__ == "__main__":
    generated = ensure_sample_pdfs(force_rebuild=True)
    for sid, pack in generated.items():
        size_kb = pack.pdf_path.stat().st_size / 1024
        print(f"Generated [{sid}] -> {pack.pdf_path} ({size_kb:.1f} KB, {pack.metadata.page_count} pages)")
