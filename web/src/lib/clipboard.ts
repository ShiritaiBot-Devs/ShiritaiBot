/** Keeps the user's caret in place after the temporary textarea is removed. */
function copyWithSelection(text: string) {
  const active = document.activeElement;
  const field = document.createElement("textarea");
  field.value = text;
  field.style.position = "fixed";
  document.body.append(field);
  try {
    field.select();
    if (!document.execCommand("copy")) throw new Error("Copy command rejected");
  } finally {
    field.remove();
    if (active instanceof HTMLElement) active.focus({ preventScroll: true });
  }
}

/**
 * Copies text to the system clipboard. The desktop shell denies the renderer's
 * clipboard permissions, so it writes through the preload bridge instead; a
 * plain browser keeps using the Web Clipboard API.
 */
export async function copyText(text: string) {
  try {
    if (await window.shiritaiDesktop?.copyText?.(text)) return;
  } catch {
    // The bridge may be missing or failing; fall back to the browser APIs.
  }
  if (navigator.clipboard) {
    try {
      await navigator.clipboard.writeText(text);
      return;
    } catch {
      // Fall through: the Web Clipboard API may be unavailable or denied.
    }
  }
  copyWithSelection(text);
}
