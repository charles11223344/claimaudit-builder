/**
 * French (fr) and Spanish (es) UI translations keyed by exact English source strings,
 * plus dynamic pattern translators for interpolated counters, page labels, and tooltips.
 * English ("en") is always the default fallback locale.
 */

export type ExtraLocale = "fr" | "es";

export const FR_TRANSLATIONS: Record<string, string> = {
  // Header & Language Switcher
  "Switch interface to Chinese": "Changer la langue de l'interface",
  "Switch interface language": "Changer la langue de l'interface",
  "Language": "Langue",
  "Upload": "Importer",

  // Hero & Landing
  "PDF · Word · Photo · Web URL · Paste text": "PDF · Word · Photo · URL web · Texte collé",
  "Verify AI summaries": "Vérifiez les résumés IA",
  "against source PDFs.": "face aux PDF sources.",
  "Voice input language": "Langue de saisie vocale",
  "Check every claim, spot altered numbers, catch hidden contract penalties, and export an annotated PDF.":
    "Vérifiez chaque affirmation, repérez les chiffres modifiés, détectez les pénalités cachées et exportez un PDF annoté.",
  "Audits factual claims in AI summaries — numbers, quotes, dates, policy & contract terms (earnings reports, papers, leases; not insurance claims).":
    "Vérifie les affirmations factuelles des résumés IA — chiffres, citations, dates et clauses contractuelles (rapports financiers, études, baux ; pas les sinistres d'assurance).",
  "Upload Document": "Importer un document",
  "Or": "Ou",
  "paste text": "coller du texte",
  "Compare v1 vs v2": "Comparer v1 vs v2",
  "Compare two AI summaries": "Comparer deux résumés IA",
  "Try a sample document": "Essayer un document exemple",
  "Instant · Zero sign-in": "Instantané · Sans inscription",
  "Recent on this device": "Récents sur cet appareil",
  "Clear": "Effacer",

  // Audit Workspace & Footer
  "No matching claims.": "Aucune affirmation correspondante.",
  "Show all": "Tout afficher",
  "100% Local Private": "100 % local et privé",
  "PDFs & camera photos · OCR ready": "PDF et photos · OCR prêt",
  "PDFs & camera photos · Vision OCR": "PDF et photos · Vision OCR",
  "Custom API key": "Clé API personnalisée",
  "Demo mode": "Mode démo",
  "Live AI": "IA en direct",
  " · Unlimited pass": " · Accès illimité",
  "Install app": "Installer l'app",
  "Privacy": "Confidentialité",
  "Limitations": "Limites",
  "Close": "Fermer",
  "Embedded text and vector tables are parsed natively; scanned PDFs fall back to Tesseract OCR when available (included in Docker).":
    "Le texte intégré et les tableaux vectoriels sont analysés nativement ; les PDF scannés utilisent Tesseract OCR lorsqu'il est disponible (inclus dans Docker).",
  "Multi-page cross-table arithmetic should still receive human review.":
    "Les calculs multi-pages entre plusieurs tableaux doivent toujours faire l'objet d'une relecture humaine.",
  "Quotes, omissions, and Trust Scores are verified deterministically in Python; semantic nuance depends on the configured LLM.":
    "Les citations, omissions et scores de confiance sont vérifiés de façon déterministe en Python ; les nuances sémantiques dépendent du LLM configuré.",

  // Ask & Verify
  "Ask & Verify": "Interroger et vérifier",
  "Every quote checked in Python": "Chaque citation vérifiée en Python",
  "Ask a question about this document…": "Posez une question sur ce document…",

  // Battle View
  "Winner": "Vainqueur",
  "Tie": "Égalité",
  "Supported": "Confirmé",
  "Contradicted": "Contredit",
  "Omitted": "Omis",
  "Unsupported": "Non étayé",
  "Opinion": "Opinion",
  "All verifiable claims grounded with zero omissions.":
    "Toutes les affirmations vérifiables sont ancrées dans la source, sans aucune omission.",
  "Partial": "Partiel",
  "Open full PDF highlight audit": "Ouvrir l'audit PDF complet avec surlignage",
  "Home": "Accueil",
  "AI Summary Battle": "Duel de résumés IA",
  "Run another battle": "Lancer un autre duel",
  "Hide doc title": "Masquer le titre",
  "Download Battle Card (.png)": "Télécharger la carte (.png)",

  // Claim Card
  "Unverified citation": "Citation non vérifiée",
  "Not scored": "Non noté",
  "No source match": "Aucune correspondance",

  // Compare View
  "Could not export PDF diff report.": "Impossible d'exporter le rapport PDF des différences.",
  "All": "Tout",
  "High risk": "Risque élevé",
  "Numeric": "Chiffres",
  "Added": "Ajouté",
  "Removed": "Supprimé",
  "Modified": "Modifié",
  "Version Diff": "Comparaison de versions",
  "Compare other files": "Comparer d'autres fichiers",
  "Download PDF diff report": "Télécharger le rapport PDF",
  "Download Markdown diff report": "Télécharger le rapport Markdown",
  "Download JSON diff data": "Télécharger les données JSON",
  "Draft email": "Rédiger un e-mail",
  "No matching differences found.": "Aucune différence correspondante trouvée.",
  "HIGH": "ÉLEVÉ",
  "Original (v1)": "Original (v1)",
  "Revised (v2)": "Révisé (v2)",
  "v1 Original": "v1 Original",
  "Not present in original version.": "Absent de la version originale.",
  "v2 Revised": "v2 Révisé",
  "Removed in revised version.": "Supprimé dans la version révisée.",

  // Corrected Summary Modal
  "Verified Summary": "Résumé vérifié",
  "Clean": "Propre",
  "Diff": "Différences",
  "Rewriting strictly from verified source evidence…":
    "Réécriture stricte à partir des preuves sources vérifiées…",
  "Re-auditing…": "Nouvelle vérification…",
  "Re-audit again": "Vérifier à nouveau",
  "Re-audit brief": "Revérifier le résumé",
  "Copied": "Copié",
  "Copy verified brief": "Copier le résumé vérifié",
  "Changes applied": "Modifications appliquées",

  // Email Draft Modal
  "Negotiation & Clarification Email": "E-mail de négociation et clarification",
  "Polite": "Courtois",
  "Firm / Formal": "Ferme / Formel",
  "Other": "Autre",
  "High risk only": "Risque élevé uniquement",
  "Source quotes": "Citations sources",
  "Subject": "Objet",
  "Body": "Message",
  "Review citations and replace [Name] before sending.":
    "Vérifiez les citations et remplacez [Nom] avant l'envoi.",
  "Open in Mail": "Ouvrir dans Mail",
  "Copy email": "Copier l'e-mail",

  // Evidence Viewer
  " · text match": " · correspondance texte",

  // Feedback Bar
  "Session expired": "Session expirée",
  "Couldn't save": "Échec de l'enregistrement",
  "Label saved · no text stored": "Étiquette enregistrée · aucun texte conservé",
  "Flagged": "Signalé",
  "Issue": "Problème",
  "Accurate?": "Exact ?",
  "Flag": "Signaler",
  "What was wrong? (Anonymous label · no text saved)":
    "Quel était le problème ? (Étiquette anonyme · aucun texte enregistré)",
  "Should be:": "Devrait être :",
  "Wrong verdict": "Verdict erroné",
  "Numbers misread": "Chiffres mal lus",
  "Wrong page": "Mauvaise page",
  "Already in summary": "Déjà dans le résumé",
  "Not important": "Peu important",

  // Sample Selector
  "Auditing…": "Vérification…",
  "Try demo": "Essayer la démo",
  "Q3 report with subtle growth and gross margin swaps.":
    "Rapport T3 contenant des inversions subtiles de croissance et de marge brute.",
  "Cardiology study with overstated sample size and p-value.":
    "Étude de cardiologie avec taille d'échantillon et valeur p surestimées.",
  "Apartment lease hiding a $2,700 buyout and late-fee trap.":
    "Bail étudiant dissimulant une pénalité de résiliation de 2 700 $ et des frais de retard.",

  // Score Header
  "Low extractable text detected — try a sharper, well-lit photo or a higher-resolution scan.":
    "Peu de texte extractible détecté — essayez une photo plus nette et mieux éclairée ou un scan en plus haute résolution.",
  "Trust Score Formula": "Formule du score de confiance",
  "Hide summary": "Masquer le résumé",
  "View summary": "Voir le résumé",
  "Fix summary": "Corriger le résumé",
  "Download 1200×630 shareable verification card PNG (no raw body text)":
    "Télécharger une carte PNG 1200×630 à partager (sans texte source sensible)",
  "Share card": "Carte PNG",
  "Back to Audit": "Retour à l'audit",
  "Ask PDF": "Interroger le PDF",

  // Lenses
  "General": "Général",
  "Legal & Lease": "Juridique et bail",
  "Financial": "Financier",
  "Research": "Recherche",
  "Balanced claim & risk verification": "Vérification équilibrée des faits et des risques",
  "Deposits, fee hikes, buyouts, arbitration":
    "Dépôts, hausses de frais, résiliation, arbitrage",
  "GAAP vs Non-GAAP, debt, margins, FX": "GAAP vs non-GAAP, dette, marges, change",
  "Sample size, p-values, PPV, limitations":
    "Taille d'échantillon, valeurs p, VPP, limites",

  // Upload Panel
  "Paste both Summary A and Summary B (at least 10 characters each), or run the 1-click demo battle.":
    "Collez les résumés A et B (au moins 10 caractères chacun), ou lancez le duel démo en un clic.",
  "Choose a source PDF/DOCX or a sample document.":
    "Choisissez un fichier source PDF/DOCX ou un document exemple.",
  "Please choose a PDF/Word file or take a photo of your document.":
    "Veuillez choisir un fichier PDF/Word ou prendre votre document en photo.",
  "Please paste at least 20 characters of source text.":
    "Veuillez coller au moins 20 caractères de texte source.",
  "Enter a valid public webpage or PDF link starting with https://.":
    "Saisissez un lien web public ou PDF valide commençant par https://.",
  "Please choose a sample PDF.": "Veuillez choisir un PDF exemple.",
  "Compare Versions": "Comparer deux versions",
  "Audit Web Page": "Vérifier une page web",
  "Audit Pasted Text": "Vérifier un texte collé",
  "Audit Document": "Vérifier un document",
  "File": "Fichier",
  "Text": "Texte",
  "URL": "URL",
  "Compare": "Comparer",
  "Battle": "Duel",
  "Sample": "Exemple",
  "Click to change": "Cliquer pour changer",
  "Drop PDF, Word, or photos, or ": "Déposez un PDF, Word ou des photos, ou ",
  "browse": "parcourir",
  "Pages (optional)": "Pages (facultatif)",
  "Take photo of paper document": "Photographier un document papier",
  "Document title (optional)": "Titre du document (facultatif)",
  "Paste the original email, contract clause, policy, or article text here…":
    "Collez ici le texte original de l'e-mail, de la clause, de la politique ou de l'article…",
  "Rendered into a searchable PDF with highlights & annotations.":
    "Converti en PDF consultable avec surlignages et annotations.",
  "Local Privacy / Offline mode is active — outbound URL fetching is disabled so no network requests leave your machine.":
    "Le mode privé local / hors ligne est actif — la récupération d'URL externes est désactivée afin qu'aucune requête ne quitte votre appareil.",
  "Converts public Terms of Service, Privacy Policies, articles, or direct .pdf links into a highlightable PDF.":
    "Convertit les conditions d'utilisation, politiques de confidentialité, articles publics ou liens .pdf directs en PDF surlignable.",
  "Original · v1": "Original · v1",
  "Choose PDF, .docx, or photo…": "Choisir un PDF, .docx ou une photo…",
  "Revised · v2": "Révisé · v2",
  "Try Lease 2026 → 2027 Renewal demo":
    "Essayer la démo de renouvellement de bail 2026 → 2027",
  "Spot fee hikes, shortened grace periods, removed protections, and newly added clauses—with verified page highlights on both versions.":
    "Repérez les hausses de frais, délais raccourcis, protections retirées et clauses ajoutées — avec surlignage vérifié sur les deux versions.",
  "Upload source PDF / .docx (or use sample below)":
    "Importer le PDF / .docx source (ou utiliser un exemple ci-dessous)",
  "Sample:": "Exemple :",
  "Paste AI Summary A here…": "Collez le résumé IA A ici…",
  "Paste AI Summary B here…": "Collez le résumé IA B ici…",
  "Try Loose AI (25) vs. Grounded AI (100) demo":
    "Essayer la démo IA approximative (25) vs IA rigoureuse (100)",
  "Audit Lens": "Angle d'analyse",
  "Summary Source": "Source du résumé",
  "Audit Pasted Summary": "Vérifier un résumé collé",
  "Auto-Summarize & Audit": "Résumer et vérifier automatiquement",
  "Summary Text": "Texte du résumé",
  "Optional": "Facultatif",
  "Optional — paste an AI summary to verify, or leave blank to auto-summarize and audit the document…":
    "Facultatif — collez un résumé IA à vérifier, ou laissez vide pour résumer et vérifier automatiquement…",
  "ClaimAudit will generate a concise summary from your document first, then verify each claim and scan for omitted clauses.":
    "ClaimAudit générera d'abord un résumé concis de votre document, puis vérifiera chaque affirmation et recherchera les clauses omises.",
  "Quick pick:": "Sélection rapide :",
  "Cancel": "Annuler",
  "Optimizing…": "Optimisation…",
  "Comparing…": "Comparaison…",
  "Scoring both…": "Évaluation des deux…",
  "Start AI Battle": "Lancer le duel IA",
  "Run Audit": "Lancer l'audit",

  // Proof-first hero, plain-language verdicts, single-number re-verify
  "against the source.": "face à la source.",
  "See every altered number, unsupported claim, and omitted clause — anchored directly to the original page in your earnings report, paper, or contract.":
    "Repérez chaque chiffre modifié, affirmation non étayée et clause omise — ancrés directement sur la page d'origine de votre rapport, étude ou contrat.",
  "Try the 28% vs. 18% demo": "Essayer la démo 28 % vs 18 %",
  "Audit my document": "Vérifier mon document",
  "Paste link or text": "Coller un lien ou du texte",
  "Meridian Q3 2026 Earnings": "Résultats T3 2026 de Meridian",
  "Page 1 verified": "Page 1 vérifiée",
  "AI summary": "Résumé IA",
  "Source, page 1": "Source, page 1",
  "YoY revenue growth": "Croissance annuelle du chiffre d'affaires",
  "Verified verbatim": "Vérifié mot pour mot",
  "Page 1 · Verbatim PDF excerpt": "Page 1 · Extrait PDF mot pour mot",
  "2 Contradicted": "2 contredites",
  "3 Missing from summary": "3 absentes du résumé",
  "1 No evidence found": "1 sans preuve trouvée",
  "Sample result · Click to run & edit 28% → 18%":
    "Résultat d'exemple · Cliquez pour lancer et modifier 28 % → 18 %",
  "Open live": "Ouvrir en direct",
  "Contradicted → Supported": "Contredit → Confirmé",
  "No evidence found": "Aucune preuve trouvée",
  "Needs manual review": "Relecture manuelle requise",
  "Missing from summary": "Absent du résumé",
  "In the source, missing from summary": "Dans la source, absent du résumé",
  "Change 28% → 18% & re-verify": "Remplacer 28 % → 18 % et revérifier",
  "Reset to 28%": "Revenir à 28 %",
  "Tap any issue card to expand its highlighted source page inline.":
    "Touchez une carte pour afficher en dessous la page source surlignée.",
  "Weighted index · not a probability": "Indice pondéré · pas une probabilité",
  "All checked claims match the source": "Toutes les affirmations vérifiées correspondent à la source",
  "Click any item to jump straight to the source page":
    "Cliquez sur un élément pour accéder directement à la page source",
  "Share report": "Partager le rapport",
  "Before you create a link": "Avant de créer un lien",
  "Where your data goes:": "Où vont vos données :",
  "Not found in this document — this means no supporting quote was located, not necessarily that it is false.":
    "Introuvable dans ce document — aucune citation à l'appui n'a été localisée, ce qui ne signifie pas forcément que l'affirmation soit fausse.",
  "Extraction or citation anchoring was uncertain — check this passage directly on the source page.":
    "L'extraction ou l'ancrage de la citation est incertain — vérifiez ce passage directement sur la page source.",
  "Weighted summary index — not an accuracy percentage or probability that the text is true.":
    "Indice de synthèse pondéré — ce n'est ni un pourcentage d'exactitude ni la probabilité que le texte soit vrai.",
  "Offline privacy mode is enabled: document text stays on this machine, outbound URL fetching is disabled, and session cache expires automatically after 60 minutes.":
    "Mode confidentialité hors ligne activé : le texte reste sur cette machine, la récupération d'URL externes est désactivée et le cache de session expire après 60 minutes.",
  "Extracted document text and summary are sent to our server-side verification model solely to check your claims (or to your own endpoint if BYOK is set). No login or permanent document database — session files stay in temporary cache for up to 60 minutes (for follow-ups & annotated PDF export), then expire automatically.":
    "Le texte extrait et le résumé sont envoyés au modèle de vérification côté serveur uniquement pour contrôler vos affirmations (ou à votre propre point d'accès si BYOK est configuré). Pas de connexion ni de base documentaire permanente — les fichiers de session restent en cache temporaire jusqu'à 60 minutes (questions de suivi et export PDF annoté), puis expirent automatiquement.",
  "Contradicted by source": "Contredit par la source",
  "Citation unverified · Needs review": "Citation non vérifiée · Relecture requise",
  "Only that one number changed — the other issues (72.4% margin, missing evidence, and omissions) stayed intact.":
    "Seul ce chiffre a été modifié — les autres points (marge de 72,4 %, manque de preuves et omissions) sont restés inchangés.",
  "Could not re-verify the edited claim. If the 60-minute cache expired, re-run the demo.":
    "Impossible de revérifier l'affirmation modifiée. Si le cache de 60 minutes a expiré, relancez la démo.",
  "Could not reset the demo summary.": "Impossible de réinitialiser le résumé d'exemple.",
  "Low extractable text detected — scanned or table text may be incomplete. Items marked 'Needs manual review' should be checked directly against the page rather than relying on the overall score.":
    "Peu de texte extractible détecté — le texte scanné ou des tableaux peut être incomplet. Les points marqués « Relecture manuelle requise » doivent être vérifiés directement sur la page plutôt qu'à partir du score global.",
  "OCR was used to extract text from this scan or photo — double-check critical figures directly on the highlighted page.":
    "L'OCR a été utilisé pour extraire le texte de ce scan ou de cette photo — revérifiez les chiffres clés directement sur la page surlignée.",
  "Generate a read-only shareable report link or export annotated Markdown/PDF":
    "Générer un lien de rapport public en lecture seule ou exporter en Markdown/PDF annoté",
  "Share & Export Audit Report": "Partager et exporter le rapport d'audit",
  "Create Read-Only Public Report Link": "Créer un lien public en lecture seule",
  "Include highlighted evidence screenshots": "Inclure les captures de preuves surlignées",
  "Uncheck to share only Pass/Fail verdicts, page anchors, and short verbatim quotes.":
    "Décochez pour ne partager que les verdicts, numéros de page et courtes citations mot pour mot.",
  "Link expires after": "Expiration du lien",
  "Publishing read-only report…": "Publication du rapport en lecture seule…",
  "Generate shareable link": "Générer le lien partageable",
  "Read-only report link ready": "Lien en lecture seule prêt",
  "Expires": "Expire le",
  "Open read-only report": "Ouvrir le rapport en lecture seule",
  "Revoke link": "Révoquer le lien",
  "Or export portable proof files": "Ou exporter les preuves",
  "Annotated PDF": "PDF annoté",
  "Copy Markdown": "Copier le Markdown",
  "Markdown copied": "Markdown copié",
  "Download .md": "Télécharger .md",
  "Download .json": "Télécharger .json",
  "Read-Only Report": "Rapport en lecture seule",
  "Needs review": "À relire",
  "Benchmarks": "Benchmarks",
  "Demo": "Démo",
  "Ask by voice or text: “Did Microsoft cloud grow 35%?”":
    "Parlez ou écrivez : « Le cloud de Microsoft a-t-il crû de 35 % ? »",
  "Listening… keep speaking freely, then click Search":
    "Écoute… parlez librement puis cliquez sur Vérifier",
  "Listening… finish speaking, then press Send":
    "Écoute… terminez puis cliquez sur Envoyer",
  "Stop recording (keeps text so you can edit)":
    "Arrêter l'enregistrement (garde le texte pour modification)",
  "Recording continues across pauses — click the red mic to pause/edit, or click Search when ready.":
    "L'écoute continue pendant les pauses — cliquez sur le micro rouge pour modifier, ou sur Vérifier une fois prêt.",
  "Stop recording": "Arrêter l'enregistrement",
  "Speak claim to search & verify": "Dicter une affirmation à rechercher et vérifier",
  "Speak question": "Poser la question à la voix",
  "Search": "Vérifier",
  "Auto-resolved source:": "Source officielle trouvée :",
  "Open original": "Ouvrir l'original",
};

