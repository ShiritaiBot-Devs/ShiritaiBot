// Only this fixed function runs in the page. The node references never leave its closure.
// A frame is a single-use capability. Replacing a node with identical HTML invalidates it.
({ limit, preview, watch, stream, directional, workflow }) => {
  const root = document.scrollingElement || document.documentElement;
  const url = location.href;
  const tidy = (value, size = 120) => (value || "").replace(/\s+/g, " ").trim().slice(0, size);
  // Walk open component trees in the same document. Keep references inside this
  // one-use closure so the model cannot invent a selector, node ID or coordinate.
  const roots = [document], elements = [], texts = [];
  let overflow = false;
  scan: for (const scope of roots) {
    const walker = document.createTreeWalker(scope, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
    for (let node; (node = walker.nextNode()); ) {
      if (elements.length + texts.length >= 32000) { overflow = true; break scan; }
      if (node.nodeType === Node.TEXT_NODE) texts.push(node);
      else {
        elements.push(node);
        if (node.shadowRoot) roots.push(node.shadowRoot);
      }
    }
  }
  const parent = (el) => el?.assignedSlot || el?.parentElement || el?.getRootNode().host;
  const closest = (el, selector) => {
    for (let current = el; current; current = parent(current)) {
      if (current.matches(selector)) return current;
    }
  };
  const contains = (el, child) => {
    for (let current = child; current; current = parent(current)) {
      if (current === el) return true;
    }
    return false;
  };
  const at = (x, y) => {
    let top = document.elementFromPoint(x, y);
    for (let i=0; top?.shadowRoot && i<32; i++) {
      const inner = top.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === top || inner.getRootNode() !== top.shadowRoot) break;
      top = inner;
    }
    return top;
  };
  const shown = el => el.isConnected && !closest(el, "[hidden],[inert],[aria-hidden=true]") &&
    el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const labelled = el => {
    const refs = el?.getAttribute("aria-labelledby")?.split(/\s+/).slice(0, 8) || [];
    const names = refs.map(id => {
      const target = el.getRootNode().getElementById(id);
      return target?.innerText || target?.textContent;
    });
    return tidy(names.join(" ")) || el?.getAttribute("aria-label");
  };
  const fieldLabel = el => {
    const wrapper = el.labels?.[0];
    if (!wrapper?.contains(el) || el.tagName !== "SELECT") return wrapper?.innerText;
    const copy = wrapper.cloneNode(true);
    copy.querySelectorAll("select").forEach(node => node.remove());
    return copy.textContent;
  };
  const label = el => labelled(el) || fieldLabel(el) || el.getAttribute("alt") ||
    el.getAttribute("placeholder") || (el.tagName !== "SELECT" && tidy(el.innerText)) ||
    el.getAttribute("title") || el.querySelector("img[alt]")?.alt ||
    labelled(el.querySelector("svg[aria-label],img[aria-label]")) ||
    el.querySelector("svg title")?.textContent;
  const selector = [
    "button","a[href]","summary","input","textarea","select","[role=button]","[role=tab]",
    "[role=switch]","[role=checkbox]","[role=radio]","[role=link]","[role=option]",
    "[role=menuitem]","[role=menuitemradio]","[role=menuitemcheckbox]","[role=treeitem]",
    "[role=combobox]","[aria-pressed]","[aria-expanded]","[onclick]","[aria-haspopup]","canvas"
  ].join(",");
  const blocked = "input[type=password],input[type=file],input[type=hidden],[autocomplete^=cc-],[autocomplete*=password],[autocomplete=one-time-code]";
  const proxy = el => el.tagName === "LABEL" && el.control?.matches("input:is([type=checkbox],[type=radio])") &&
    (!shown(el.control) || el.control.getBoundingClientRect().width < 3);
  const candidate = el => el.matches(selector) || proxy(el) ||
    (el.tabIndex >= 0 && el.hasAttribute("tabindex") && getComputedStyle(el).cursor === "pointer");
  const hit = (el, x, y) => {
    for (let top=at(x,y); top; top=parent(top)) {
      if (candidate(top)) return top === el;
    }
    return false;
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
  // Repeated buttons share their section heading. Cache it only for
  // the initial scan. A pre-input description must resolve it afresh.
  let headings = new Map();
  const groupName = group => {
    if (!group) return;
    if (headings?.has(group)) return headings.get(group);
    const name = labelled(group) || group.querySelector("legend,h1,h2,h3,[role=heading]")?.innerText;
    headings?.set(group, name);
    return name;
  };
  const describe = (el, capacity) => {
    if (!shown(el) || closest(el,blocked) || closest(el,"a[download]") || (el.tagName === "LABEL" && !proxy(el))) return;
    const select = el.tagName === "SELECT";
    if (select && (el.multiple || el.size > 1)) return;
    const box = el.getBoundingClientRect();
    const left = Math.max(box.left, 0), right = Math.min(box.right, innerWidth);
    const top = Math.max(box.top, 0), bottom = Math.min(box.bottom, innerHeight);
    if (right - left < 3 || bottom - top < 3) return;
    const x = Math.floor((left + right) / 2), y = Math.floor((top + bottom) / 2);
    if (!hit(el, x, y)) return;
    const control = proxy(el) ? el.control : el;
    const role = el.getAttribute("role") ||
      ({ A: "link", BUTTON: "button", SUMMARY: "summary", CANVAS: "canvas" }[el.tagName] ||
       (el.type === "text" || el.type === "search" ? "textbox" : control.type) || "button");
    const field = el.tagName === "TEXTAREA" || (el.tagName === "INPUT" && ["search", "text"].includes(el.type));
    const name = tidy(label(el)) || (["submit","button","reset"].includes(el.type) ? tidy(el.value) : "");
    if (el.tagName === "INPUT" && !["search","text","radio","checkbox","button","reset","submit","image"].includes(el.type)) return;
    if ((field || select) && /password|passcode|token|api.?key|secret|otp|card number|密码|验证码|密钥|卡号/i.test(
      [name, el.name, el.id, el.autocomplete].join(" "))) return;
    const row = closest(el,"tr,[role=row],li,[role=listitem]");
    const section = closest(parent(el),"fieldset,section,nav,main,[role=group],[role=region],[role=toolbar],[role=dialog],dialog,form,article");
    const dialog = closest(el,"dialog,[role=dialog],[aria-modal=true]");
    const area = tidy([...new Set([
      groupName(dialog), groupName(section), labelled(row) || row?.innerText
    ].filter(Boolean))].join(" · "), 160);
    const state = {};
    for (const attr of ["pressed","selected","checked","expanded","current"]) {
      if (el.hasAttribute("aria-" + attr)) state[attr] = tidy(el.getAttribute("aria-" + attr), 20);
    }
    if (control.matches("input:is([type=checkbox],[type=radio])")) {
      state.checked = control.indeterminate ? "mixed" : String(control.checked);
    }
    if (el.tagName === "SUMMARY") state.expanded = String(el.parentElement?.open === true);
    if (select) state.choice = tidy(el.selectedOptions[0]?.label);
    const href = closest(el,"a[href]");
    const allowed = !href || (href.origin === location.origin && ["", "_self"].includes(href.target));
    const disabled = !!closest(el,":disabled,[aria-disabled=true]") || !!closest(control,":disabled,[aria-disabled=true]") || !allowed || (field && el.readOnly);
    return {
      name, role, area, state, disabled, kind: select ? "select" : field ? "fill" : "click",
      ...(workflow && field ? { empty: !el.value } : {}),
      ...(select ? selectOptions(el, capacity) : {}),
      link: !!href && allowed, path: allowed && href ? tidy(href.pathname) : "",
      ...(preview ? { theme: el.dataset.cuaTheme || "" } : {}),
      bounds: [left, top, right - left, bottom - top].map(Math.round),
    };
  };

  // Only text actually visible in this viewport is eligible for evidence.
  const visibleText = () => {
    const range = document.createRange();
    const lines = [], context = [], passages = new Map(), spans = [];
    let size = 0;
    for (const n of texts) {
      if (size >= 14000) { overflow = true; break; }
      const el = n.parentElement || n.getRootNode().host;
      if (!el || !n.textContent.trim() || /^(STYLE|SCRIPT|TEXTAREA|OPTION|NOSCRIPT)$/.test(el.tagName) || !shown(el)) continue;
      range.selectNodeContents(n);
      const rects = Array.from(range.getClientRects());
      for (const rect of rects) {
        const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
        if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight || rect.width < 1 || rect.height < 1) continue;
        if (!contains(el, at(x, y))) continue;
        // Do not claim that an entire long text node is on screen when
        // only one of its wrapped lines is visible. Locate the visible range.
        let start = 0, end = n.length;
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
        const owner = closest(el, "tr,[role=row],li,article p,p,td,dd,dt,pre,figcaption,h1,h2,h3,h4,h5,section,article,div") || el;
        if (!closest(el,"nav,header,footer,button,[role=menu],dialog") && !closest(el,"a:only-child:not(h1 a,h2 a,h3 a)")) {
          passages.set(owner, tidy((passages.get(owner) || "") + " " + text, 360));
        }
        lines.push(text);
        if (!el.isContentEditable && !closest(el,selector + ',[role=textbox],[role=searchbox],[role=listitem],[role=row]')) {
          context.push(text);
          if (stream) spans.push([[Math.round(x), Math.round(y)], text]);
        }
        size += text.length;
        break;
      }
    }
    return {text: lines.join(" "), context: context.join("\n"), ...(stream ? {spans} : {}), passages: [...new Set(passages.values())].filter(t => t.length >= 2).slice(0, 40)};
  };
  const nodes = [], controls = [], menus = [];
  let menuBudget = limit;
  for (const node of elements) {
    if (!candidate(node)) continue;
    const capacity = menuBudget;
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
  headings = null;
  // Prefer an open dialog's own scroll area over the document behind it.
  const scrollers = [root];
  for (const el of elements) {
    if (!el.matches("main,section,div,article,dialog,ul,nav,aside")) continue;
    if (el.clientHeight < 90 || el.scrollHeight <= el.clientHeight + 2 ||
        !/auto|scroll/.test(getComputedStyle(el).overflowY) || !shown(el)) continue;
    const b = el.getBoundingClientRect();
    if (contains(el, at(b.left + b.width / 2, b.top + b.height / 2))) scrollers.push(el);
    if (scrollers.length >= 8) break;
  }
  const scroll = scrollers.map(el => ({
    up: el.scrollTop > 1, down: el.scrollTop + el.clientHeight + 1 < el.scrollHeight,
    top: Math.round(el.scrollTop), area: el === root ? "page" : tidy(el.getAttribute("aria-label") || el.innerText, 40)
  }));
  // Page-level arrows never address a focused editor, widget, iframe or modal.
  const active = document.activeElement;
  const blocking = () => roots.some(scope =>
    [...scope.querySelectorAll("dialog[open],[aria-modal=true],[role=dialog],[role=alertdialog],input[type=password],[autocomplete*=password],[autocomplete^=cc-],[autocomplete=one-time-code]")]
      .some(shown));
  const pageKeys = () => !!active && active === document.activeElement &&
    (active === document.body || active === document.documentElement) &&
    !active.isContentEditable && !blocking();
  const snapshot = {
    title: tidy(document.title), path: location.pathname, controls, scroll,
    ...(directional ? {pageKeys: pageKeys()} : {}),
    ...(workflow ? {modal: blocking()} : {}),
    ...visibleText(), overflow, saved: preview ? localStorage.getItem("shiritaibot-theme") || "system" : ""
  };
  const links = nodes.map(node => closest(node,"a")?.href);
  const proxies = nodes.map(node => node.control);
  const values = nodes.map((node,i) => controls[i].kind === "fill" ? node.value : null);
  const editor = i => controls[i]?.kind === "fill" ? nodes[i] : null;
  const filled = (el, value) => !!value && el?.isConnected &&
    values[nodes.indexOf(el)] === value && el.value === value;
  let spent = false;
  function perform({ action, index, value, point }) {
    if (spent || location.href !== url || !document.hasFocus() || document.visibilityState !== "visible" ||
        (workflow && blocking())) return false;
    spent = true;
    if (action === "hotkey") return directional && snapshot.pageKeys && pageKeys();
    if (action === "scroll") {
      const node = scrollers[index];
      if (!node?.isConnected || Math.round(node.scrollTop) !== scroll[index].top || !scroll[index][value]) return false;
      node.scrollBy({ top: (value === "down" ? 1 : -1) * Math.min(node.clientHeight, innerHeight) * .72, behavior: "instant" });
      return true;
    }
    const el = nodes[index], original = controls[index];
    const unchanged = () => el?.isConnected && original.kind === action && !original.disabled &&
      JSON.stringify(describe(el, menus[index]?.capacity)) === JSON.stringify(original) &&
      links[index] === closest(el,"a")?.href && proxies[index] === el.control && (!point || hit(el, ...point));
    if (!unchanged()) return false;
    if (action === "select") {
      const menu = menus[index], target = menu.entries.get(value);
      const valid = () => target && el.options[Number(value)] === target.option &&
        target.option.value === target.value && el.selectedOptions[0] === menu.selected && el.value === menu.value;
      if (!valid()) return false;
      el.focus({preventScroll: true});
      if (el.getRootNode().activeElement !== el || !unchanged() || !valid()) return false;
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex").set.call(el, Number(value));
      el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else if (action === "fill") {
      if (!value || el.value !== values[index] || (workflow && values[index])) return false;
      el.focus({preventScroll: true});
      if (el.getRootNode().activeElement !== el || !unchanged() || el.value !== values[index]) return false;
      const prototype = el.tagName === "INPUT" ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
      Object.getOwnPropertyDescriptor(prototype,"value").set.call(el, value);
      el.dispatchEvent(new Event("input", { bubbles: true, composed: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else if (point) {
      el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window, clientX: point[0], clientY: point[1] }));
    } else {
      if (original.role === "canvas") return false;
      el.click();
    }
    return true;
  }
  // The browser sends no content through this observer. A burst of mutations
  // just sets one bit. Only a fresh visible snapshot can contribute evidence.
  let dirty = false, wake;
  const changed = () => {
    dirty = true;
    wake?.();
  };
  const observer = watch ? new MutationObserver(changed) : null;
  if (observer) {
    for (const scope of roots) {
      observer.observe(scope, { subtree: true, childList: true, attributes: true, characterData: true });
    }
    document.addEventListener("scroll", changed, true);
    document.addEventListener("input", changed, true);
    document.addEventListener("focusin", changed, true);
    document.addEventListener("change", changed, true);
    window.addEventListener("resize", changed);
  }
  function poll() {
    const value = dirty;
    dirty = false;
    return value;
  }
  function wait(ms) {
    // Single consumer. Revoking a frame also releases an outstanding wait.
    wake?.();
    if (dirty) return poll();
    return new Promise(resolve => {
      const timeout = setTimeout(() => wake?.(), ms);
      wake = () => {
        clearTimeout(timeout);
        wake = undefined;
        resolve(poll());
      };
    });
  }
  function close() {
    wake?.();
    observer?.disconnect();
    document.removeEventListener("scroll", changed, true);
    document.removeEventListener("input", changed, true);
    document.removeEventListener("focusin", changed, true);
    document.removeEventListener("change", changed, true);
    window.removeEventListener("resize", changed);
  }
  return { snapshot, perform, editor, filled, wait, close };
}
