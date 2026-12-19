// Only this fixed function runs in the page. The node references never leave its closure.
// A frame is a single-use capability. Replacing a node with identical HTML invalidates it.
({ limit, preview }) => {
  const root = document.scrollingElement || document.documentElement;
  const url = location.href;
  const tidy = (value, size = 120) => (value || "").replace(/\s+/g, " ").trim().slice(0, size);
  const fieldLabel = el => {
    const parent = el.labels?.[0];
    if (!parent?.contains(el) || el.tagName !== "SELECT") return parent?.innerText;
    const copy = parent.cloneNode(true);
    copy.querySelectorAll("select").forEach(node => node.remove());
    return copy.textContent;
  };
  const label = (el) => el && (el.getAttribute("aria-label") ||
    el.getAttribute("aria-labelledby")?.split(/\s+/).map(id => document.getElementById(id)?.innerText).join(" ") ||
    fieldLabel(el) || el.getAttribute("alt") || el.getAttribute("placeholder") ||
    (el.tagName !== "SELECT" && el.innerText) || el.getAttribute("title") || el.querySelector("img")?.alt);
  const selector = [
    "button","a[href]","summary","input","textarea","select","[role=button]","[role=tab]",
    "[role=switch]","[role=checkbox]","[role=radio]","[role=link]","[role=option]",
    "[role=menuitem]","[role=treeitem]","[aria-pressed]","[aria-expanded]","canvas"
  ].join(",");
  const blocked = "input[type=password],input[type=file],input[type=hidden],[autocomplete^=cc-],[autocomplete*=password],[autocomplete=one-time-code]";
  const shown = el => el.isConnected && !el.closest("[hidden],[inert],[aria-hidden=true]") &&
    el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const hit = (el, x, y) => {
    const top = document.elementFromPoint(x, y);
    return !!top && top.closest(selector) === el;
  };
  const selectOptions = (el, capacity) => {
    const items = [];
    for (const option of el.options) {
      if (option.selected || option.closest(":disabled,[hidden],[aria-disabled=true],[aria-hidden=true]") ||
          getComputedStyle(option).display === "none") continue;
      const name = tidy(option.label);
      if (!name) continue;
      if (items.length >= capacity) return { items, truncated: true };
      items.push({index: option.index, name});
    }
    return {items, truncated: false};
  };
  const describe = (el, capacity) => {
    if (!shown(el) || el.matches(blocked) || el.closest("a[download]")) return;
    const select = el.tagName === "SELECT";
    if (select && (el.multiple || el.size > 1)) return;
    const box = el.getBoundingClientRect();
    const left = Math.max(box.left, 0), right = Math.min(box.right, innerWidth);
    const top = Math.max(box.top, 0), bottom = Math.min(box.bottom, innerHeight);
    if (right - left < 3 || bottom - top < 3) return;
    const x = Math.floor((left + right) / 2), y = Math.floor((top + bottom) / 2);
    if (!hit(el, x, y)) return;
    const role = el.getAttribute("role") ||
      ({ A: "link", BUTTON: "button", SUMMARY: "summary", CANVAS: "canvas" }[el.tagName] ||
       (el.type === "text" || el.type === "search" ? "textbox" : el.type) || "button");
    const field = el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && ["search", "text"].includes(el.type));
    const name = tidy(label(el)) || (el.type === "submit" ? tidy(el.value) : "");
    if ((field || select) && /password|passcode|token|api.?key|secret|otp|card number|密码|验证码|密钥|卡号/i.test(
      [name, el.name, el.id, el.autocomplete].join(" "))) return;
    const row = el.closest("tr,[role=row],li,[role=listitem]");
    const section = el.parentElement?.closest("fieldset,section,nav,main,[role=group],[role=dialog],dialog,form,article");
    const dialog = el.closest("dialog,[role=dialog],[aria-modal=true]");
    const area = tidy([
      dialog?.getAttribute("aria-label") || dialog?.querySelector("h1,h2,h3")?.innerText,
      section?.getAttribute("aria-label") || section?.querySelector("legend,h1,h2,h3")?.innerText,
      row?.innerText
    ].filter(Boolean).join(" · "), 160);
    const state = {};
    for (const attr of ["pressed","selected","checked","expanded","current"]) {
      if (el.hasAttribute("aria-" + attr)) state[attr] = tidy(el.getAttribute("aria-" + attr), 20);
    }
    if (el.matches("input:is([type=checkbox],[type=radio])")) state.checked = String(el.checked);
    if (select) state.choice = tidy(el.selectedOptions[0]?.label);
    const href = el.closest("a[href]");
    const allowed = !href || (href.origin === location.origin && ["", "_self"].includes(href.target));
    const disabled = !!el.closest(":disabled,[aria-disabled=true]") || !allowed || (field && el.readOnly);
    return {
      name, role, area, state, disabled, kind: select ? "select" : field ? "fill" : "click",
      ...(select ? selectOptions(el, capacity) : {}),
      link: !!href && allowed, path: allowed && href ? tidy(href.pathname) : "",
      ...(preview ? { theme: el.dataset.cuaTheme || "" } : {}),
      bounds: [left, top, right - left, bottom - top].map(Math.round),
    };
  };

  // Only text actually visible in this viewport is eligible for evidence.
  const visibleText = () => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    const lines = [], passages = new Map();
    let size = 0;
    for (let n, i = 0; i < 16000 && size < 14000 && (n = walker.nextNode()); i++) {
      const el = n.parentElement;
      if (!el || !n.textContent.trim() || /^(STYLE|SCRIPT|TEXTAREA|OPTION|NOSCRIPT)$/.test(el.tagName) || !shown(el)) continue;
      range.selectNodeContents(n);
      for (const rect of range.getClientRects()) {
        const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
        if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight || rect.width < 1 || rect.height < 1) continue;
        if (!el.contains(document.elementFromPoint(x, y))) continue;
        // Do not claim that an entire long text node is on screen when
        // only one of its wrapped lines is visible. Locate the visible range.
        let start = 0, end = n.length;
        const rects = Array.from(range.getClientRects());
        if (rects.length > 1 && (rects[0].top < 0 || rects.at(-1).bottom > innerHeight)) {
          const offset = target => {
            let a = 0, b = n.length;
            while (a < b) {
              const mid = (a + b) >> 1;
              range.setStart(n, mid); range.setEnd(n, mid + 1);
              const bounds = range.getBoundingClientRect();
              if (bounds.top + bounds.height / 2 < target) a = mid + 1;
              else b = mid;
            }
            return a;
          };
          start = offset(0); end = offset(innerHeight);
        }
        const text = tidy(n.textContent.slice(start, end), 1200);
        if (!text) break;
        const owner = el.closest("tr,[role=row],li,article p,p,td,dd,dt,pre,figcaption,h1,h2,h3,h4,h5,section,article,div") || el;
        if (!el.closest("nav,header,footer,button,[role=menu],dialog") && !el.closest("a:only-child:not(h1 a,h2 a,h3 a)")) {
          passages.set(owner, tidy((passages.get(owner) || "") + " " + text, 360));
        }
        lines.push(text);
        size += text.length;
        break;
      }
    }
    return {text: lines.join(" "), passages: [...new Set(passages.values())].filter(t => t.length >= 2).slice(0, 40)};
  };
  const nodes = [], controls = [], menus = [];
  let overflow = false;
  let menuBudget = 48;
  for (const node of document.querySelectorAll(selector)) {
    const capacity = Math.min(24, menuBudget);
    const description = describe(node, capacity);
    if (!description) continue;
    if (nodes.length === limit) { overflow = true; break; }
    if (description.kind === "select") {
      const entries = new Map();
      for (const {index} of description.items) {
        const option = node.options[index];
        entries.set(String(index), { option, value: option.value });
      }
      menus[nodes.length] = {capacity, entries, selected: node.selectedOptions[0], value: node.value};
      menuBudget -= entries.size;
      if (description.truncated) overflow = true;
    }
    nodes.push(node);
    controls.push(description);
  }
  // Prefer an open dialog's own scroll area over the document behind it.
  const scrollers = [root];
  for (const el of document.querySelectorAll("main,section,div,article,dialog,ul,nav,aside")) {
    if (el.clientHeight < 90 || el.scrollHeight <= el.clientHeight + 2 ||
        !/auto|scroll/.test(getComputedStyle(el).overflowY) || !shown(el)) continue;
    const b = el.getBoundingClientRect();
    if (el.contains(document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2))) scrollers.push(el);
    if (scrollers.length >= 8) break;
  }
  const scroll = scrollers.map(el => ({
    up: el.scrollTop > 1, down: el.scrollTop + el.clientHeight + 1 < el.scrollHeight,
    top: Math.round(el.scrollTop), area: el === root ? "page" : tidy(el.getAttribute("aria-label") || el.innerText, 40)
  }));
  const snapshot = {
    title: tidy(document.title), path: location.pathname, controls, scroll, overflow,
    ...visibleText(), saved: preview ? localStorage.getItem("shiritaibot-theme") || "system" : ""
  };
  const links = nodes.map(node => node.closest("a")?.href);
  const values = nodes.map((node,i) => controls[i].kind === "fill" ? node.value : null);
  let spent = false;
  function perform({ action, index, value, point }) {
    if (spent || location.href !== url || !document.hasFocus() || document.visibilityState !== "visible") return false;
    spent = true;
    if (action === "scroll") {
      const node = scrollers[index];
      if (!node?.isConnected || Math.round(node.scrollTop) !== scroll[index].top || !scroll[index][value]) return false;
      node.scrollBy({ top: (value === "down" ? 1 : -1) * Math.min(node.clientHeight, innerHeight) * .72, behavior: "instant" });
      return true;
    }
    const el = nodes[index], original = controls[index];
    const unchanged = () => el?.isConnected && original.kind === action && !original.disabled &&
      JSON.stringify(describe(el, menus[index]?.capacity)) === JSON.stringify(original) &&
      links[index] === el.closest("a")?.href && (!point || hit(el, ...point));
    if (!unchanged()) return false;
    if (action === "select") {
      const menu = menus[index], target = menu.entries.get(value);
      const valid = () => target && el.options[Number(value)] === target.option &&
        target.option.value === target.value && el.selectedOptions[0] === menu.selected && el.value === menu.value;
      if (!valid()) return false;
      el.focus({preventScroll: true});
      if (document.activeElement !== el || !unchanged() || !valid()) return false;
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex").set.call(el, Number(value));
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else if (action === "fill") {
      if (!value || el.value !== values[index]) return false;
      el.focus({preventScroll: true});
      if (document.activeElement !== el || !unchanged() || el.value !== values[index]) return false;
      const prototype = el.tagName === "INPUT" ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
      Object.getOwnPropertyDescriptor(prototype,"value").set.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else if (point) {
      el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window, clientX: point[0], clientY: point[1] }));
    } else {
      if (original.role === "canvas") return false;
      el.click();
    }
    return true;
  }
  return { snapshot, perform };
}