export const ES_TRANSLATIONS: Record<string, string> = {
  // Header & Language Switcher
  "Switch interface to Chinese": "Cambiar idioma de la interfaz",
  "Switch interface language": "Cambiar idioma de la interfaz",
  "Language": "Idioma",
  "Upload": "Subir",

  // Hero & Landing
  "PDF · Word · Photo · Web URL · Paste text": "PDF · Word · Foto · URL web · Pegar texto",
  "Verify AI summaries": "Verifica resúmenes de IA",
  "against source PDFs.": "frente a los PDF originales.",
  "Voice input language": "Idioma de entrada por voz",
  "Check every claim, spot altered numbers, catch hidden contract penalties, and export an annotated PDF.":
    "Comprueba cada afirmación, detecta cifras alteradas, descubre penalizaciones ocultas y exporta un PDF anotado.",
  "Audits factual claims in AI summaries — numbers, quotes, dates, policy & contract terms (earnings reports, papers, leases; not insurance claims).":
    "Audita afirmaciones factuales en resúmenes de IA — cifras, citas, fechas y cláusulas contractuales (informes, estudios, contratos; no reclamaciones de seguros).",
  "Upload Document": "Subir documento",
  "Or": "O",
  "paste text": "pegar texto",
  "Compare v1 vs v2": "Comparar v1 vs v2",
  "Compare two AI summaries": "Comparar dos resúmenes de IA",
  "Try a sample document": "Prueba un documento de ejemplo",
  "Instant · Zero sign-in": "Al instante · Sin registro",
  "Recent on this device": "Recientes en este dispositivo",
  "Clear": "Borrar",

  // Audit Workspace & Footer
  "No matching claims.": "No hay afirmaciones coincidentes.",
  "Show all": "Mostrar todo",
  "100% Local Private": "100 % local y privado",
  "PDFs & camera photos · OCR ready": "PDF y fotos · OCR listo",
  "PDFs & camera photos · Vision OCR": "PDF y fotos · Vision OCR",
  "Custom API key": "Clave API propia",
  "Demo mode": "Modo demo",
  "Live AI": "IA en vivo",
  " · Unlimited pass": " · Pase ilimitado",
  "Install app": "Instalar app",
  "Privacy": "Privacidad",
  "Limitations": "Limitaciones",
  "Close": "Cerrar",
  "Embedded text and vector tables are parsed natively; scanned PDFs fall back to Tesseract OCR when available (included in Docker).":
    "El texto incrustado y las tablas vectoriales se analizan de forma nativa; los PDF escaneados usan Tesseract OCR cuando está disponible (incluido en Docker).",
  "Multi-page cross-table arithmetic should still receive human review.":
    "Los cálculos entre tablas en varias páginas deben seguir revisándose manualmente.",
  "Quotes, omissions, and Trust Scores are verified deterministically in Python; semantic nuance depends on the configured LLM.":
    "Las citas, omisiones y el índice de confianza se verifican de forma determinista en Python; los matices semánticos dependen del LLM configurado.",

  // Ask & Verify
  "Ask & Verify": "Preguntar y verificar",
  "Every quote checked in Python": "Cada cita verificada en Python",
  "Ask a question about this document…": "Haz una pregunta sobre este documento…",

  // Battle View
  "Winner": "Ganador",
  "Tie": "Empate",
  "Supported": "Respaldado",
  "Contradicted": "Contradicho",
  "Omitted": "Omitido",
  "Unsupported": "Sin respaldo",
  "Opinion": "Opinión",
  "All verifiable claims grounded with zero omissions.":
    "Todas las afirmaciones verificables están respaldadas y sin omisiones.",
  "Partial": "Parcial",
  "Open full PDF highlight audit": "Abrir auditoría PDF completa con resaltados",
  "Home": "Inicio",
  "AI Summary Battle": "Duelo de resúmenes IA",
  "Run another battle": "Iniciar otro duelo",
  "Hide doc title": "Ocultar título",
  "Download Battle Card (.png)": "Descargar tarjeta (.png)",

  // Claim Card
  "Unverified citation": "Cita no verificada",
  "Not scored": "Sin puntuación",
  "No source match": "Sin coincidencia",

  // Compare View
  "Could not export PDF diff report.": "No se pudo exportar el informe PDF de cambios.",
  "All": "Todo",
  "High risk": "Alto riesgo",
  "Numeric": "Numérico",
  "Added": "Añadido",
  "Removed": "Eliminado",
  "Modified": "Modificado",
  "Version Diff": "Comparación de versiones",
  "Compare other files": "Comparar otros archivos",
  "Download PDF diff report": "Descargar informe PDF de cambios",
  "Download Markdown diff report": "Descargar informe Markdown",
  "Download JSON diff data": "Descargar datos JSON",
  "Draft email": "Redactar correo",
  "No matching differences found.": "No se encontraron diferencias coincidentes.",
  "HIGH": "ALTO",
  "Original (v1)": "Original (v1)",
  "Revised (v2)": "Revisado (v2)",
  "v1 Original": "v1 Original",
  "Not present in original version.": "No aparece en la versión original.",
  "v2 Revised": "v2 Revisado",
  "Removed in revised version.": "Eliminado en la versión revisada.",

  // Corrected Summary Modal
  "Verified Summary": "Resumen verificado",
  "Clean": "Limpio",
  "Diff": "Cambios",
  "Rewriting strictly from verified source evidence…":
    "Reescribiendo estrictamente a partir de evidencia verificada…",
  "Re-auditing…": "Reauditando…",
  "Re-audit again": "Auditar de nuevo",
  "Re-audit brief": "Reauditar resumen",
  "Copied": "Copiado",
  "Copy verified brief": "Copiar resumen verificado",
  "Changes applied": "Cambios aplicados",

  // Email Draft Modal
  "Negotiation & Clarification Email": "Correo de negociación y aclaración",
  "Polite": "Cordial",
  "Firm / Formal": "Firme / Formal",
  "Other": "Otro",
  "High risk only": "Solo alto riesgo",
  "Source quotes": "Citas originales",
  "Subject": "Asunto",
  "Body": "Mensaje",
  "Review citations and replace [Name] before sending.":
    "Revisa las citas y reemplaza [Nombre] antes de enviar.",
  "Open in Mail": "Abrir en Correo",
  "Copy email": "Copiar correo",

  // Evidence Viewer
  " · text match": " · coincidencia de texto",

  // Feedback Bar
  "Session expired": "Sesión caducada",
  "Couldn't save": "No se pudo guardar",
  "Label saved · no text stored": "Etiqueta guardada · sin almacenar texto",
  "Flagged": "Reportado",
  "Issue": "Error",
  "Accurate?": "¿Exacto?",
  "Flag": "Reportar",
  "What was wrong? (Anonymous label · no text saved)":
    "¿Qué falló? (Etiqueta anónima · no se guarda texto)",
  "Should be:": "Debería ser:",
  "Wrong verdict": "Veredicto erróneo",
  "Numbers misread": "Cifras mal leídas",
  "Wrong page": "Página incorrecta",
  "Already in summary": "Ya está en el resumen",
  "Not important": "Poco importante",

  // Sample Selector
  "Auditing…": "Auditando…",
  "Try demo": "Probar demo",
  "Q3 report with subtle growth and gross margin swaps.":
    "Informe del T3 con cambios sutiles en crecimiento y margen bruto.",
  "Cardiology study with overstated sample size and p-value.":
    "Estudio de cardiología con tamaño de muestra y valor p exagerados.",
  "Apartment lease hiding a $2,700 buyout and late-fee trap.":
    "Contrato de alquiler que oculta una penalización de $2,700 y cargos por mora.",

  // Score Header
  "Low extractable text detected — try a sharper, well-lit photo or a higher-resolution scan.":
    "Se detectó poco texto extraíble — prueba una foto más nítida y bien iluminada o un escaneo de mayor resolución.",
  "Trust Score Formula": "Fórmula del índice de confianza",
  "Hide summary": "Ocultar resumen",
  "View summary": "Ver resumen",
  "Fix summary": "Corregir resumen",
  "Download 1200×630 shareable verification card PNG (no raw body text)":
    "Descargar tarjeta PNG 1200×630 para compartir (sin texto original sensible)",
  "Share card": "Tarjeta PNG",
  "Back to Audit": "Volver a la auditoría",
  "Ask PDF": "Preguntar al PDF",

  // Lenses
  "General": "General",
  "Legal & Lease": "Legal y alquiler",
  "Financial": "Financiero",
  "Research": "Investigación",
  "Balanced claim & risk verification": "Verificación equilibrada de afirmaciones y riesgos",
  "Deposits, fee hikes, buyouts, arbitration":
    "Fianzas, subidas de tarifas, rescisión, arbitraje",
  "GAAP vs Non-GAAP, debt, margins, FX": "GAAP vs no GAAP, deuda, márgenes, divisas",
  "Sample size, p-values, PPV, limitations":
    "Tamaño de muestra, valores p, VPP, limitaciones",

  // Upload Panel
  "Paste both Summary A and Summary B (at least 10 characters each), or run the 1-click demo battle.":
    "Pega el Resumen A y el Resumen B (al menos 10 caracteres cada uno) o prueba el duelo demo en un clic.",
  "Choose a source PDF/DOCX or a sample document.":
    "Elige un archivo PDF/DOCX original o un documento de ejemplo.",
  "Please choose a PDF/Word file or take a photo of your document.":
    "Elige un archivo PDF/Word o toma una foto de tu documento.",
  "Please paste at least 20 characters of source text.":
    "Pega al menos 20 caracteres del texto original.",
  "Enter a valid public webpage or PDF link starting with https://.":
    "Introduce un enlace público de web o PDF válido que empiece por https://.",
  "Please choose a sample PDF.": "Elige un PDF de ejemplo.",
  "Compare Versions": "Comparar versiones",
  "Audit Web Page": "Auditar página web",
  "Audit Pasted Text": "Auditar texto pegado",
  "Audit Document": "Auditar documento",
  "File": "Archivo",
  "Text": "Texto",
  "URL": "URL",
  "Compare": "Comparar",
  "Battle": "Duelo",
  "Sample": "Ejemplo",
  "Click to change": "Haz clic para cambiar",
  "Drop PDF, Word, or photos, or ": "Suelta un PDF, Word o fotos, o ",
  "browse": "explora",
  "Pages (optional)": "Páginas (opcional)",
  "Take photo of paper document": "Tomar foto de un documento en papel",
  "Document title (optional)": "Título del documento (opcional)",
  "Paste the original email, contract clause, policy, or article text here…":
    "Pega aquí el texto original del correo, cláusula, política o artículo…",
  "Rendered into a searchable PDF with highlights & annotations.":
    "Convertido en un PDF buscable con resaltados y anotaciones.",
  "Local Privacy / Offline mode is active — outbound URL fetching is disabled so no network requests leave your machine.":
    "El modo privado local / sin conexión está activo — la descarga de URL externas está desactivada para que ningún dato salga de tu equipo.",
  "Converts public Terms of Service, Privacy Policies, articles, or direct .pdf links into a highlightable PDF.":
    "Convierte términos de servicio, políticas de privacidad, artículos públicos o enlaces .pdf directos en un PDF resaltable.",
  "Original · v1": "Original · v1",
  "Choose PDF, .docx, or photo…": "Elegir PDF, .docx o foto…",
  "Revised · v2": "Revisado · v2",
  "Try Lease 2026 → 2027 Renewal demo":
    "Probar demo de renovación de alquiler 2026 → 2027",
  "Spot fee hikes, shortened grace periods, removed protections, and newly added clauses—with verified page highlights on both versions.":
    "Detecta subidas de tarifas, plazos reducidos, protecciones eliminadas y cláusulas nuevas, con resaltados verificados en ambas versiones.",
  "Upload source PDF / .docx (or use sample below)":
    "Subir PDF / .docx original (o usar un ejemplo abajo)",
  "Sample:": "Ejemplo:",
  "Paste AI Summary A here…": "Pega aquí el resumen de IA A…",
  "Paste AI Summary B here…": "Pega aquí el resumen de IA B…",
  "Try Loose AI (25) vs. Grounded AI (100) demo":
    "Probar demo IA laxa (25) vs IA rigurosa (100)",
  "Audit Lens": "Enfoque de auditoría",
  "Summary Source": "Origen del resumen",
  "Audit Pasted Summary": "Auditar resumen pegado",
  "Auto-Summarize & Audit": "Resumir y auditar automáticamente",
  "Summary Text": "Texto del resumen",
  "Optional": "Opcional",
  "Optional — paste an AI summary to verify, or leave blank to auto-summarize and audit the document…":
    "Opcional — pega un resumen de IA para verificar, o déjalo vacío para resumir y auditar automáticamente…",
  "ClaimAudit will generate a concise summary from your document first, then verify each claim and scan for omitted clauses.":
    "ClaimAudit generará primero un resumen conciso de tu documento, luego verificará cada afirmación y buscará cláusulas omitidas.",
  "Quick pick:": "Selección rápida:",
  "Cancel": "Cancelar",
  "Optimizing…": "Optimizando…",
  "Comparing…": "Comparando…",
  "Scoring both…": "Evaluando ambos…",
  "Start AI Battle": "Iniciar duelo IA",
  "Run Audit": "Ejecutar auditoría",

  // Proof-first hero, plain-language verdicts, single-number re-verify
  "against the source.": "frente a la fuente.",
  "See every altered number, unsupported claim, and omitted clause — anchored directly to the original page in your earnings report, paper, or contract.":
    "Detecta cada cifra alterada, afirmación sin respaldo y cláusula omitida, ancladas directamente a la página original de tu informe, estudio o contrato.",
  "Try the 28% vs. 18% demo": "Probar la demo 28 % vs. 18 %",
  "Audit my document": "Auditar mi documento",
  "Paste link or text": "Pegar enlace o texto",
  "Meridian Q3 2026 Earnings": "Resultados del T3 2026 de Meridian",
  "Page 1 verified": "Página 1 verificada",
  "AI summary": "Resumen de IA",
  "Source, page 1": "Fuente, página 1",
  "YoY revenue growth": "Crecimiento interanual de ingresos",
  "Verified verbatim": "Verificado textualmente",
  "Page 1 · Verbatim PDF excerpt": "Página 1 · Extracto textual del PDF",
  "2 Contradicted": "2 contradichas",
  "3 Missing from summary": "3 omitidas en el resumen",
  "1 No evidence found": "1 sin evidencia",
  "Sample result · Click to run & edit 28% → 18%":
    "Resultado de ejemplo · Haz clic para ejecutar y editar 28 % → 18 %",
  "Open live": "Abrir en vivo",
  "Contradicted → Supported": "Contradicho → Respaldado",
  "No evidence found": "Sin evidencia encontrada",
  "Needs manual review": "Requiere revisión manual",
  "Missing from summary": "Omitido en el resumen",
  "In the source, missing from summary": "En la fuente, omitido en el resumen",
  "Change 28% → 18% & re-verify": "Cambiar 28 % → 18 % y reverificar",
  "Reset to 28%": "Volver a 28 %",
  "Tap any issue card to expand its highlighted source page inline.":
    "Toca una tarjeta para ver debajo la página de origen resaltada.",
  "Weighted index · not a probability": "Índice ponderado · no es una probabilidad",
  "All checked claims match the source": "Todas las afirmaciones verificadas coinciden con la fuente",
  "Click any item to jump straight to the source page":
    "Haz clic en un elemento para ir directo a la página de origen",
  "Share report": "Compartir informe",
  "Before you create a link": "Antes de crear un enlace",
  "Where your data goes:": "Adónde van tus datos:",
  "Not found in this document — this means no supporting quote was located, not necessarily that it is false.":
    "No se encontró en este documento: no se localizó ninguna cita de respaldo, lo que no implica necesariamente que sea falso.",
  "Extraction or citation anchoring was uncertain — check this passage directly on the source page.":
    "La extracción o el anclaje de la cita era incierto: revisa este pasaje directamente en la página de origen.",
  "Weighted summary index — not an accuracy percentage or probability that the text is true.":
    "Índice de resumen ponderado: no es un porcentaje de exactitud ni la probabilidad de que el texto sea cierto.",
  "Offline privacy mode is enabled: document text stays on this machine, outbound URL fetching is disabled, and session cache expires automatically after 60 minutes.":
    "Modo de privacidad sin conexión activado: el texto permanece en este equipo, la descarga de URL externas está desactivada y la caché de sesión caduca a los 60 minutos.",
  "Extracted document text and summary are sent to our server-side verification model solely to check your claims (or to your own endpoint if BYOK is set). No login or permanent document database — session files stay in temporary cache for up to 60 minutes (for follow-ups & annotated PDF export), then expire automatically.":
    "El texto extraído y el resumen se envían al modelo de verificación del servidor únicamente para comprobar tus afirmaciones (o a tu propio endpoint si usas BYOK). Sin inicio de sesión ni base documental permanente: los archivos de sesión permanecen en caché temporal hasta 60 minutos (para preguntas y exportación de PDF anotado), y luego caducan.",
  "Contradicted by source": "Contradicho por la fuente",
  "Citation unverified · Needs review": "Cita sin verificar · Revisar",
  "Only that one number changed — the other issues (72.4% margin, missing evidence, and omissions) stayed intact.":
    "Solo cambió esa cifra — los demás hallazgos (margen del 72,4 %, falta de evidencia y omisiones) permanecen igual.",
  "Could not re-verify the edited claim. If the 60-minute cache expired, re-run the demo.":
    "No se pudo reverificar la afirmación editada. Si caducó la caché de 60 minutos, vuelve a ejecutar la demo.",
  "Could not reset the demo summary.": "No se pudo restablecer el resumen de ejemplo.",
  "Low extractable text detected — scanned or table text may be incomplete. Items marked 'Needs manual review' should be checked directly against the page rather than relying on the overall score.":
    "Se detectó poco texto extraíble — el texto escaneado o de tablas puede estar incompleto. Los puntos marcados como «Requiere revisión manual» deben comprobarse directamente en la página en lugar de fiarse solo del índice global.",
  "OCR was used to extract text from this scan or photo — double-check critical figures directly on the highlighted page.":
    "Se usó OCR para extraer el texto de este escaneo o foto — comprueba los datos clave directamente en la página resaltada.",
  "Generate a read-only shareable report link or export annotated Markdown/PDF":
    "Generar un enlace público de solo lectura o exportar Markdown/PDF anotado",
  "Share & Export Audit Report": "Compartir y exportar informe de auditoría",
  "Create Read-Only Public Report Link": "Crear enlace público de solo lectura",
  "Include highlighted evidence screenshots": "Incluir capturas de evidencia resaltada",
  "Uncheck to share only Pass/Fail verdicts, page anchors, and short verbatim quotes.":
    "Desmarca para compartir solo veredictos, páginas y citas breves literales.",
  "Link expires after": "El enlace caduca en",
  "Publishing read-only report…": "Publicando informe de solo lectura…",
  "Generate shareable link": "Generar enlace para compartir",
  "Read-only report link ready": "Enlace de solo lectura listo",
  "Expires": "Caduca",
  "Open read-only report": "Abrir informe de solo lectura",
  "Revoke link": "Revocar enlace",
  "Or export portable proof files": "O exportar archivos de respaldo",
  "Annotated PDF": "PDF anotado",
  "Copy Markdown": "Copiar Markdown",
  "Markdown copied": "Markdown copiado",
  "Download .md": "Descargar .md",
  "Download .json": "Descargar .json",
  "Read-Only Report": "Informe de solo lectura",
  "Needs review": "Revisar",
  "Benchmarks": "Benchmarks",
  "Demo": "Demo",
  "Ask by voice or text: “Did Microsoft cloud grow 35%?”":
    "Habla o escribe: «¿Creció un 35 % la nube de Microsoft?»",
  "Listening… keep speaking freely, then click Search":
    "Escuchando… habla con calma y pulsa Verificar al terminar",
  "Listening… finish speaking, then press Send":
    "Escuchando… termina de hablar y pulsa Enviar",
  "Stop recording (keeps text so you can edit)":
    "Detener grabación (conserva el texto para editarlo)",
  "Recording continues across pauses — click the red mic to pause/edit, or click Search when ready.":
    "La grabación continúa entre pausas — pulsa el micro rojo para pausar/editar, o Verificar al terminar.",
  "Stop recording": "Detener grabación",
  "Speak claim to search & verify": "Dictar afirmación para buscar y verificar",
  "Speak question": "Preguntar por voz",
  "Search": "Verificar",
  "Auto-resolved source:": "Fuente oficial encontrada:",
  "Open original": "Ver original",
};

