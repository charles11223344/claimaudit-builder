const CONTEXT_MENU_ID = "claimaudit-audit-selection";
const PENDING_SELECTION_KEY = "claimaudit_pending_selection";

function setupExtension() {
  if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
    chrome.sidePanel
      .setPanelBehavior({ openPanelOnActionClick: true })
      .catch(() => {});
  }

  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: CONTEXT_MENU_ID,
      title: "Audit selected text with ClaimAudit",
      contexts: ["selection"],
    });
  });
}

chrome.runtime.onInstalled.addListener(setupExtension);
chrome.runtime.onStartup.addListener(setupExtension);

async function savePendingSelection(payload) {
  try {
    if (chrome.storage.session) {
      await chrome.storage.session.set({ [PENDING_SELECTION_KEY]: payload });
      return;
    }
  } catch {
    // Fallback to local storage if session area is unavailable
  }
  await chrome.storage.local.set({ [PENDING_SELECTION_KEY]: payload });
}

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId !== CONTEXT_MENU_ID) return;
  const selectedText = (info.selectionText || "").trim();
  if (!selectedText) return;

  const payload = {
    text: selectedText,
    pageUrl: tab && typeof tab.url === "string" ? tab.url : "",
    savedAt: Date.now(),
  };

  // Open side panel synchronously within user gesture first
  if (chrome.sidePanel && chrome.sidePanel.open && tab && tab.windowId !== undefined) {
    chrome.sidePanel.open({ windowId: tab.windowId }).catch(() => {});
  }

  void savePendingSelection(payload).then(() => {
    chrome.runtime
      .sendMessage({ type: "CLAIMAUDIT_SELECTION", payload })
      .catch(() => {
        // Side panel may still be mounting; it reads PENDING_SELECTION_KEY on load
      });
  });
});