interface DynamicRule {
  pattern: RegExp;
  fr: (...groups: string[]) => string;
  es: (...groups: string[]) => string;
}

const DYNAMIC_RULES: DynamicRule[] = [
  {
    pattern: /^Omitted from summary \((\d+)\)$/,
    fr: (n) => `Omis du résumé (${n})`,
    es: (n) => `Omitido del resumen (${n})`,
  },
  {
    pattern: /^ · (\d+)\/(\d+) free left today$/,
    fr: (rem, lim) => ` · ${rem}/${lim} gratuits restants aujourd'hui`,
    es: (rem, lim) => ` · ${rem}/${lim} gratis restantes hoy`,
  },
  {
    pattern:
      /^All-time anonymous visits · Today: ([\d,.\s]+) visitors, ([\d,.\s]+) views \(no ads or third-party trackers\)$/,
    fr: (tv, tp) =>
      `Visites anonymes cumulées · Aujourd'hui : ${tv} visiteurs, ${tp} vues (sans pub ni traceurs tiers)`,
    es: (tv, tp) =>
      `Visitas anónimas acumuladas · Hoy: ${tv} visitantes, ${tp} vistas (sin anuncios ni rastreadores)`,
  },
  {
    pattern:
      /^Anonymous visits since last server restart · Today: ([\d,.\s]+) visitors, ([\d,.\s]+) views$/,
    fr: (tv, tp) =>
      `Visites anonymes depuis le dernier redémarrage · Aujourd'hui : ${tv} visiteurs, ${tp} vues`,
    es: (tv, tp) =>
      `Visitas anónimas desde el último reinicio · Hoy: ${tv} visitantes, ${tp} vistas`,
  },
  {
    pattern: /^(\d+) unique visitors, (\d+) total views$/,
    fr: (u, v) =>
      `${u} ${u === "1" ? "visiteur unique" : "visiteurs uniques"}, ${v} ${v === "1" ? "vue" : "vues"} au total`,
    es: (u, v) =>
      `${u} ${u === "1" ? "visitante único" : "visitantes únicos"}, ${v} ${v === "1" ? "vista" : "vistas"} en total`,
  },
  {
    pattern: /^([\d,.\s]+) visitors?$/,
    fr: (u) => `${u} ${u === "1" ? "visiteur" : "visiteurs"}`,
    es: (u) => `${u} ${u === "1" ? "visitante" : "visitantes"}`,
  },
  {
    pattern: /^([\d,.\s]+) views?$/,
    fr: (v) => `${v} ${v === "1" ? "vue" : "vues"}`,
    es: (v) => `${v} ${v === "1" ? "vista" : "vistas"}`,
  },
  {
    pattern:
      /^Stateless limits: (\d+) MB, (\d+) pages per run \(page ranges supported\), (\d+) claims, 60-minute in-memory cache; BYOK keys are sent via header only and never stored\.$/,
    fr: (mb, pg, cl) =>
      `Limites sans état : ${mb} Mo, ${pg} pages par analyse (plages de pages prises en charge), ${cl} affirmations, cache mémoire de 60 minutes ; les clés BYOK transitent uniquement par en-tête et ne sont jamais stockées.`,
    es: (mb, pg, cl) =>
      `Límites sin estado: ${mb} MB, ${pg} páginas por análisis (admite rangos de páginas), ${cl} afirmaciones, caché en memoria de 60 minutos; las claves BYOK se envían solo por cabecera y nunca se guardan.`,
  },
  {
    pattern: /^(\d+) claims · (\d+) omitted risks?$/,
    fr: (c, o) =>
      `${c} ${c === "1" ? "affirmation" : "affirmations"} · ${o} ${o === "1" ? "risque omis" : "risques omis"}`,
    es: (c, o) =>
      `${c} ${c === "1" ? "afirmación" : "afirmaciones"} · ${o} ${o === "1" ? "riesgo omitido" : "riesgos omitidos"}`,
  },
  {
    pattern: /^Quote verified on Page (\d+) \(re-anchored from Page (\d+)\)$/,
    fr: (p, oldP) => `Citation vérifiée à la page ${p} (réancrée depuis la page ${oldP})`,
    es: (p, oldP) => `Cita verificada en la página ${p} (reanclada desde la página ${oldP})`,
  },
  {
    pattern: /^Quote verified on Page (\d+)$/,
    fr: (p) => `Citation vérifiée à la page ${p}`,
    es: (p) => `Cita verificada en la página ${p}`,
  },
  {
    pattern: /^Verified on Page (\d+) \(re-anchored from Page (\d+)\)$/,
    fr: (p, oldP) => `Vérifié à la page ${p} (réancré depuis la page ${oldP})`,
    es: (p, oldP) => `Verificado en la página ${p} (reanclado desde la página ${oldP})`,
  },
  {
    pattern: /^Verified on Page (\d+)$/,
    fr: (p) => `Vérifié à la page ${p}`,
    es: (p) => `Verificado en la página ${p}`,
  },
  {
    pattern: /^Page (\d+)$/,
    fr: (p) => `Page ${p}`,
    es: (p) => `Página ${p}`,
  },
  {
    pattern: /^Pages (.+)$/,
    fr: (preset) => `Pages ${preset}`,
    es: (preset) => `Páginas ${preset}`,
  },
  {
    pattern: /^Grounded in (\d+) verified items? · Editable · Uses zero extra AI quota$/,
    fr: (n) =>
      `Basé sur ${n} ${n === "1" ? "élément vérifié" : "éléments vérifiés"} · Modifiable · Aucun quota IA supplémentaire`,
    es: (n) =>
      `Basado en ${n} ${n === "1" ? "punto verificado" : "puntos verificados"} · Editable · Sin gastar cuota de IA`,
  },
  {
    pattern: /^Source text \(Page (\d+)\)$/,
    fr: (p) => `Texte source (Page ${p})`,
    es: (p) => `Texto original (Página ${p})`,
  },
  {
    pattern: /^(\d+) pages?$/,
    fr: (p) => `${p} ${p === "1" ? "page" : "pages"}`,
    es: (p) => `${p} ${p === "1" ? "página" : "páginas"}`,
  },
  {
    pattern: /^Opinions \((\d+)\) are excluded\. Omitted risks \((\d+)\) are listed separately\.$/,
    fr: (op, om) =>
      `Les opinions (${op}) sont exclues. Les risques omis (${om}) sont listés séparément.`,
    es: (op, om) =>
      `Las opiniones (${op}) se excluyen. Los riesgos omitidos (${om}) se muestran por separado.`,
  },
  {
    pattern:
      /^Opinions \((\d+)\) and manual-review items \((\d+)\) are excluded\. Omitted risks \((\d+)\) are listed separately\.$/,
    fr: (op, nr, om) =>
      `Les opinions (${op}) et les éléments à relire (${nr}) sont exclus. Les risques omis (${om}) sont listés séparément.`,
    es: (op, nr, om) =>
      `Las opiniones (${op}) y los elementos a revisar (${nr}) se excluyen. Los riesgos omitidos (${om}) se muestran por separado.`,
  },
  {
    pattern:
      /^(\d+) (?:item needs|items need) manual review because citation anchoring or table extraction was uncertain — inspect directly against the source page\.$/,
    fr: (n) =>
      `${n} ${n === "1" ? "élément nécessite" : "éléments nécessitent"} une relecture manuelle car l'ancrage ou l'extraction du tableau était incertain — vérifiez directement sur la page source.`,
    es: (n) =>
      `${n} ${n === "1" ? "elemento requiere" : "elementos requieren"} revisión manual porque el anclaje o la extracción de la tabla era incierta — revísalo directamente en la página original.`,
  },
  {
    pattern:
      /^Private until you click Generate\. Anyone with the link can view the verdicts, summary, verbatim quotes, and( highlighted evidence page excerpts| page numbers) — never the full original PDF\. Unlisted \(noindex\), auto-expires in (\d+) days, and can be revoked permanently at any time\.$/,
    fr: (img, days) =>
      `Privé jusqu'à ce que vous cliquiez sur Générer. Toute personne disposant du lien peut voir les verdicts, le résumé, les citations mot pour mot et${img.includes("highlighted") ? " les extraits de pages surlignés" : " les numéros de page"} — jamais le PDF complet d'origine. Non indexé (noindex), expire automatiquement après ${days} jours et peut être révoqué définitivement à tout moment.`,
    es: (img, days) =>
      `Privado hasta que pulses Generar. Cualquiera con el enlace podrá ver los veredictos, el resumen, las citas literales y${img.includes("highlighted") ? " los fragmentos resaltados de evidencia" : " los números de página"}, nunca el PDF completo original. No indexado (noindex), caduca automáticamente en ${days} días y puede revocarse de forma permanente en cualquier momento.`,
  },
  {
    pattern:
      /^Updated 28% → 18%: this claim flipped Contradicted → Supported \(Trust Score (\d+) → (\d+)\)\.$/,
    fr: (p, n) =>
      `Modifié 28 % → 18 % : cette affirmation est passée de Contredit → Confirmé (score ${p} → ${n}).`,
    es: (p, n) =>
      `Actualizado 28 % → 18 %: esta afirmación pasó de Contradicho → Respaldado (índice ${p} → ${n}).`,
  },
  {
    pattern: /^In the source, missing from summary \((\d+)\)$/,
    fr: (n) => `Dans la source, absent du résumé (${n})`,
    es: (n) => `En la fuente, omitido del resumen (${n})`,
  },
  {
    pattern: /^Trust Score (\d+)\/100$/,
    fr: (s) => `Score de confiance ${s}/100`,
    es: (s) => `Índice de confianza ${s}/100`,
  },
  {
    pattern: /^(\d+)p \(selected (.+) of (\d+)\)$/,
    fr: (p, rng, tot) => `${p} p. (sélection ${rng} sur ${tot})`,
    es: (p, rng, tot) => `${p} p. (selección ${rng} de ${tot})`,
  },
  {
    pattern:
      /^\.pdf, \.docx, \.jpg, \.png, \.webp · Max (\d+) MB · Up to (\d+) pages \(range supported\)$/,
    fr: (mb, pg) =>
      `.pdf, .docx, .jpg, .png, .webp · Max ${mb} Mo · Jusqu'à ${pg} pages (plages prises en charge)`,
    es: (mb, pg) =>
      `.pdf, .docx, .jpg, .png, .webp · Máx. ${mb} MB · Hasta ${pg} páginas (admite rangos)`,
  },
  {
    pattern: /^e\.g\. 1-(\d+) or 5-12, 18$/,
    fr: (pg) => `ex. 1-${pg} ou 5-12, 18`,
    es: (pg) => `p. ej., 1-${pg} o 5-12, 18`,
  },
  {
    pattern: /^e\.g\. 1-(\d+)$/,
    fr: (pg) => `ex. 1-${pg}`,
    es: (pg) => `p. ej., 1-${pg}`,
  },
  {
    pattern: /^v1 pages \(optional, e\.g\. 1-(\d+)\)$/,
    fr: (pg) => `pages v1 (facultatif, ex. 1-${pg})`,
    es: (pg) => `páginas v1 (opcional, p. ej., 1-${pg})`,
  },
  {
    pattern: /^v2 pages \(optional, e\.g\. 1-(\d+)\)$/,
    fr: (pg) => `pages v2 (facultatif, ex. 1-${pg})`,
    es: (pg) => `páginas v2 (opcional, p. ej., 1-${pg})`,
  },
];

export function translateExtraLocale(en: string, locale: ExtraLocale): string {
  const dict = locale === "fr" ? FR_TRANSLATIONS : ES_TRANSLATIONS;
  const exact = dict[en];
  if (exact !== undefined) return exact;

  for (const rule of DYNAMIC_RULES) {
    const m = rule.pattern.exec(en);
    if (m) {
      return rule[locale](...m.slice(1));
    }
  }
  return en;
}
